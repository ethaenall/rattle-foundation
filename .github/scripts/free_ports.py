#!/usr/bin/env python3
"""Refuse a test that takes a port number from a listener it then drops.

`TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port()` closes
the port as soon as it is read. Whatever is handed that number (a server
program, a second bind) binds it later, and in between any other test running
at the same time can take it. Two servers then share one port and a client
reaches the wrong one: stack/tls's OpenSSL test failed main that way
(MISTAKES.yaml test-port-picked-then-dropped).

The same holds when the drop comes lines later (`drop(listener)`, or the end of
a block whose value is the port), and when the test wants a closed port: another
test can open the "closed" one. No comment excuses it.

Keep the listener and pass it on, or let the server bind port 0 itself and
read back the port it reports. A port that refuses, and that nobody else can be
given, is the local port of a connection held open: `closed_port` in
stack/postgres/src/tests.rs.

Usage: python3 -B .github/scripts/free_ports.py [FILE...]  (default: tracked *.rs)
"""
from __future__ import annotations

import re
import subprocess
import sys

DROPPED = re.compile(r"TcpListener::bind\([^;]*?(?::|,\s*)0\b[^;]*?\)\s*"
                     r"(?:\.unwrap\(\)|\?|\.expect\([^;]*?\))\s*\.local_addr\(\)")
# A listener on port 0 with a name.
NAMED = re.compile(r"^([ \t]*)let (?:mut )?(\w+)[^=;\n]*=\s*(?:\w+::)*TcpListener::bind\([^;]*?(?::|,\s*)0\b[^;]*;",
                   re.M)


HELPER = re.compile(r"\bfn\s+(\w+)\s*\([^)]*\)\s*->\s*[^{;]*\bTcpListener\b[^{;]*\{")
BIND_ZERO = re.compile(r"bind\([^;]*?(?::|,\s*)0\b")
# `let (listener, address) = bind();` and `let listener = own_listener();`, where the helper binds port 0 itself.
CALL_TUPLE = re.compile(r"^([ \t]*)let \(\s*(?:mut )?(\w+)\s*,\s*(?:mut )?(\w+)\s*\)\s*=\s*(\w+)\([^;]*;", re.M)
CALL_ONE = re.compile(r"^([ \t]*)let (?:mut )?(\w+)\s*(?::[^=;]*)?=\s*(\w+)\([^;]*;", re.M)


def helpers(text: str) -> set[str]:
    """The functions of this file that return a listener, alone or in a tuple, which they bound on port 0 themselves."""
    return {m[1] for m in HELPER.finditer(text) if BIND_ZERO.search(text[m.end():m.end() + 700].split("\nfn ")[0])}


def listeners(text: str):
    """(where the let ends, its indent, the name of the listener, the name of its address or None) for each named listener on port 0."""
    for match in NAMED.finditer(text):
        yield match.end(), match.start(), match.group(1), match.group(2), None
    known = helpers(text)
    for match in CALL_TUPLE.finditer(text):
        if match.group(4) in known:
            yield match.end(), match.start(), match.group(1), match.group(2), match.group(3)
    for match in CALL_ONE.finditer(text):
        if match.group(3) in known:
            yield match.end(), match.start(), match.group(1), match.group(2), None


def dropped_later(text: str) -> list[int]:
    """The lines that bind a named listener, read its port, drop it and go on with the port."""
    found = []
    for end_of_let, start, indent, name, address in listeners(text):
        # rustfmt's layout: the block ends at the first line that is indented less.
        rest = text[end_of_let:]
        end = re.search(rf"^(?!{indent})[ \t]*\S", rest, re.M) if indent else None
        block = rest[:end.start()] if end else rest
        drop = re.search(rf"\bdrop\({name}\)", block)
        if address and drop:  # the address came with the listener: it is used once the listener is gone
            if re.search(rf"\b{address}\b", block[drop.end():]):
                found.append(text.count("\n", 0, start) + 1)
            continue
        reads = re.finditer(rf"let (?:mut )?(\w+)[^=;]*=[^;]*?\b{name}\s*\.local_addr\(\)", block)
        ports = [read[1] for read in reads if drop and read.start() < drop.start()]
        used = any(re.search(rf"\b{port}\b", block[drop.end():]) for port in ports)
        value = re.search(rf"(?:^|;|\}})\s*(?:(?:Ok|Some)\(\s*)?{name}\s*\.local_addr\(\)[^;]*\Z", block)
        # The port by its name, unless something else took the listener and may keep it open.
        kept = re.search(rf"\b{name}\b(?!\s*\.local_addr\(\))", block)
        names = [read[1] for read in re.finditer(
            rf"let (?:mut )?(\w+)[^=;]*=[^;]*?\b{name}\s*\.local_addr\(\)", block)]
        by_name = not kept and any(
            re.search(rf"[;}}]\s*(?:(?:Ok|Some)\(\s*)?{port}(?:\.port\(\))?\s*\)?\s*\Z", block) for port in names)
        if used or value or by_name:
            found.append(text.count("\n", 0, start) + 1)
    return sorted(set(found))


def problems(path: str, text: str) -> list[str]:
    found = []
    numbers = {n for n, line in enumerate(text.splitlines(), 1) if DROPPED.search(line)}
    for number in sorted(numbers.union(dropped_later(text))):
        found.append(f"{path}:{number}: a port picked by a dropped listener; keep the listener "
                     f"or let the server bind port 0 itself (MISTAKES.yaml test-port-picked-then-dropped)")
    return found


def main(argv: list[str]) -> int:
    paths = argv or subprocess.run(["git", "ls-files", "-z", "*.rs"], capture_output=True, check=True,
                                   text=True).stdout.split("\0")
    found = []
    for path in filter(None, paths):
        try:
            with open(path, encoding="utf-8", errors="replace") as source:
                text = source.read()
        except FileNotFoundError:
            continue
        found += problems(path, text)
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

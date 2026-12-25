#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Runs the tests of Rust's own library with ours.

    python3 tools/library/rust_tests.py --rustc RUSTC --rattle RATTLE --std STD --tests DIR [--output DIR] [--jobs N] [FILE]...

Each `#[test]` of the files in FILES becomes a program of its own: the test, the items of its file that it needs, and a `main` that
calls it. rustc is the control. A test that doesn't build or doesn't pass with it, for example because it needs a nightly feature,
is left out. The others are built with Rattle and run.

RUSTC has to be the release VERSION. RATTLE and STD are `rattle` and `std/` of a package. DIR keeps the test files: one that isn't
there is fetched from Rust's repository, and each has to have the SHA-256 that stands here. RUST_TESTS.md, the table, and
rust_tests.txt, a line for each test that doesn't pass, go to `--output`, which is this folder unless said otherwise.

Exit status: 0 if both files are as they were, 1 if one has changed, 2 if the run can't be trusted.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import NoReturn

VERSION = "1.98.0"
SOURCE = "https://raw.githubusercontent.com/rust-lang/rust/{version}/library/{file}.rs"
FILES = {
    "coretests/tests/option": "eae699e4933d809379c44e8bad45ba7c7145fb036dbd7e98636eab4a0701f9f6",
    "coretests/tests/result": "396549d96bac5b9752d507c470ded25e0d99fcdafbd98bb7542490be00cf0b2a",
    "coretests/tests/time": "e43ac73c5c17279b6185071a1703e8d28ce90a5f635308529eab2a3533fb25af",
    "coretests/tests/tuple": "3d0a2d7c455716283986e741974c4e7821a23e81ea05f63cd5c71dbe3073f2fb",
    "coretests/tests/bool": "d00937e10187a8f6d23a762ba2f21e2a311d701f32edd27d5320910a83eab99f",
    "coretests/tests/ascii": "c16829f459ad653aeea5243b01f423bcfa88f782fbea6fa504c898f4db2df36d",
    "coretests/tests/cmp": "6616acfea333e66942be67e81f187ac7c59c0c58a38a0428900b866ca41cc187",
    "coretests/tests/num/int_log": "8b850c33da2a79da293ad91ea649b4b8807adff0246af900f5e5f6457906bd44",
    "alloctests/tests/string": "0bfbe1b51fd7cf950d1f68f85f7b3028b4fad75887d765be9a7b420cec00e1cb",
}
LIBRARIES = ("core", "os", "access", "heap", "global", "alloc", "std")
# How a panic ends a program: rustc's exits with 101, ours by an illegal instruction, which a shell calls 132.
RUST_PANIC, RATTLE_PANIC = (101,), (-4, 132)
PASSES, FAILS, NO_BUILD, LEFT_OUT = "passes", "fails", "doesn't build", "left out"

# What may hide a bracket or a semicolon (a comment, a string, a character), and the brackets and semicolons themselves.
TOKEN = re.compile(r"""//[^\n]*|/\*.*?\*/|b?r(\#*)".*?"\1|b?"(?:\\.|[^"\\])*"|b?'(?:\\[^\n]*?|[^\\'\n])'|[{}()\[\];]""", re.S)
LEADING = re.compile(r"(?:\s|//[^\n]*\n|/\*.*?\*/|#\[(?:[^\[\]]|\[[^\]]*\])*\])*", re.S)
NAMED = re.compile(r"(?:pub(?:\([^)]*\))? )?(?:unsafe |const (?=fn|unsafe))*(?:fn|struct|enum|union|trait|const|static(?: mut)?|type|mod|macro_rules!) *(\w+)")
WORD = re.compile(r"[A-Za-z_]\w*")

Item = collections.namedtuple("Item", "attributes code name")
Test = collections.namedtuple("Test", "file name program panics message")
Result = collections.namedtuple("Result", "test verdict reason")


def stop(message: str) -> NoReturn:
    """Ends a run that can't be trusted."""
    print(message, file=sys.stderr)
    raise SystemExit(2)


def expected(file: str, name: str, attributes: str) -> tuple[bool, str, str]:
    """Whether a test should panic, the message that Rust looks for (nothing if any will do), and the attributes without that."""
    found = re.search(r'#\[should_panic(?:\s*\(\s*expected\s*=\s*"((?:\\.|[^"\\])*)"\s*,?\s*\)|\s*=\s*"((?:\\.|[^"\\])*)")?\s*\]', attributes)
    if not found:
        if "should_panic" in attributes:
            stop(f"{file} {name}: this form of `should_panic` isn't known, so its message would not be checked")
        return False, "", attributes
    return True, re.sub(r"\\(.)", r"\1", found[1] or found[2] or ""), attributes.replace(found[0], "")


def items(text: str) -> list[Item]:
    """The items of a file, without the attributes of the file itself. An item ends at a `;` or a `}` outside all brackets."""
    text = re.sub(r"^//!.*\n", "", text, flags=re.M)
    found, start, depth = [], 0, 0
    for token in TOKEN.finditer(text):
        if token[0] in ("{", "(", "["):
            depth += 1
        elif token[0] in ("}", ")", "]"):
            depth -= 1
        if depth or token[0] not in (";", "}", "]"):
            continue
        whole = text[start:token.end()]
        attributes = LEADING.match(whole)[0]
        code = whole[len(attributes):]
        if token[0] == "]" and not code.startswith("#!["):
            continue  # an attribute of an item, or a type such as `[u8; 2]` within one
        if token[0] == "}" and re.match(r"\s*[;)]", text[token.end():]):
            continue  # `const X: T = T { .. };`
        start = token.end()
        if not code.startswith("#!["):
            name = NAMED.match(code)
            found.append(Item(attributes, code, name[1] if name else None))
    return found


def imports(code: str) -> list[str]:
    """`use a::{b, c::{self, d}};` as one `use` for each name, so that a name can be left out alone."""
    def flat(before: str, tree: str) -> list[str]:
        tree = tree.strip()
        if not tree.endswith("}"):
            return [before.removesuffix("::") if tree == "self" else before + tree]
        path, inside = tree[:-1].split("{", 1)
        parts, depth = [""], 0
        for letter in inside:
            depth += (letter == "{") - (letter == "}")
            if letter == "," and not depth:
                parts.append("")
            else:
                parts[-1] += letter
        return [name for part in parts if part.strip() for name in flat(before + path.strip(), part)]

    return [f"use {name};" for name in flat("", re.sub(r"^(?:pub )?use ", "", code).rstrip(";"))]


def needed(code: str, others: list[Item]) -> list[Item]:
    """Those of `others` that `code` names, that these name in turn, and the impls of the types and traits among them. A trait
    is also named by its methods."""
    words, kept = set(WORD.findall(code)), set()
    own = {item.name for item in others if item.name}
    names = [{item.name, *re.findall(r"\bfn (\w+)", item.code)} if re.match(r"(?:pub )?trait ", item.code) else {item.name} for item in others]
    while True:
        more = {index for index, item in enumerate(others) if index not in kept and (
            names[index] & words if item.name else own & words & set(WORD.findall(item.code.split("{")[0])))}
        if not more:
            return [others[index] for index in sorted(kept)]
        kept |= more
        for index in more:
            words |= names[index] - {None} | set(WORD.findall(others[index].attributes + others[index].code))


def tests(file: str, text: str) -> tuple[list[Test], int]:
    """The tests of a file as programs, and how many tests it has that aren't functions of the file itself: one in a
    macro counts once, however often the macro is used."""
    uses, others, chosen = [], [], []
    for item in items(text):
        code = re.sub(r"//[^\n]*", "", item.attributes)
        if re.match(r"(?:pub )?use ", item.code):
            uses += imports(item.code)
        elif "#[test]" in code:
            chosen.append((item, code))
        else:
            others.append(item)
    found = []
    for item, attributes in chosen:
        panics, message, attributes = expected(file, item.name, attributes)
        kept = attributes.replace("#[test]", "").strip()
        body = [other.attributes.strip() + "\n" + other.code for other in needed(item.code, others)] + [kept + "\n" + item.code]
        program = "\n".join(["extern crate alloc;", *uses, *body, f"fn main() {{ let () = {item.name}(); }}", ""])
        found.append(Test(file, item.name, program, panics, message))
    return found, len(re.findall(r"^\s*#\[test\]", text, re.M)) - len(found)


def run(command: list, seconds: int) -> tuple[int | None, str]:
    """The exit status, or None if it took too long, and what was written."""
    try:
        ran = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=seconds)
    except subprocess.TimeoutExpired:
        return None, "it took too long"
    return ran.returncode, ran.stderr + ran.stdout


def passes(test: Test, program: Path, panic: tuple[int, ...]) -> str:
    """Runs a program, and says what is wrong with how it ended: nothing if the test passes."""
    status, said = run([str(program)], 60)
    # Ours reports some panics of the library without a place. The place is left out, since it names a folder of this run.
    report = re.search(r"panicked(?: at [^\n]*:\d+:\d+:\n|: )(.*)", said)
    if status in panic and report:
        if not test.panics:
            return f"it panics: {report[1]}"
        return "" if test.message in report[1] else f"it panics with `{report[1]}`, and not with `{test.message}`"
    if status == 0 and not test.panics:
        return ""
    return "it took too long" if status is None else f"it ended with {status}" + (" and should panic" if test.panics else "")


def control(rustc: str, test: Test, folder: Path) -> tuple[Test, str]:
    """The test as rustc builds and passes it, without the imports that it doesn't use or can't have, and why it can't be used."""
    source, program = folder / "control.rs", folder / "control"
    command = [rustc, "--edition", "2024", "--error-format", "json", "-A", "warnings", "--force-warn", "unused_imports",
               "-o", str(program), str(source)]
    lines = test.program.split("\n")
    while True:
        source.write_text("\n".join(lines), encoding="utf-8", newline="\n")
        status, said = run(command, 120)
        notes = [json.loads(line) for line in said.splitlines() if line.startswith("{")]
        places = {span["line_start"] - 1 for note in notes for span in note["spans"] if span["is_primary"]}
        drop = {place for place in places if lines[place].startswith("use ")}
        if not drop:
            break
        lines = [line for number, line in enumerate(lines) if number not in drop]
    test = test._replace(program="\n".join(lines))
    if status is None:
        return test, f"rustc: {said}"
    if status:
        return test, next((note["message"] for note in notes if note["level"] == "error"), "rustc failed")
    return test, passes(test, program, RUST_PANIC)


def judge(given: argparse.Namespace, test: Test) -> Result:
    with tempfile.TemporaryDirectory(prefix="rust-tests-") as name:
        folder = Path(name)
        test, wrong = control(given.rustc, test, folder)
        if wrong:
            return Result(test, LEFT_OUT, wrong)
        source, program = folder / "test.rs", folder / "test"
        source.write_text(test.program, encoding="utf-8", newline="\n")
        built = [f"{library}={given.std}/{library}.rti" for library in LIBRARIES]
        status, said = run([given.rattle, "build", "--unproved", "--threads", "1", "--crate-name", "test", "--output", str(program), "--library-crates",
                            ",".join(LIBRARIES), *built, f"test={source},core,alloc,std"], 300)
        if status:
            error = re.search(r"^error(?:\[[\w-]+\])?: (.*)", said, re.M)
            if not error:
                stop(f"{test.file} {test.name}: the compiler failed without an error:\n{said[-2000:]}")
            return Result(test, NO_BUILD, error[1])
        if status is None:
            return Result(test, NO_BUILD, said)
        wrong = passes(test, program, RATTLE_PANIC)
        return Result(test, FAILS if wrong else PASSES, wrong)


def fetch(folder: Path, file: str) -> str:
    path = folder / VERSION / f"{file}.rs"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(SOURCE.format(version=VERSION, file=file), timeout=60) as answer:
            path.write_bytes(answer.read())
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != FILES[file]:
        stop(f"{path} isn't the file of Rust {VERSION}: its SHA-256 differs")
    return data.decode("utf-8")


def table(results: list[Result], inner: dict[str, int]) -> str:
    """The table: a row for each file, and what stops the tests that don't pass, the most frequent first."""
    verdicts = (PASSES, FAILS, NO_BUILD, LEFT_OUT)
    out = ["# The tests of Rust's library, run with ours", "", f"Written by `rust_tests.py` from the tests of Rust {VERSION}. Don't edit it.", "",
           "| File | Passes | Fails | Doesn't build | Left out |", "|---|---|---|---|---|"]
    total = collections.Counter()
    for file in inner:
        count = collections.Counter(result.verdict for result in results if result.test.file == file)
        count[LEFT_OUT] += inner[file]
        total += count
        out.append(f"| `{file}` | " + " | ".join(str(count[verdict]) for verdict in verdicts) + " |")
    out.append("| All | " + " | ".join(str(total[verdict]) for verdict in verdicts) + " |")
    out += ["", "Left out is what rustc refuses or doesn't pass as a program of its own, mostly for a nightly feature, and a test in a",
            "module or a macro. `rust_tests.txt` names each test that isn't counted as passing, but for those in a module or a macro.", "",
            "| Why it fails or doesn't build | Tests |", "|---|---|"]
    reasons = collections.Counter(result.reason for result in results if result.verdict in (FAILS, NO_BUILD))
    out += [f"| {reason.replace('|', chr(92) + '|')} | {count} |" for reason, count in sorted(reasons.items(), key=lambda pair: (-pair[1], pair[0]))]
    return "\n".join(out) + "\n"


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("files", metavar="FILE", nargs="*", help="only these of FILES; the table is then printed and not written")
    parser.add_argument("--rustc", required=True)
    parser.add_argument("--rattle", required=True)
    parser.add_argument("--std", required=True)
    parser.add_argument("--tests", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--jobs", type=int, default=os.cpu_count())
    given = parser.parse_args(arguments)
    if unknown := set(given.files) - set(FILES):
        parser.error(f"not in FILES: {', '.join(sorted(unknown))}")
    said = run([given.rustc, "--version"], 60)[1]
    if not said.startswith(f"rustc {VERSION} "):
        parser.error(f"--rustc has to be Rust {VERSION}, and is {said.strip()}")
    chosen, inner = [], {}
    for file in given.files or FILES:
        found, inner[file] = tests(file, fetch(given.tests, file))
        chosen += found
    with concurrent.futures.ThreadPoolExecutor(given.jobs) as pool:
        results = list(pool.map(lambda test: judge(given, test), chosen))
    count = collections.Counter(result.verdict for result in results)
    print(f"{len(results)} tests: {dict(count)}; {sum(inner.values())} in a module or a macro")
    if not count[PASSES]:
        print("no test passes, so the run says nothing", file=sys.stderr)
        return 2
    lines = "".join(f"{result.test.file} {result.test.name} | {result.verdict} | {result.reason}\n" for result in results if result.verdict != PASSES)
    if given.files:
        print(table(results, inner) + "\n" + lines)
        return 0
    changed = False
    given.output.mkdir(parents=True, exist_ok=True)
    for name, text in (("RUST_TESTS.md", table(results, inner)), ("rust_tests.txt", lines)):
        path = given.output / name
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8", newline="\n")
            print(f"{path} has changed")
            changed = True
    return int(changed)


if __name__ == "__main__":
    sys.exit(main())

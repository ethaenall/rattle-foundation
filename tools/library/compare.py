#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Compares the stable public surface of Rust's `core`, `alloc` and `std` with ours.

    python3 tools/library/compare.py --rustdoc DIR --rustc RUSTC --rattle RATTLE --std STD [--sources DIR]... [--output DIR]

DIR holds `core.json`, `alloc.json` and `std.json`, as rustdoc writes them (README.md says how). RUSTC is the compiler of the
same version. RATTLE is ours, and STD the folder of its standard library (`std/` of a package). For each stable item the
script writes a line of Rust that names or calls it. It drops the lines that rustc refuses, since those are the script's own
mistakes, and asks our compiler for the errors of the rest. So both answers are a compiler's, and no text is guessed at.

`--sources` counts how often the crates below a folder use the names that are missing. The table goes to `--output` as
TABLE.md and table.json.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

CRATES = ("core", "alloc", "std")
LIBRARIES = ("core", "os", "access", "heap", "global", "alloc", "std")
SINCE = re.compile(r"level: Stable \{since: (?:Version\(RustcVersion \{ major: (\d+), minor: (\d+), patch: (\d+) \}\)|Current)")
UNSTABLE = re.compile(r"Stability \{level: Unstable")

# What stands for a type parameter: the first bound that names one of these decides, and otherwise it is `u8`.
STAND_INS = (
    (("Allocator",), None),
    (("BuildHasher",), "std::hash::RandomState"),
    (("Hasher",), "std::hash::DefaultHasher"),
    (("Pattern", "Searcher"), "char"),
    (("Iterator", "DoubleEndedIterator", "ExactSizeIterator", "FusedIterator"), "std::vec::IntoIter<u8>"),
    (("IntoIterator",), "std::vec::Vec<u8>"),
    (("Read", "BufRead", "Seek"), "std::io::Cursor<std::vec::Vec<u8>>"),
    (("Write",), "std::vec::Vec<u8>"),
    (("Future", "IntoFuture"), "std::future::Ready<u8>"),
    (("Deref", "DerefMut"), "&'static mut u8"),
    (("SliceIndex",), "usize"),
    (("Error",), "std::fmt::Error"),
    (("Step", "RangeBounds"), "u8"),
)
CLOSURES = ("Fn", "FnMut", "FnOnce")
# Modules of other systems and processors, and the preludes' copies of what other modules have.
ELSEWHERE = re.compile(r"^(?:core|std)::(?:arch|simd)\b|^std::os::(?!fd\b|linux\b|unix\b|raw\b)\w|::prelude::\w+::")


class Unsupported(Exception):
    """A type that the script has no text for, so the item isn't asked about."""


def stability(item: dict) -> str:
    """`stable`, `unstable`, or `none` for an item that says nothing of itself, such as a method in a trait's impl."""
    for attribute in item["attrs"]:
        text = attribute.get("other", "") if isinstance(attribute, dict) else attribute
        if "attr = Stability" in text:
            return "unstable" if UNSTABLE.search(text) else "stable" if SINCE.search(text) else "none"
    return "none"


class Surface:
    """The public items of the three crates, by the path that a program names them by."""

    def __init__(self, crates: dict[str, dict]):
        self.crates = crates
        self.paths: dict[str, str] = {}  # where an item is defined, to its public path
        self.modules: list[tuple[str, str, dict]] = []  # crate, public path, item
        for name in CRATES:
            if name in crates:
                self._walk(name, crates[name]["root"], name, set())

    def item(self, crate: str, number) -> dict | None:
        return self.crates[crate]["index"].get(str(number))

    def _walk(self, crate: str, number, path: str, above: set) -> None:
        module = self.item(crate, number)
        if module is None or number in above:
            return
        for child in module["inner"]["module"]["items"]:
            item = self.item(crate, child)
            if item is None or stability(item) == "unstable" or item["visibility"] not in ("public", "default"):
                continue
            kind = next(iter(item["inner"]))
            if kind == "use":
                self._use(crate, item["inner"]["use"], path, above | {number})
            elif item["name"] and kind != "impl":
                self._found(crate, child, item, kind, f"{path}::{item['name']}", above | {number})

    def _use(self, crate: str, use: dict, path: str, above: set) -> None:
        if use["id"] is None:
            return
        target = self.item(crate, use["id"])
        if use["is_glob"]:
            if target is not None and "module" in target["inner"]:
                self._walk(crate, use["id"], path, above)
            return
        if target is None:
            described = self.crates[crate]["paths"].get(str(use["id"]))
            if described:
                self.modules.append((crate, f"{path}::{use['name']}", {"kind": described["kind"], "again": True, "name": use["name"]}))
                self.paths.setdefault("::".join(described["path"]), f"{path}::{use['name']}")
            return
        if stability(target) != "unstable":
            self._found(crate, use["id"], target, next(iter(target["inner"])), f"{path}::{use['name']}", above)

    def _found(self, crate: str, number, item: dict, kind: str, path: str, above: set) -> None:
        described = self.crates[crate]["paths"].get(str(number))
        if described and kind != "module":
            defined = "::".join(described["path"])
            if len(path) < len(self.paths.get(defined, path + "+")) or self.paths[defined].split("::")[0] != crate:
                self.paths[defined] = path
        if kind == "module":
            self.modules.append((crate, path, {"kind": kind, "name": item["name"]}))
            self._walk(crate, number, path, above)
        elif kind != "primitive":
            self.modules.append((crate, path, {"kind": kind, "name": path.split("::")[-1], "item": item}))

    def path_of(self, crate: str, number, written: str) -> str:
        described = self.crates[crate]["paths"].get(str(number))
        defined = "::".join(described["path"]) if described else written
        if defined in self.paths:
            return self.paths[defined]
        item = self.item(crate, number)
        if item is not None and stability(item) == "unstable":
            raise Unsupported(f"{written} is unstable")
        raise Unsupported(f"no public path for {defined}")


class Writer:
    """Types as Rust text, with something concrete for each parameter."""

    def __init__(self, surface: Surface, crate: str, chosen: dict[str, str | None] | None = None):
        self.surface = surface
        self.crate = crate
        self.chosen = dict(chosen or {})

    def choose(self, generics: dict) -> None:
        bounds: dict[str, list] = collections.defaultdict(list)
        for parameter in generics["params"]:
            if "type" in parameter["kind"]:
                bounds[parameter["name"]] += parameter["kind"]["type"]["bounds"]
        for predicate in generics["where_predicates"]:
            bound = predicate.get("bound_predicate")
            if bound and "generic" in bound["type"]:
                bounds[bound["type"]["generic"]] += bound["bounds"]
        for parameter in generics["params"]:
            name, kind = parameter["name"], parameter["kind"]
            if "const" in kind:
                self.chosen[name] = "true" if kind["const"]["type"] == {"primitive": "bool"} else "4"
            elif "type" in kind:
                self.chosen[name] = self._stand_in(bounds[name])

    def _stand_in(self, bounds: list) -> str | None:
        named = [bound["trait_bound"]["trait"] for bound in bounds if "trait_bound" in bound]
        last = [trait["path"].split("::")[-1] for trait in named]
        for names, text in STAND_INS:
            if any(name in names for name in last):
                return text
        for trait, name in zip(named, last):
            if name in CLOSURES:
                return self._function(trait)
        return "u8"

    def _function(self, trait: dict) -> str:
        arguments = (trait["args"] or {}).get("parenthesized")
        if arguments is None:
            return "fn(u8) -> u8"
        result = arguments["output"]
        inputs = ", ".join(self._closed(each) for each in arguments["inputs"])
        text = f"fn({inputs})" + (f" -> {self._closed(result)}" if result else "")
        return text.replace("&'static ", "&")

    def _closed(self, kind: dict) -> str:
        name = kind.get("generic")
        if name is not None:
            return self.chosen.get(name) or "u8"
        try:
            return self.type(kind)
        except Unsupported:
            return "u8"

    def type(self, kind: dict) -> str:
        shape, inner = next(iter(kind.items()))
        if shape == "primitive":
            return {"never": "!", "unit": "()"}.get(inner, inner)
        if shape == "generic":
            text = self.chosen.get(inner)
            if text is None:
                raise Unsupported(f"parameter {inner}")
            return text
        if shape == "resolved_path":
            return self.path(inner)
        if shape == "borrowed_ref":
            return "&'static " + ("mut " if inner["is_mutable"] else "") + self.type(inner["type"])
        if shape == "raw_pointer":
            return "*" + ("mut " if inner["is_mutable"] else "const ") + self.type(inner["type"])
        if shape == "slice":
            return f"[{self.type(inner)}]"
        if shape == "array":
            return f"[{self.type(inner['type'])}; {self.chosen.get(inner['len'], inner['len'])}]"
        if shape == "tuple":
            return "(" + "".join(self.type(each) + ", " for each in inner).rstrip() + ")"
        if shape == "dyn_trait":
            return "(dyn " + " + ".join(self.path(each["trait"]) for each in inner["traits"]) + ")"
        if shape == "function_pointer" and not inner["generic_params"]:
            head = inner["header"]
            before = ("unsafe " if head["is_unsafe"] else "") + ("" if head["abi"] == "Rust" else 'extern "C" ')
            result = inner["sig"]["output"]
            return before + "fn(" + ", ".join(self.type(each) for _, each in inner["sig"]["inputs"]) + ")" + (
                f" -> {self.type(result)}" if result else "")
        raise Unsupported(shape)

    def path(self, inner: dict) -> str:
        return self.surface.path_of(self.crate, inner["id"], inner["path"]) + self.arguments(inner["args"])

    def arguments(self, arguments: dict | None) -> str:
        if not arguments:
            return ""
        if "parenthesized" in arguments:
            inner = arguments["parenthesized"]
            result = f" -> {self.type(inner['output'])}" if inner["output"] else ""
            return "(" + ", ".join(self.type(each) for each in inner["inputs"]) + ")" + result
        words = []
        for each in arguments["angle_bracketed"]["args"]:
            if "lifetime" in each:
                words.append("'static")
            elif "type" in each:
                if each["type"].get("generic") in self.chosen and self.chosen[each["type"]["generic"]] is None:
                    continue  # an allocator, which has a default
                words.append(self.type(each["type"]))
            elif "const" in each:
                text = each["const"]["expr"]
                words.append(str(self.chosen.get(text, text)))
            else:
                raise Unsupported("an argument left open")
        return f"<{', '.join(words)}>" if words else ""


class Probe:
    """One stable item: its group and name in the table, and the text whose errors decide whether we have it."""

    def __init__(self, group: str, name: str, kind: str, text: str):
        self.group, self.name, self.kind, self.text = group, name, kind, text
        self.verdict = "there"
        self.message = ""


def head_name(kind: dict) -> str:
    """How the table names a type: without its arguments."""
    shape, inner = next(iter(kind.items()))
    if shape == "resolved_path":
        return inner["path"].split("::")[-1]
    if shape == "primitive":
        return inner
    if shape == "generic":
        return "any type"
    if shape == "borrowed_ref":
        return ("&mut " if inner["is_mutable"] else "&") + head_name(inner["type"])
    if shape == "raw_pointer":
        return ("*mut " if inner["is_mutable"] else "*const ") + head_name(inner["type"])
    if shape == "dyn_trait":
        return "dyn " + inner["traits"][0]["trait"]["path"].split("::")[-1]
    return {"slice": "[T]", "array": "[T; N]", "tuple": "tuples", "function_pointer": "fn"}.get(shape, shape)


def probes(surface: Surface) -> tuple[list[Probe], collections.Counter]:
    """Every question, and how many items there is no question for, by reason."""
    found: list[Probe] = []
    left_out: collections.Counter = collections.Counter()
    for _, path, about in surface.modules:
        if ELSEWHERE.search(path):
            left_out["other systems, processors and preludes"] += 1
            continue
        group, name = path.rsplit("::", 1)
        kind = about["kind"]
        text = f"pub use {path} as _;" if kind == "trait" else f"pub use {path} as AN_ITEM;"
        if kind == "proc_attribute" or kind == "proc_derive" or name.startswith("_"):
            left_out["attributes and derives"] += 1
            continue
        found.append(Probe(group, name, kind, text))
        item = about.get("item")
        if item and kind == "enum" and not item["inner"]["enum"]["generics"]["params"]:
            crate = group.split("::")[0]
            for number in item["inner"]["enum"]["variants"]:
                variant = surface.item(crate, number)
                if variant and stability(variant) != "unstable":
                    found.append(Probe(name, variant["name"], "variant", f"pub use {path}::{variant['name']} as AN_ITEM;"))
        if item and kind == "trait":
            _trait_probes(surface, group.split("::")[0], path, item, found, left_out)
    for crate in CRATES:
        if crate not in surface.crates:
            continue
        for item in surface.crates[crate]["index"].values():
            if item["crate_id"] == 0 and "impl" in item["inner"]:
                _impl_probes(surface, crate, item, found, left_out)
    unique: dict[tuple, Probe] = {}
    for probe in found:
        unique.setdefault((probe.group, probe.name, probe.kind, probe.text), probe)
    return sorted(unique.values(), key=lambda probe: (probe.kind, probe.group, probe.name, probe.text)), left_out


def _trait_probes(surface, crate, path, item, found, left_out) -> None:
    trait = item["inner"]["trait"]
    writer = Writer(surface, crate)
    writer.choose(trait["generics"])
    try:
        words = [writer.chosen[each["name"]] or "" for each in trait["generics"]["params"] if "type" in each["kind"]]
        arguments = f"<{', '.join(words)}>" if words else ""
        for number in trait["items"]:
            member = surface.item(crate, number)
            if member is None or stability(member) == "unstable" or "function" not in member["inner"]:
                continue
            text = f"pub fn a_probe<T: {path}{arguments}>() {{ let _ = <T as {path}{arguments}>::{member['name']}; }}"
            found.append(Probe(item["name"], member["name"], "trait method", text))
    except Unsupported as reason:
        left_out[f"traits: {reason}"] += 1


def _impl_probes(surface, crate, item, found, left_out) -> None:
    inner = item["inner"]["impl"]
    if inner["is_synthetic"] or inner["is_negative"] or inner["blanket_impl"] or stability(item) == "unstable":
        return
    writer = Writer(surface, crate)
    writer.choose(inner["generics"])
    group = head_name(inner["for"])
    try:
        itself = writer.type(inner["for"])
    except Unsupported as reason:
        left_out[f"types: {reason}"] += 1
        return
    if inner["trait"] is None:
        for number in inner["items"]:
            member = surface.item(crate, number)
            if member is None or stability(member) == "unstable" or member["name"] is None or member["visibility"] != "public":
                continue
            kind = "constant" if "assoc_const" in member["inner"] else "method"
            text = f"pub fn a_probe() {{ let _ = <{itself}>::{member['name']}; }}"
            found.append(Probe(group, member["name"], kind, text))
            if kind == "method":
                _call_probes(surface, crate, writer.chosen, itself, group, member, found, left_out)
        return
    if stability(item) != "stable":
        left_out["impls that say nothing of their stability"] += 1
        return
    trait = inner["trait"]
    if any(shape in inner["for"] for shape in ("generic",)):
        left_out["impls for every type"] += 1
        return
    if "slice" in inner["for"] or inner["for"] == {"primitive": "str"} or "dyn_trait" in inner["for"]:
        left_out["impls for str, a slice or a dyn"] += 1
        return
    try:
        wanted = writer.path(trait)
    except Unsupported as reason:
        left_out[f"traits: {reason}"] += 1
        return
    short = trait["path"].split("::")[-1]
    shown = short + re.sub(r"\b(?:[a-z_][a-z_0-9]*::)+", "", writer.arguments(trait["args"])).replace("'static ", "")
    text = f"pub fn a_probe() {{ fn needs<T: {wanted}>() {{}} needs::<{itself}>(); }}"
    found.append(Probe(group, shown, "impl", text))
    if short == "From":  # Rust's blanket impls give three more, and a missing one lets a program's own method run
        source = writer.type(trait["args"]["angle_bracketed"]["args"][0]["type"])
        for name, owner, wanted in (("TryFrom", itself, source), ("Into", source, itself), ("TryInto", source, itself)):
            text = f"pub fn a_probe() {{ fn needs<T: core::convert::{name}<{wanted}>>() {{}} needs::<{owner}>(); }}"
            found.append(Probe(group, f"{name} where there is a From", "impl", text))


def _call_probes(surface, crate, chosen, itself, group, member, found, left_out) -> None:
    """Two more questions about a method: whether it takes and gives Rust's types, and whether a `const fn` may call it."""
    function = member["inner"]["function"]
    writer = Writer(surface, crate, {**chosen, "Self": itself})
    writer.choose(function["generics"])
    try:
        inputs = [writer.type(kind) for _, kind in function["sig"]["inputs"]]
        result = writer.type(function["sig"]["output"]) if function["sig"]["output"] else "()"
    except Unsupported as reason:
        left_out[f"calls: {reason}"] += 1
        return
    parameters = ", ".join(f"it_{index}: {kind}" for index, kind in enumerate(inputs))
    call = f"<{itself}>::{member['name']}({', '.join(f'it_{index}' for index in range(len(inputs)))})"
    if function["header"]["is_unsafe"]:
        call = f"unsafe {{ {call} }}"
    found.append(Probe(group, member["name"], "call", f"pub fn a_probe({parameters}) -> {result} {{ {call} }}"))
    if function["header"]["is_const"]:
        found.append(Probe(group, member["name"], "const call", f"pub const fn a_probe({parameters}) -> {result} {{ {call} }}"))


MISSING = re.compile(r"has no (?:such )?member|nothing named|doesn't implement|no macro named|no such member|isn't in scope|is private")
OPEN = re.compile(r"needs a type annotation|this needs a type")
LIMIT = re.compile(r"not supported yet|aren't supported yet|isn't supported yet|has no size")


# rustc finds the name before it asks for the types that these questions leave open.
NAMES = ("method", "trait method", "constant")
UNKNOWN = re.compile(r"cannot find|unresolved import|unstable|experimental|no (?:function|associated)|is private|reserved keyword|destructor")


def judge(probe: Probe, message: str) -> str:
    """Turns an error of our compiler into a verdict on the item that the line names."""
    if OPEN.search(message) or (probe.kind in NAMES and "doesn't implement" in message):
        return "there"
    if LIMIT.search(message):
        return "compiler"
    if MISSING.search(message) or "only a `const fn` can be called here" in message:
        return "missing"
    return "differs" if message.startswith("expected ") or "arguments, but has" in message or "argument, but has" in message else "unclear"


class Rustc:
    """rustc, asked for the errors of one file."""

    def __init__(self, rustc: str):
        self.command = [rustc, "--crate-type", "lib", "--edition", "2024", "--emit", "metadata", "--error-format", "json", "-A", "warnings"]

    def errors(self, text: str) -> list[tuple[int, str]]:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder, "lib.rs")
            root.write_text(text, encoding="utf-8", newline="\n")
            ran = subprocess.run(self.command + ["--out-dir", folder, str(root)], capture_output=True, text=True)
        found = []
        for line in ran.stderr.splitlines():
            said = json.loads(line)
            found += [(span["line_start"], said["message"]) for span in said["spans"] if span["is_primary"] and said["level"] == "error"]
        if ran.returncode and not found:
            raise SystemExit(f"rustc failed without naming a line:\n{ran.stderr[-2000:]}")
        return found


class Compiler:
    """Our compiler, asked for the errors of one file."""

    def __init__(self, rattle: str, std: str):
        self.command = [rattle, "bodies", "--crate-name", "probe"]
        for library in LIBRARIES:
            self.command += ["--interface", f"{std}/{library}.rti", "--codegen-interface", f"{std}/{library}.rtc"]

    def errors(self, text: str) -> list[tuple[int, str]]:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder, "lib.rs")
            root.write_text(text, encoding="utf-8", newline="\n")
            ran = subprocess.run(self.command + ["--output", f"{folder}/out.rtb", str(root)], capture_output=True, text=True)
        said = ran.stderr + ran.stdout
        found = [(int(line), message) for message, line in re.findall(r"^error(?:\[[\w-]+\])?: (.*)\n(?:.*\n)*?\s*--> [^\n]*?:(\d+):\d+", said, re.M)]
        if ran.returncode and not found:
            raise SystemExit(f"the compiler failed without naming a line:\n{said[-2000:]}")
        return found


def ask(compiler, questions: list[Probe], size: int = 400) -> None:
    """Asks about all, `size` in a file. A line with an error is taken out, since errors of an early step hide a later one's."""
    for start in range(0, len(questions), size):
        left = questions[start:start + size]
        while left:
            lines = [f"pub mod probe_{number} {{ {probe.text.replace('a_probe', 'probe')} }}" for number, probe in enumerate(left)]
            wrong: dict[int, str] = {}
            for line, message in compiler.errors("\n".join(["extern crate alloc;"] + lines) + "\n"):
                wrong.setdefault(line - 2, message)
            if not wrong:
                break
            for index, message in wrong.items():
                left[index].message = message
                left[index].verdict = judge(left[index], message)
            left = [probe for index, probe in enumerate(left) if index not in wrong]


def uses(sources: list[Path], names: set[str]) -> dict[str, tuple[int, int]]:
    """For each name, the crates and the places where `.name(`, `::name` or `name!` stands in a `.rs` or `.rt` file."""
    places: collections.Counter = collections.Counter()
    crates: dict[str, set] = collections.defaultdict(set)
    word = re.compile(r"(?:\.|::)\s*([A-Za-z_]\w*)|\b([a-z_]\w*)!")
    for folder in sources:
        for path in sorted(folder.rglob("*.r[st]")):
            crate = re.sub(r"-\d+\.\d.*", "", path.relative_to(folder).parts[0])
            for match in word.finditer(path.read_text(encoding="utf-8", errors="replace")):
                name = match[1] or match[2]
                if name in names:
                    places[name] += 1
                    crates[name].add(crate)
    return {name: (len(crates[name]), places[name]) for name in places}


def shared(asked: list[Probe]) -> set[str]:
    """The missing names that we have on another type, so that a count of the name says little."""
    own = [probe for probe in asked if probe.kind not in ("impl", "call", "const call")]
    return {probe.name for probe in own if probe.verdict == "missing"} & {probe.name for probe in own if probe.verdict == "there"}


def table(asked: list[Probe], used: dict[str, tuple[int, int]]) -> str:
    """The table: a count for each kind, and what is missing by type, the most used names first."""
    out = ["# What Rust's library has and ours lacks", "", "Written by `compare.py`. Don't edit it.", "",
           "| Kind | Stable in Rust | Ours | Missing | Takes or gives another type | The compiler's limit | Unclear |", "|---|---|---|---|---|---|---|"]
    for kind in sorted({probe.kind for probe in asked}):
        count = collections.Counter(probe.verdict for probe in asked if probe.kind == kind)
        out.append(f"| {kind} | {sum(count.values())} | {count['there']} | {count['missing']} | {count['differs']} | {count['compiler']} | {count['unclear']} |")
    members, elsewhere = ("method", "constant", "variant", "trait method"), shared(asked)
    items = {probe.kind for probe in asked} - {*members, "impl", "call", "const call"}
    for title, kinds, verdicts in (("Methods, constants and variants", members, ("missing",)), ("Items of modules", items, ("missing",)),
                                   ("Methods that aren't `const` here", ("const call",), ("missing",)), ("Impls", ("impl",), ("missing",)),
                                   ("Methods that take or give another type", ("call",), ("differs", "unclear"))):
        rows: dict[str, dict[str, None]] = collections.defaultdict(dict)
        gone = {(probe.group, probe.name) for probe in asked if probe.kind == "method" and probe.verdict == "missing"}
        for probe in asked:
            if probe.verdict in verdicts and probe.kind in kinds and not (kinds == ("const call",) and (probe.group, probe.name) in gone):
                rows[probe.group][probe.name] = None
        out += ["", f"## {title}", ""]
        if used and kinds in (members, items):
            out += ["A number in brackets says in how many crates of `--sources` the name stands. A `*` marks a name that another type has here, so its number may be about that type.", ""]
        out += ["| Of | Names |", "|---|---|"]
        for group in sorted(rows):
            names = sorted(rows[group], key=lambda name: (-used.get(name, (0, 0))[0], name))
            shown = [f"`{name}`" + (f" ({used[name][0]}{'*' if name in elsewhere else ''})" if name in used and kinds in (members, items) else "") for name in names]
            out.append(f"| `{group}` | {', '.join(shown)} |")
    return "\n".join(out) + "\n"


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--rustdoc", type=Path, required=True)
    parser.add_argument("--rustc", required=True)
    parser.add_argument("--rattle", required=True)
    parser.add_argument("--std", required=True)
    parser.add_argument("--sources", type=Path, action="append", default=[])
    parser.add_argument("--output", type=Path, default=Path("."))
    given = parser.parse_args(arguments)
    crates = {name: json.loads(Path(given.rustdoc, f"{name}.json").read_text(encoding="utf-8")) for name in CRATES}
    written, left_out = probes(Surface(crates))
    ask(Rustc(given.rustc), written)
    refused = [probe for probe in written if probe.message and (probe.kind not in NAMES or UNKNOWN.search(probe.message))]
    asked = [probe for probe in written if probe not in refused]
    for probe in asked:
        probe.message, probe.verdict = "", "there"
    left_out["refused by rustc"] = len(written) - len(asked)
    ask(Compiler(given.rattle, given.std), asked)
    used = uses(given.sources, {probe.name for probe in asked if probe.verdict == "missing" and probe.kind != "impl"})
    given.output.mkdir(parents=True, exist_ok=True)
    Path(given.output, "TABLE.md").write_text(table(asked, used), encoding="utf-8", newline="\n")
    Path(given.output, "refused.txt").write_text("".join(f"{p.message} | {p.text}\n" for p in refused), encoding="utf-8")
    rows = [{"group": p.group, "name": p.name, "kind": p.kind, "verdict": p.verdict, "message": p.message, "text": p.text} for p in asked]
    Path(given.output, "table.json").write_text(json.dumps({"asked": rows, "left_out": left_out, "uses": used}, indent=1), encoding="utf-8")
    count = collections.Counter(probe.verdict for probe in asked)
    print(f"{len(asked)} items asked: {dict(count)}; {sum(left_out.values())} left out")
    return 0


if __name__ == "__main__":
    sys.exit(main())

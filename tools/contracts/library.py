#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Lists what the contract of each public library function says of what the function gives back.

    python3 -B tools/contracts/library.py                 # a line for each module: none, some or all
    python3 -B tools/contracts/library.py --silent        # each function that leaves something unsaid
    python3 -B tools/contracts/library.py --json FILE     # every public function, one line of JSON each
    python3 -B tools/contracts/library.py --calls DIR ..  # the silent ones, the most called first
    python3 -B tools/contracts/library.py --check         # fail if a function is silent and not on the list
    python3 -B tools/contracts/library.py --write         # take off the list what is no longer true

A function gives back its result, and the new value of each `&mut` parameter. For each of these the
question is whether an `ensures` or a `spec` speaks of it. A function that gives back nothing isn't asked.

The files are parsed, and names are resolved through modules and `use`, so a function counts as public
only if a path from outside the crate leads to it, or to its type. What a macro writes is read
where the macro is defined, once, whatever number of copies it makes.

Left out are the parts that no program is meant to call, and the Rust dialect's comparisons, which have no laws
that a clause could rest on (`core/src/lang/rust.rt`).

A trait's method is listed at the trait. An impl's method takes its clauses from there, so it is listed
only where they rest on a `ghost` member that the impl leaves at a default that holds of anything, as an
iterator's `next_gives` does.

`tools/contracts/silent.txt` lists the functions that were silent when the list was made, and those that were
added since with a reason. `--check` fails for a silent function that isn't there. A line that is no longer
true is only a note, so whoever adds a contract needn't touch the list. `--write` takes such lines off it and
writes the table `LIBRARY.md`. It never adds a line, and runs with each release.
"""

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, ".github", "scripts"))
from contracts import match_close, rt_tokens, use_leaves  # noqa: E402

LIBRARY = os.path.join(ROOT, "rattle", "library")
SILENT = os.path.join(HERE, "silent.txt")
TABLE = os.path.join(HERE, "LIBRARY.md")
CRATES = ("core", "alloc", "std", "access", "arena", "bump", "global", "heap", "os")
# Public by their path only: no program is meant to call these.
INNER = ("core::intrinsics", "core::operations", "std::intrinsics", "os::intrinsics", "std::os::linux", "std::os::windows")
# What the Rust dialect has in place of comparisons with laws. No clause can speak of what these give, on purpose.
LOOSE = ("core::lang::rust", "alloc::lang::rust", "std::lang::rust")
CLAUSES = {"requires", "ensures", "always", "canceled", "panics_only_if", "spec", "total_if", "ghost"}
BEFORE_FN = {"const", "unsafe", "async", "extern", "default", "final", "safe"}
OPEN, CLOSE = {"(": ")", "[": "]", "{": "}"}, {")", "]", "}"}
PRIMITIVES = {
    "bool", "char", "str", "u8", "u16", "u32", "u64", "u128", "usize", "i8", "i16", "i32", "i64", "i128", "isize",
    "f32", "f64", "Self", "slice", "array", "pointer", "tuple", "fn", "reference", "never",
}
TYPES = ("struct", "enum", "union", "trait", "type")
# A `ghost` member with one of these as its value holds of anything.
VACUOUS = {"⊤", "Unit"}


class Item:
    """One item of a file, with the items in it."""

    def __init__(self, kind, name, line):
        self.kind, self.name, self.line = kind, name, line
        self.vis, self.marks = "private", set()
        self.items, self.head = [], []
        self.module, self.file = None, ""


class Module:
    def __init__(self, path, parent):
        self.path, self.parent, self.vis = path, parent, "pub"
        self.children, self.items, self.uses, self.names = {}, [], [], {}


# ---------------------------------------------------------------- one file

def is_name(t):
    return t[0].isalpha() or t[0] in "_$«"


def angle_end(toks, i):
    """The index after the `>` that closes the `<` at i. The `>` of a `->` closes nothing."""
    depth = 0
    while i < len(toks):
        t = toks[i][0]
        if t == "<":
            depth += 1
        elif t == ">" and toks[i - 1][0] != "-":
            depth -= 1
            if depth == 0:
                return i + 1
        elif t in OPEN:
            i = match_close(toks, i, t, OPEN[t])
        i += 1
    return i


def over(toks, i):
    """The index after the token at i, or after the whole bracket that it opens."""
    t = toks[i][0]
    if t == "<":
        return angle_end(toks, i)
    return match_close(toks, i, t, OPEN[t]) + 1 if t in OPEN else i + 1


def starts_clause(toks, i):
    """Whether a clause starts at i: its word, then a `{`, a `*` or a name."""
    return toks[i][0] in CLAUSES and i + 1 < len(toks) and (toks[i + 1][0] in ("{", "*") or is_name(toks[i + 1][0]))


def until(toks, i, stops=()):
    """The index of the next clause, body, `;` or stop that no bracket holds, or the end."""
    while i < len(toks) and toks[i][0] not in ("{", ";") and toks[i][0] not in stops and not starts_clause(toks, i):
        i = over(toks, i)
    return i


def split(toks, separator=","):
    """The parts between separators that no bracket holds."""
    parts, start, i = [], 0, 0
    while i < len(toks):
        if toks[i][0] == separator:
            parts.append(toks[start:i])
            start = i + 1
        i = over(toks, i)
    return [p for p in parts + [toks[start:]] if p]


def read_fn(toks, i, line):
    """The function whose `fn` is at i, and the index after it."""
    item = Item("fn", toks[i + 1][0], line)
    item.parameters, item.returns, item.clauses, item.has_body = [], [], [], False
    i += 2
    if i < len(toks) and toks[i][0] == "<":
        end = angle_end(toks, i)
        item.head, i = toks[i:end], end
    if i >= len(toks) or toks[i][0] != "(":
        return None, i
    end = match_close(toks, i, "(", ")")
    item.parameters, i = split(toks[i + 1 : end]), end + 1
    if i + 1 < len(toks) and toks[i][0] == "-" and toks[i + 1][0] == ">":
        end = until(toks, i + 2, ("where",))
        item.returns, i = toks[i + 2 : end], end
    if i < len(toks) and toks[i][0] == "where":
        end = until(toks, i + 1)
        item.head, i = item.head + toks[i:end], end
    while i < len(toks) and starts_clause(toks, i):
        word, start = toks[i][0], i + 1
        while i < len(toks) and toks[i][0] != "{":
            i += 1
        end = match_close(toks, i, "{", "}")
        item.clauses.append((word, [t for t, _ in toks[start:i]], [t for t, _ in toks[i + 1 : end]]))
        i = end + 1
    if i < len(toks) and toks[i][0] == "{":
        item.has_body, i = True, match_close(toks, i, "{", "}")
    return item, i + 1


def read_ghost(toks, i, line):
    """A `ghost` member, `ghost name: { type } = { value };` or a part of that, or a block of imports."""
    if toks[i + 1][0] == "{":
        return Item("ghost-block", "", line), match_close(toks, i + 1, "{", "}") + 1
    name, i = [], i + 1
    while i < len(toks) and toks[i][0] not in (":", "=", "{", ";"):
        name.append(toks[i][0])
        i += 1
    item, value = Item("ghost", "".join(name), line), None
    while i < len(toks) and toks[i][0] not in (";", ","):
        if toks[i][0] == "=":
            value = []
        elif toks[i][0] == "{" and value is not None:
            value = [t for t, _ in toks[i + 1 : match_close(toks, i, "{", "}")]]
        i = over(toks, i) if toks[i][0] in OPEN else i + 1
    item.value = value
    return item, i + 1


def flat_template(toks):
    """A macro's template with `$x` as one name, and with what `$( .. ),*` repeats written once."""
    out, i, closes = [], 0, []
    while i < len(toks):
        t, line = toks[i]
        if t == "$" and i + 1 < len(toks) and toks[i + 1][0] == "(":
            closes.append(match_close(toks, i + 1, "(", ")"))
            i += 2
        elif t == "$" and i + 1 < len(toks) and is_name(toks[i + 1][0]):
            out.append(("$" + toks[i + 1][0], line))
            i += 2
        elif closes and i == closes[-1]:
            closes.pop()
            while i < len(toks) and toks[i][0] not in ("*", "+", "?"):
                i += 1
            i += 1
        else:
            out.append(toks[i])
            i += 1
    return out


def read_macro(toks, i, line):
    """A `macro_rules!`. Its items are those that its templates write."""
    item, end = Item("macro", toks[i + 2][0], line), match_close(toks, i + 3, toks[i + 3][0], OPEN[toks[i + 3][0]])
    j, is_template = i + 4, False
    while j < end:
        after = over(toks, j) if toks[j][0] in OPEN else j + 1
        if toks[j][0] in OPEN:
            if is_template:
                item.items += read_items(flat_template(toks[j + 1 : after - 1]))
            is_template = not is_template
        j = after
    return item, end + 1


def read_type(toks, i, line):
    """A type, a constant or a static, up to its `;` or the end of its fields."""
    item, end = Item(toks[i][0], toks[i + 1][0], line), i + 2
    while end < len(toks) and toks[end][0] != ";":
        has_ended = toks[end][0] == "{" and item.kind in ("struct", "enum", "union")
        end = over(toks, end) if toks[end][0] in OPEN else end + 1
        if has_ended:
            break
    item.head = toks[i + 2 : end]
    return item, end if toks[end - 1][0] == "}" and item.kind in ("struct", "enum", "union") else end + 1


def read_scope(toks, i, line):
    """A `mod`, `trait`, `impl` or `extern`, with its items if it has a block."""
    end = i + 1
    while end < len(toks) and toks[end][0] not in ("{", ";"):
        end = angle_end(toks, end) if toks[end][0] == "<" else end + 1
    item = Item(toks[i][0], toks[i + 1][0], line)
    item.head, item.is_inline = toks[i + 1 : end], end < len(toks) and toks[end][0] == "{"
    if not item.is_inline:
        return item, end + 1
    close = match_close(toks, end, "{", "}")
    item.items = read_items(toks[end + 1 : close])
    return item, close + 1


def read_items(toks):
    """The items of a file, a module, an impl, a trait or a macro's template."""
    out, i, marks, vis = [], 0, set(), "private"
    while i < len(toks):
        t, line = toks[i]
        item, after = None, [x for x, _ in toks[i + 1 : i + 4]] + ["", "", ""]
        if t == "#" and (after[0] == "[" or after[:2] == ["!", "["]):
            start = i + 1 if after[0] == "[" else i + 2
            i = match_close(toks, start, "[", "]") + 1
            if after[0] == "[":
                marks.add(" ".join(x for x, _ in toks[start + 1 : i - 1]))
            continue
        if t == "pub":
            vis = "restricted" if after[0] == "(" else "pub"
            i = match_close(toks, i + 1, "(", ")") + 1 if after[0] == "(" else i + 1
            continue
        if t in BEFORE_FN and (after[0] in BEFORE_FN | {"fn", "trait", "impl"} or after[0][:1] == '"' and after[1] in BEFORE_FN | {"fn"}):
            i += 2 if after[0][:1] == '"' else 1
            continue
        if t == "fn" and after[0] and is_name(after[0]):
            item, i = read_fn(toks, i, line)
        elif t == "ghost" and after[0]:
            item, i = read_ghost(toks, i, line)
        elif t == "macro_rules" and after[0] == "!" and after[2] in OPEN:
            item, i = read_macro(toks, i, line)
        elif t == "use":
            end = i
            while end < len(toks) and toks[end][0] != ";":
                end += 1
            item = Item("use", "", line)
            item.leaves, i = use_leaves(toks[i + 1 : end]), end + 1
        elif t in ("mod", "trait", "impl", "extern") and after[0]:
            item, i = read_scope(toks, i, line)
        elif t in ("struct", "enum", "union", "type", "const", "static") and after[0] and is_name(after[0]):
            item, i = read_type(toks, i, line)
        elif after[0] == "!" and after[1] in OPEN:
            item, i = Item("call", t, line), match_close(toks, i + 2, after[1], OPEN[after[1]]) + 1
        else:
            i = over(toks, i) if t in OPEN else i + 1
            if t in OPEN or t in CLOSE or t == ";":
                marks, vis = set(), "private"
            continue
        if item is None:
            continue
        item.vis, item.marks, marks, vis = vis, marks, set(), "private"
        if not any(m == "test" or m.startswith("cfg ( test") for m in item.marks):
            out.append(item)
    return out


# ---------------------------------------------------------------- the crates

def read_text(path):
    """A file's text. A checkout with no symbolic links has a link's target as the text, which is followed."""
    for _ in range(4):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if len(text) > 300 or "\n" in text or not text.startswith("../"):
            return text
        path = os.path.normpath(os.path.join(os.path.dirname(path), text))
    return text


class Library:
    """The module trees of the library's crates, with what each path leads to."""

    def __init__(self, root, crates=CRATES):
        self.root, self.crates, self.modules = root, {}, []
        for name in crates:
            source = os.path.join(root, name, "src")
            if os.path.isfile(os.path.join(source, "lib.rt")):
                self.crates[name] = self.load(os.path.join(source, "lib.rt"), source, (name,), None)
        self.reachable, self.seen = set(), set()
        for crate in self.crates.values():
            self.reach_module(crate)
        self.reach_signatures()

    def load(self, path, folder, name, parent):
        return self.fill(Module(name, parent), read_items(rt_tokens(read_text(path))), path, folder)

    def fill(self, module, items, path, folder):
        self.modules.append(module)
        for item in items:
            item.module, item.file = module, os.path.relpath(path, self.root).replace(os.sep, "/")
            for inner in item.items:
                inner.module, inner.file = module, item.file
                for deeper in inner.items:
                    deeper.module, deeper.file = module, item.file
            if item.kind == "mod":
                self.fill_child(module, item, path, folder)
            elif item.kind == "use":
                module.uses.append(item)
            elif item.kind == "extern":
                module.items += item.items
                module.names.update({inner.name: inner for inner in item.items})
            else:
                module.items.append(item)
                if item.kind not in ("impl", "call", "ghost", "ghost-block"):
                    module.names.setdefault(item.name, item)
        return module

    def fill_child(self, module, item, path, folder):
        name, inner = module.path + (item.name,), os.path.join(folder, item.name)
        if item.is_inline:
            child = self.fill(Module(name, module), item.items, path, inner)
        else:
            given = [m.split('"')[1] for m in item.marks if m.startswith('path = "')]
            places = [os.path.join(os.path.dirname(path), given[0])] if given else [inner + ".rt", os.path.join(inner, "mod.rt")]
            found = next((p for p in places if os.path.isfile(p)), None)
            if found is None:
                return
            child = self.load(found, inner, name, module)
        child.vis = item.vis
        module.children[item.name] = child

    # ---- names

    def lookup(self, module, name, depth=0):
        """What a name means in a module: a Module, an Item or None."""
        if depth > 12:
            return None
        if name in module.children or name in module.names:
            return module.children.get(name) or module.names[name]
        leaves = [leaf for use in module.uses for leaf in use.leaves]
        for bound, target in leaves:
            if bound == name:
                found = self.resolve(module, target.split("::"), depth + 1)
                if found is not None:
                    return found
        for bound, target in leaves:
            place = self.resolve(module, target.split("::")[:-1], depth + 1) if bound.startswith("*") else None
            found = self.lookup(place, name, depth + 1) if isinstance(place, Module) and place is not module else None
            if found is not None:
                return found
        return None

    def resolve(self, module, path, depth=0):
        """What a path leads to from a module."""
        path = [p for p in path if p]
        path = path[:-1] if path[-1:] == ["self"] else path
        place = module
        for n, part in enumerate(path):
            if depth > 12 or place is None or not isinstance(place, Module):
                return None
            if part in ("crate", "$crate"):
                place = self.crates.get(module.path[0])
            elif part == "super":
                place = place.parent
            elif part != "self":
                found = self.lookup(place, part, depth + 1)
                if found is None and n == 0:
                    found = self.crates.get(part) or self.of_prelude(module, part, depth)
                place = found
        return place

    def of_prelude(self, module, name, depth):
        for crate in ("std", "core"):
            place = self.crates[crate].children.get("prelude") if crate in self.crates else None
            found = self.lookup(place, name, depth + 1) if place and place is not module else None
            if found is not None:
                return found
        return None

    # ---- what can be reached

    def reach_module(self, module):
        if module.path in self.seen:
            return
        self.seen.add(module.path)
        self.reachable.update(id(item) for item in module.items if item.vis == "pub")
        for child in module.children.values():
            if child.vis == "pub":
                self.reach_module(child)
        for bound, target in [leaf for use in module.uses if use.vis == "pub" for leaf in use.leaves]:
            path = target.split("::")
            place = self.resolve(module, path[:-1] if bound.startswith("*") else path)
            if isinstance(place, Module):
                self.reach_module(place)
            elif place is not None:
                self.reachable.add(id(place))

    def reach_signatures(self):
        """A public type in a private module is reached through a signature that names it."""
        before = -1
        while before != len(self.reachable):
            before = len(self.reachable)
            for module in self.modules:
                for item in module.items:
                    for part in self.public_parts(item):
                        self.reach_types(module, part)

    def reach_types(self, module, part):
        toks = part.head + (part.returns + [t for p in part.parameters for t in p] if part.kind == "fn" else [])
        path, is_open = [], True
        for t, _ in toks + [(";", 0)]:
            if is_name(t) and is_open:
                path.append(t)
                is_open = False
            elif t == ":" and path:
                is_open = True
            else:
                found = self.resolve(module, path) if path else None
                if isinstance(found, Item) and found.vis == "pub" and found.kind in TYPES:
                    self.reachable.add(id(found))
                path, is_open = [t] if is_name(t) else [], not is_name(t)

    def public_parts(self, item):
        """The item if it can be named from outside, and those in it that can."""
        if item.kind == "macro":
            return [part for inner in item.items for part in ([inner] if inner.vis == "pub" else []) + self.public_parts(inner)]
        if item.kind != "impl":
            return [item] + (item.items if item.kind == "trait" else []) if id(item) in self.reachable else []
        trait, owner = impl_parts(item.head)
        if not self.is_known(item.module, owner) or trait and not self.is_known(item.module, trait):
            return []
        return item.items if trait else [inner for inner in item.items if inner.vis == "pub"]

    def is_known(self, module, toks):
        name = head_name(toks)
        found = None if name in PRIMITIVES or name[:1] == "$" else self.resolve(module, path_of(toks))
        return not isinstance(found, Item) or id(found) in self.reachable

    # ---- the functions

    def rows(self):
        """Each public function."""
        rows = []
        for module in self.modules:
            path = "::".join(module.path)
            if not any(path == inner or path.startswith(inner + "::") for inner in INNER + LOOSE):
                rows += [row for item in module.items for row in self.rows_of(module, item, path)]
        return rows

    def rows_of(self, module, item, path, in_macro=False):
        if item.kind == "macro":
            return [row for inner in item.items for row in self.rows_of(module, inner, "%s::%s!" % (path, item.name), True)]
        if item.kind != "impl" and not (in_macro and item.vis == "pub") and id(item) not in self.reachable:
            return []
        if item.kind == "fn":
            return [Row(module, path, "", item, item)]
        if item.kind == "trait":
            return [Row(module, path, item.name, fn, fn) for fn in item.items if fn.kind == "fn"]
        if item.kind != "impl":
            return []
        trait, owner = impl_parts(item.head)
        if not self.is_known(module, owner) or trait and not self.is_known(module, trait):
            return []
        if trait:
            return self.rows_of_impl(module, path, item, trait, owner)
        return [Row(module, path, text_of(owner), fn, fn) for fn in item.items if fn.kind == "fn" and fn.vis == "pub"]

    def rows_of_impl(self, module, path, item, trait, owner):
        """The methods that say less here than the trait's words do, since the impl leaves a ghost member empty."""
        found = self.resolve(module, path_of(trait))
        if not isinstance(found, Item) or found.kind != "trait" or found.name == "Drop":
            return []
        values = {ghost.name: ghost.value for of in (found, item) for ghost in of.items if ghost.kind == "ghost"}
        empty = {name for name, value in values.items() if is_vacuous(value)}
        rows = []
        for fn in item.items:
            promised = next((it for it in found.items if it.kind == fn.kind == "fn" and it.name == fn.name), None)
            if promised is not None and says(promised, empty) != says(promised):
                rows.append(Row(module, path, "%s as %s" % (text_of(owner), text_of(trait)), fn, promised, empty))
        return rows


def path_of(toks):
    """The names of a type's path, without what stands before it or in angle brackets."""
    i, out = 0, []
    while i < len(toks) and (toks[i][0] in ("&", "'", "*", "mut", "const", "dyn", "impl", "(") or i and toks[i - 1][0] == "'"):
        i += 1
    while i < len(toks) and (is_name(toks[i][0]) or toks[i][0] == ":"):
        out += [toks[i][0]] if toks[i][0] != ":" else []
        i += 1
    return out


def head_name(toks):
    """The name that an impl's type is known by: `Vec` of `Vec<T>`, `slice` of `[T]`."""
    first = toks[0][0] if toks else ""
    if first == "[":
        return "array" if any(t == ";" for t, _ in toks) else "slice"
    if first in ("*", "&", "(", "!"):
        return {"*": "pointer", "&": "reference", "(": "tuple", "!": "never"}[first]
    if first in ("dyn", "impl", "fn", "extern", "unsafe"):
        return "fn"
    return (path_of(toks) or [first])[-1]


def impl_parts(head):
    """The trait of an impl's header, or None, and the type that it is for."""
    first = i = angle_end(head, 0) if head and head[0][0] == "<" else 0
    middle, end = None, len(head)
    while i < end:
        if head[i][0] == "for" and middle is None and i > first and head[i + 1][0] != "<":
            middle = i
        elif head[i][0] == "where":
            end = i
        i = over(head, i)
    if middle is None:
        return None, head[first:end]
    return [t for t in head[first:middle] if t[0] not in ("!", "const")], head[middle + 1 : end]


def text_of(toks):
    """A type as it is written, with spaces only where they are needed."""
    out = ""
    for t, _ in toks:
        joins = out and (out[-1].isalnum() or out[-1] == "_") and (t[0].isalnum() or t[0] in "_$")
        out += (" " if joins or out[-1:] in (",", ";", "+", "=") or t in ("+", "=") else "") + t
    return out.rstrip(", ")


def is_vacuous(value):
    """Whether a ghost member's value is `⊤` or `Unit` under any number of `λ`s."""
    toks = list(value or [])
    while toks and toks[0] == "λ" and "." in toks:
        toks = toks[toks.index(".") + 1 :]
    return bool(toks) and toks[0] in VACUOUS and (len(toks) == 1 or toks[1] == "{" and toks[-1] == "}")


def outputs_of(fn):
    """What the function gives back: `result`, and each `&mut` parameter by its name."""
    returns = [t for t, _ in fn.returns]
    out = [] if returns in ([], ["(", ")"], ["!"]) else ["result"]
    for parameter in fn.parameters:
        words = [t for t, _ in parameter]
        if ":" in words:
            cut = words.index(":")
            name, of = [w for w in words[:cut] if w not in ("mut", "ref")], words[cut + 1 :]
        elif "self" in words:
            name, of = ["self"], words[: words.index("self")]
        else:
            continue
        while of[:1] == ["("]:
            of = of[1:]
        if of[1:2] == ["'"]:
            of = of[:1] + of[3:]
        is_pinned = name == ["self"] and "Pin" in of and any(of[i : i + 2] == ["&", "mut"] or of[i] == "&" and of[i + 3 : i + 4] == ["mut"] for i in range(len(of)))
        if len(name) == 1 and (of[:2] == ["&", "mut"] or is_pinned):
            out += name
    return out


def conjuncts(toks):
    """The parts of a clause that a `×` joins, at its top level."""
    parts, depth, start = [], 0, 0
    for i, t in enumerate(toks):
        depth += (t in OPEN) - (t in CLOSE)
        if t == "×" and depth == 0:
            parts.append(toks[start:i])
            start = i + 1
    return [p for p in parts + [toks[start:]] if p]


def ends_lambda(toks, i):
    """Whether the `.` at i ends the variables of a `λ`, so that a term follows and not a field."""
    while i > 0 and (is_name(toks[i - 1]) and toks[i - 1] != "λ" or toks[i - 1] in ("_", ",", "-")):
        i -= 1
    return i > 0 and toks[i - 1] == "λ"


def speaks_of(toks, name):
    """Whether the text names an output, or a part of its raw form, as in `result-model`. A `x.old` is what the
    parameter was, so it doesn't count."""
    for i, t in enumerate(toks):
        before, after = toks[i - 1] if i else "", toks[i + 1 : i + 3]
        if t.strip("«»") != name or before == "-" or before == "." and not ends_lambda(toks, i - 1):
            continue
        if name == "result" or after[:1] != ["-"] and after != [".", "old"] or after in (["-", "model"], ["-", "source"]):
            return True
    return False


def says(fn, empty=()):
    """Each output of a function, with whether an `ensures` speaks of it. What starts with one of the ghost members
    in `empty` says nothing."""
    parts = [p for word, _, toks in fn.clauses if word in ("ensures", "spec") for p in conjuncts(toks) if p[0] not in empty]
    return {name: any(speaks_of(p, name) for p in parts) for name in outputs_of(fn)}


class Row:
    """A public function, and what its contract says. `promised` is the function whose clauses it has."""

    def __init__(self, module, path, owner, fn, promised, empty=()):
        self.module, self.owner, self.name = "::".join(module.path), owner, fn.name
        self.said, self.has_body = says(promised, empty), fn.has_body
        self.file, self.line = fn.file, fn.line
        is_plain = owner.replace("_", "").isalnum()
        self.path = "::".join(p for p in (path, owner if is_plain or not owner else "<%s>" % owner, fn.name) if p)

    @property
    def lacks(self):
        return [name for name, is_said in self.said.items() if not is_said]

    def as_dict(self):
        said = [name for name, is_said in self.said.items() if is_said]
        return {
            "function": self.path, "file": "rattle/library/" + self.file, "line": self.line, "says": state([self]),
            "said": said, "unsaid": self.lacks, "has_body": self.has_body,
        }


def state(rows):
    """`all`, `some` or `none` of what functions give back, or `-` if they give back nothing."""
    said = [is_said for row in rows for is_said in row.said.values()]
    return "-" if not said else "all" if all(said) else "some" if any(said) else "none"


def survey(root=LIBRARY):
    """Each public function once, in the order of its path."""
    rows, seen = Library(root).rows(), {}
    for row in rows:
        n = seen[row.path] = seen.get(row.path, 0) + 1
        row.path += "#%d" % n if n > 1 else ""
    return sorted(rows, key=lambda row: row.path)


# ---------------------------------------------------------------- the list and the table

HEADER = """\
# Public functions of rattle/library whose contract leaves unsaid what they give back: after the colon, `result` or
# the `&mut` parameter that no `ensures` speaks of. A new function should have a contract instead. If it can't, add its
# line in the order of the alphabet, with the reason: `core::cell::new: result  # a clause sees nothing of a Cell`.
# `python3 -B tools/contracts/library.py --write` takes off what is no longer true, and runs with each release.
"""

EXAMPLE = "https://github.com/rattle-foundation/rattle/blob/main/rattle/library/third_party/rust/core/src/option.rt"

TABLE_HEADER = """\
# What the library's contracts say

For each public module: whether the contracts of its public functions say what the functions give back, which is
the result and the new value of each `&mut` parameter. `all` means each of them, and `none` not one. The functions
that leave something unsaid are in [`silent.txt`](silent.txt).

A clause that speaks of a value may still say little of it. This only finds what no clause names.
Written by `python3 -B tools/contracts/library.py --write`.

"""


def line_of(path, names, reason=""):
    return "%s: %s" % (path, ", ".join(names)) + ("  # " + reason if reason else "")


def silent_lines(rows):
    return [line_of(row.path, row.lacks) for row in rows if row.lacks]


def read_list():
    """The list's lines, or None if there is no list yet."""
    if not os.path.exists(SILENT):
        return None
    with open(SILENT, encoding="utf-8") as f:
        return [line.rstrip() for line in f if line.strip() and not line.startswith("#")]


def parse_list(lines):
    """For each listed function, the outputs that it may leave unsaid, and the reason if the line has one."""
    known = {}
    for line in lines:
        entry, _, reason = line.partition("  # ")
        path, _, names = entry.rpartition(": ")
        known[path] = (names.split(", "), reason.strip())
    return known


def compare(rows, listed):
    """What to say of each function that is silent and not listed, and the lines that are no longer true."""
    known, lacks = parse_list(listed), {row.path: row.lacks for row in rows}
    new = []
    for row in rows:
        fresh = [name for name in row.lacks if name not in known.get(row.path, ((), ""))[0]]
        if fresh:
            new.append(
                "rattle/library/%s:%d: no `ensures` of `%s` speaks of %s, so write one that says what it is, as `Option::map` "
                "in %s has, or add this line to tools/contracts/silent.txt with your reason: `%s`"
                % (row.file, row.line, row.path, " or ".join("`%s`" % name for name in fresh), EXAMPLE, line_of(row.path, row.lacks, "WHY"))
            )
    return new, [line for line in listed for path, (names, _) in parse_list([line]).items() if set(names) - set(lacks.get(path, ()))]


def shortened(rows, listed):
    """The list without what is no longer true, in the order of the alphabet. It never gets a new line."""
    known, lacks = parse_list(listed), {row.path: row.lacks for row in rows}
    left = {path: [name for name in names if name in lacks.get(path, ())] for path, (names, _) in known.items()}
    return [line_of(path, left[path], known[path][1]) for path in sorted(left) if left[path]]


def table(rows):
    """A Markdown table with a line for each module."""
    modules = {}
    for row in rows:
        modules.setdefault(row.module, []).append(row)
    said = [(name, state(modules[name])) for name in sorted(modules)]
    lines = ["| Module | What is given back is said of |", "|---|---|"] + ["| `%s` | %s |" % it for it in said if it[1] != "-"]
    return "\n".join(lines) + "\n"


def counts(rows):
    lines = ["%-8s %6s %6s %6s %6s %6s" % ("crate", "all", "some", "none", "-", "total")]
    for crate in list(CRATES) + ["total"]:
        some = [state([row]) for row in rows if crate == "total" or row.module.split("::")[0] == crate]
        lines += ["%-8s %6d %6d %6d %6d %6d" % (crate, *(some.count(s) for s in ("all", "some", "none", "-")), len(some))]
    return "\n".join(lines)


# ---------------------------------------------------------------- how often they are called

def count_calls(folders):
    """The calls in the folders' .rs and .rt files: after a dot by name, and after `Owner::` by both names."""
    dot, qualified = {}, {}
    for where, dirs, names in (step for folder in folders for step in os.walk(folder)):
        dirs[:] = [d for d in dirs if d not in (".git", "target", "node_modules")]
        for name in names:
            if not name.endswith((".rs", ".rt")):
                continue
            try:
                toks = [t for t, _ in rt_tokens(read_text(os.path.join(where, name)))]
            except (OSError, UnicodeDecodeError):
                continue
            for i in range(1, len(toks) - 1):
                if toks[i + 1] != "(" and toks[i + 1 : i + 4] != [":", ":", "<"] or not is_name(toks[i]):
                    continue
                if toks[i - 1] == ".":
                    dot[toks[i]] = dot.get(toks[i], 0) + 1
                elif i > 2 and toks[i - 1] == toks[i - 2] == ":":
                    qualified[toks[i - 3], toks[i]] = qualified.get((toks[i - 3], toks[i]), 0) + 1
    return dot, qualified


def ranked(rows, folders):
    """The silent functions with an estimate of their calls. The types that have a method of one name share its calls."""
    dot, qualified = count_calls(folders)
    owners, out = {}, []
    for row in rows:
        if row.owner:
            owners.setdefault(row.name, set()).add(row.owner.split(" as ")[0])
    for row in rows:
        if row.lacks:
            owner = re.split(r"[<\[(&]", row.owner.split(" as ")[0])[0] or row.module.split("::")[-1]
            shared = dot.get(row.name, 0) // len(owners[row.name]) if row.owner else 0
            out.append((qualified.get((owner, row.name), 0) + shared, row))
    return sorted(out, key=lambda it: (-it[0], it[1].path))


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=LIBRARY, help="the folder of the library's crates")
    ap.add_argument("--silent", action="store_true", help="list the functions that leave something unsaid")
    ap.add_argument("--json", metavar="FILE", help="write every public function there")
    ap.add_argument("--calls", nargs="+", metavar="DIR", help="count the calls in these folders' programs")
    ap.add_argument("--check", action="store_true", help="compare with silent.txt")
    ap.add_argument("--write", action="store_true", help="shorten silent.txt and write LIBRARY.md")
    args = ap.parse_args(argv)
    rows = survey(args.root)
    if args.json:
        write(args.json, "".join(json.dumps(row.as_dict(), ensure_ascii=False) + "\n" for row in rows))
    if args.write:
        listed = read_list()
        write(SILENT, HEADER + "".join(line + "\n" for line in (silent_lines(rows) if listed is None else shortened(rows, listed))))
        write(TABLE, TABLE_HEADER + table(rows))
    if args.check:
        new, gone = compare(rows, read_list() or [])
        for line in new:
            print(line)
        for line in gone:
            print("note: no longer silent, so the next `--write` takes it off the list: " + line)
        print("%d public functions, %d of them silent, %d of those new" % (len(rows), len(silent_lines(rows)), len(new)))
        return 1 if new else 0
    if args.calls:
        for n, row in ranked(rows, args.calls):
            print("%6d  %-70s %-20s %s:%d" % (n, row.path, ", ".join(row.lacks), row.file, row.line))
    elif args.silent:
        print("\n".join(silent_lines(rows)))
    elif not args.json and not args.write:
        print(table(rows))
        print(counts(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

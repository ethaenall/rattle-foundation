#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Show what a change took away from our own proofs.

A proof that passes says nothing when the same change made the promise weaker.
This script compares the base and the head of a change, as text, and prints a
table of every contract clause, spec definition, axiom and proof switch that
was removed, added or changed, riskiest first. It fails only when a risky kind
changed and the pull request has no `## Contracts` section that names it.

It reads Git objects only. It never checks a file out, never runs the compiler
and never runs anything from the change: every file is data, read as bytes,
cut off at a size limit and scanned once, front to back, with no recursion and
no regular expression that can backtrack. See contracts.md for what it cannot
see.

    python3 -B -I .github/scripts/contracts.py --base BASE --head HEAD
"""
import argparse
import difflib
import os
import subprocess
import sys
from collections import Counter, defaultdict

MAX_BYTES = 2 * 1024 * 1024  # a larger file is not read, and is reported
MAX_FILES = 4000  # more relevant files than this are not read, and are reported
MAX_ATOMS = 300  # per function and kind of clause
MAX_CITED = 6  # contracts named under a changed definition
MAX_NAMES = 150  # definitions looked up in contracts at once
MAX_CITING_FILES = 3000
MAX_ROWS = 400  # rows printed; the verdict is computed on all of them
CELL = 110  # characters of a before or after cell

ORDERED = ("requires", "ensures", "always")  # clauses of which a text can say whether one is weaker
CLAUSES = ORDERED + ("canceled", "panics_only_if", "spec", "total_if")  # every one that the parser of Rattle takes
READ_SPECS = ("specs/Allows.antt", "specs/Impls.antt")  # the compiler reads these, so no contract has to cite them
WEAK_MARKS = {"unconfined", "partial", "ignore"}  # a function that gains one promises less
STRONG_MARKS = {"total", "never_panics"}  # a function that loses one promises less
SWITCH_LISTS = ("unproved", "unproved_tests", "axioms")
TRIVIAL = {"⊤", "true", "True", "tt", "Unit"}

# Tiers, riskiest first. Tiers 0 and 1 are the risky kinds that need a name in the pull request.
WEAKER, UNKNOWN, NOTE, ADDED = 0, 1, 2, 3
TIER_NAME = {WEAKER: "weaker", UNKNOWN: "unknown", NOTE: "note", ADDED: "added"}


# ---------------------------------------------------------------- output safety

def printable(text):
    """The text with every character that is not printable (controls, bidi marks) turned into `?`."""
    return "".join(c if c.isprintable() else "?" for c in text)


def cell(text, width=CELL):
    """Text safe for a Markdown table cell inside a code span: one line, no backtick, no pipe."""
    text = printable(text).replace("`", "'").replace("|", "¦")
    if len(text) > width:
        text = text[: width - 1] + "…"
    return text


# ---------------------------------------------------------------- Rattle source

def is_word(c):
    return c.isalnum() or c == "_"


def rt_tokens(text):
    """Tokens of Rattle (Rust-like) source as (text, line). Comments are dropped, a string is one token."""
    out = []
    n = len(text)
    i = 0
    line = 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif c.isspace():
            i += 1
        elif c == "/" and text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and text.startswith("/*", i):
            depth = 1
            i += 2
            while i < n and depth:
                if text.startswith("/*", i):
                    depth += 1
                    i += 2
                elif text.startswith("*/", i):
                    depth -= 1
                    i += 2
                else:
                    if text[i] == "\n":
                        line += 1
                    i += 1
        elif c == '"' or (c in "rb" and _starts_string(text, i)):
            start, start_line = i, line
            i, line = _skip_string(text, i, line)
            out.append((text[start:i], start_line))
        elif c == "'":
            # a character literal, or a lifetime
            if i + 2 < n and text[i + 1] == "\\":
                j = text.find("'", i + 2)
                j = n - 1 if j < 0 or j - i > 12 else j
                out.append((text[i : j + 1], line))
                i = j + 1
            elif i + 2 < n and text[i + 2] == "'" and text[i + 1] != "'":
                out.append((text[i : i + 3], line))
                i += 3
            else:
                out.append(("'", line))
                i += 1
        elif is_word(c):
            j = i + 1
            while j < n and (is_word(text[j])):
                j += 1
            out.append((text[i:j], line))
            i = j
        else:
            out.append((c, line))
            i += 1
    return out


def _starts_string(text, i):
    """Whether a string literal with a prefix (r", r#", b", br#") starts at i."""
    j = i
    if text[j] == "b":
        j += 1
    if j < len(text) and text[j] == "r":
        j += 1
        while j < len(text) and text[j] == "#":
            j += 1
    return j < len(text) and text[j] == '"' and j > i and (i == 0 or not is_word(text[i - 1]))


def _skip_string(text, i, line):
    n = len(text)
    hashes = 0
    raw = False
    while text[i] != '"':
        if text[i] == "r":
            raw = True
        elif text[i] == "#":
            hashes += 1
        i += 1
    i += 1
    closer = '"' + "#" * hashes
    while i < n:
        if text[i] == "\n":
            line += 1
        if not raw and text[i] == "\\":
            i += 2
            continue
        if text.startswith(closer, i):
            return i + len(closer), line
        i += 1
    return n, line


class Fn:
    def __init__(self, key, name, line):
        self.key = key
        self.name = name
        self.line = line
        self.marks = {}  # mark name -> line
        self.clauses = []  # (kind, label, tokens, line)


class RtFile:
    def __init__(self):
        self.fns = {}  # key -> Fn
        self.macros = {}  # name -> (tokens, line, has_clauses)
        self.items = {}  # key of an impl, mod or trait, or "the whole file" -> marks
        self.binds = {}  # a name that `use`, `mod x;` or `mod x {` binds -> what it means
        self.modules = {}  # `mod x;` -> the conditions (`cfg`) it carries
        self.ghosts = {}  # key of a ghost member -> (tokens, line, whether a type or a trait declares it)


def match_close(toks, i, opener, closer):
    """Index of the token that closes the one at i, or len(toks) when it is never closed. Iterative."""
    depth = 0
    n = len(toks)
    while i < n:
        t = toks[i][0]
        if t == opener:
            depth += 1
        elif t == closer:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def use_leaves(toks):
    """[(name, path)] that a `use` tree binds; a glob binds `*` plus its prefix. One pass, no recursion."""
    out = []
    bases = [""]
    cur = ""
    for t in toks:
        t = t[0]
        if t == "{":
            bases.append(bases[-1] + cur)
            cur = ""
        elif t in (",", "}"):
            if cur:
                out.append(bases[-1] + cur)
            cur = ""
            if t == "}" and len(bases) > 1:
                bases.pop()
        elif t == "as":
            cur += " as "
        else:
            cur += t
    if cur:
        out.append(bases[-1] + cur)
    leaves = []
    for leaf in out[:2000]:
        path, _, alias = leaf.partition(" as ")
        last = path.rsplit("::", 1)[-1]
        if last == "*":
            leaves.append(("*" + path, path))
        elif last == "self":
            parts = path.split("::")
            leaves.append((alias or (parts[-2] if len(parts) > 1 else path), path))
        else:
            leaves.append((alias or last, path))
    return leaves


def starts_clause(toks, i):
    """Whether the word at i starts a clause, and is no part of a path or a type."""
    after = toks[i + 1][0] if i + 1 < len(toks) else ""
    return toks[i][0] in CLAUSES and (after in ("{", "*") or is_word(after[:1] or " "))


def other_clause(toks, i):
    """`ghost NAME: { .. }` and `for "..." { .. }` stand in a list of clauses too, and more may follow."""
    if i + 2 >= len(toks):
        return False
    if toks[i][0] == "ghost":
        return is_word(toks[i + 1][0][0]) and toks[i + 2][0] == ":"
    return toks[i][0] == "for" and toks[i + 1][0].endswith('"')


def parse_rt(text):
    return parse_tokens(rt_tokens(text))


def parse_tokens(toks):
    n = len(toks)
    result = RtFile()
    scopes = []  # (depth at which the scope's block closes, label)
    depth = 0
    pending = {}  # marks seen since the last item
    inside = ""  # the type whose fields come next
    i = 0
    seen = Counter()

    def qualified(name):
        return "::".join([s[1] for s in scopes] + [name])

    def unique(key):
        seen[key] += 1
        return key if seen[key] == 1 else "%s#%d" % (key, seen[key])

    while i < n:
        t, line = toks[i]
        if t == "#" and i + 1 < n and toks[i + 1][0] in ("[", "!"):
            j = i + 1
            marks = pending
            if toks[j][0] == "!":  # it marks what it is in, and not the next item
                j += 1
                marks = result.items.setdefault("scope " + qualified("the whole file"), {})
            if j < n and toks[j][0] == "[":
                end = match_close(toks, j, "[", "]")
                if j + 1 < n and j + 1 < end and is_word(toks[j + 1][0][0]):
                    name = toks[j + 1][0]
                    if name in ("cfg", "cfg_attr"):  # the condition decides whether the item exists
                        name = " ".join(x[0] for x in toks[j + 1 : end])
                    marks.setdefault(name, toks[j + 1][1])
                i = end + 1
                continue
        if t == "ghost" and i + 3 < n and is_word(toks[i + 1][0][0]) and toks[i + 2][0] in (":", "=", "<"):
            k = i + 2
            if toks[k][0] == "<":  # `ghost inv<T>: { ... }`: the parameters are part of what it says
                angle, m = 0, k
                while m < n and toks[m][0] not in ("{", "}", ";", "ghost"):  # up to the next ghost at most
                    if toks[m][0] == "<":
                        angle += 1
                    elif toks[m][0] == ">" and toks[m - 1][0] not in ("-", "="):  # not the arrow of `Fn() -> u8`
                        angle -= 1
                        if angle == 0:
                            break
                    m += 1
                k = m + 1 if m < n and toks[m][0] == ">" else n
            j = k + 1
            if k < n and toks[k][0] in (":", "=") and j < n and toks[j][0] == "{":
                end = match_close(toks, j, "{", "}")
                said = [x[0] for x in toks[i + 2 : k]] + [x[0] for x in toks[j + 1 : end]]
                if end + 2 < n and toks[end + 1][0] == "=" and toks[end + 2][0] == "{":  # `ghost x: { T } = { default }`
                    end2 = match_close(toks, end + 2, "{", "}")
                    said += ["="] + [x[0] for x in toks[end + 3 : end2]]
                    end = end2
                elif end + 1 < n and toks[end + 1][0] == "=":  # a default without braces: up to the `;`
                    m = end + 1
                    while m < n and toks[m][0] not in (";", "}", "ghost"):
                        m += 1
                    said += [x[0] for x in toks[end + 1 : m]]
                    end = m - 1
                key = unique("ghost " + qualified(toks[i + 1][0]))
                result.ghosts[key] = (tuple(said), line, toks[k][0] == ":")
                i = end + 1
                continue
            elif k < n and toks[k][0] == "=":  # `ghost x = value;`: everything up to the `;`
                m = k + 1
                while m < n and toks[m][0] not in (";", "}", "ghost"):
                    m += 1
                key = unique("ghost " + qualified(toks[i + 1][0]))
                result.ghosts[key] = (tuple(x[0] for x in toks[i + 2 : m]), line, False)
                i = m
                continue
        if t in ("struct", "enum", "union") and i + 1 < n and is_word(toks[i + 1][0][0]):
            inside = toks[i + 1][0]  # so that a ghost field is known by its type
        if t == "{":
            depth += 1
            if inside:
                scopes.append((depth, inside))
                inside = ""
            pending = {}
        elif t == "}":
            depth -= 1
            while scopes and scopes[-1][0] > depth:
                scopes.pop()
            pending = {}
        elif t == ";" or t in ("struct", "enum", "union", "type", "static"):
            pending = {}
            if t == ";":
                inside = ""
        elif t == "macro_rules" and i + 2 < n and toks[i + 1][0] == "!":
            name = toks[i + 2][0]
            j = i + 3
            opener = toks[j][0] if j < n else "{"
            closer = {"{": "}", "(": ")", "[": "]"}.get(opener, "}")
            end = match_close(toks, j, opener, closer)
            body = [x[0] for x in toks[j + 1 : end]]
            inner = Counter(c[:3] for f in parse_tokens(toks[j + 1 : end]).fns.values() for c in f.clauses)
            result.macros[unique("macro " + name)] = (body, line, inner)
            pending = {}
            i = end + 1
            continue
        elif t == "use" and i + 1 < n and (i == 0 or toks[i - 1][0] != "."):
            j = i + 1
            while j < n and toks[j][0] != ";":
                j += 1
            public = "pub " if i and toks[i - 1][0] in ("pub", ")") else ""
            for name, target in use_leaves(toks[i + 1 : j]):
                result.binds[name] = public + target
            pending = {}
            i = j + 1
            continue
        elif t in ("impl", "trait", "mod") and i + 1 < n:
            j = i + 1
            while j < n and toks[j][0] not in ("{", ";"):
                j += 1
            if t == "mod" and j == i + 2 and j < n and is_word(toks[i + 1][0][0]):
                result.binds[toks[i + 1][0]] = "mod" if toks[j][0] == ";" else "mod {}"
                if toks[j][0] == ";":
                    result.modules[toks[i + 1][0]] = tuple(sorted(m for m in pending if m.startswith("cfg")))
            label = " ".join(x[0] for x in toks[i:j])[:200]
            if j < n and toks[j][0] == "{":
                key = unique("scope " + qualified(label))
                result.items[key] = dict(pending)
                depth += 1
                scopes.append((depth, label))
                i = j + 1
                pending = {}
                continue
            pending = {}
            i = j
            continue
        elif t == "fn" and i + 1 < n and (is_word(toks[i + 1][0][0]) or (toks[i + 1][0] == "$" and i + 2 < n)):
            skip = 1 if toks[i + 1][0] == "$" else 0  # a function made by a macro is named `$name`
            name = ("$" if skip else "") + toks[i + 1 + skip][0]
            fn = Fn(unique(qualified(name)), name, line)
            fn.marks = pending
            pending = {}
            j = i + 2 + skip
            nest = 0
            while j < n:
                x = toks[j][0]
                if x in ("(", "["):
                    nest += 1
                elif x in (")", "]"):
                    nest -= 1
                elif nest <= 0 and (x in ("{", ";") or starts_clause(toks, j) or other_clause(toks, j)):
                    break
                j += 1
            while j < n and (starts_clause(toks, j) or other_clause(toks, j)):
                kind = toks[j][0]
                clause_line = toks[j][1]
                j += 1
                if j < n and toks[j][0] == "*":
                    kind += "*"
                    j += 1
                label = []
                while j < n and toks[j][0] not in ("{", ";") and not (starts_clause(toks, j) or other_clause(toks, j)):
                    label.append(toks[j][0])
                    j += 1
                if j < n and toks[j][0] == "{":
                    end = match_close(toks, j, "{", "}")
                    fn.clauses.append((kind, " ".join(label), tuple(x[0] for x in toks[j + 1 : end]), clause_line))
                    j = end + 1
                else:
                    break
            result.fns[fn.key] = fn
            if j < n and toks[j][0] == "{":
                depth += 1
                scopes.append((depth, name))
                j += 1
            i = j
            continue
        i += 1
    return result


# ---------------------------------------------------------------- contracts as atoms

def strip_parens(toks):
    toks = list(toks)
    while len(toks) >= 2 and toks[0] == "(" and toks[-1] == ")" and _closes_last(toks):
        toks = toks[1:-1]
    return toks


def _closes_last(toks):
    depth = 0
    for k, t in enumerate(toks):
        if t in "([{" and len(t) == 1:
            depth += 1
        elif t in ")]}" and len(t) == 1:
            depth -= 1
            if depth == 0:
                return k == len(toks) - 1
    return False


def split_top(toks, seps):
    parts = []
    depth = 0
    cur = []
    for t in toks:
        if len(t) == 1 and t in "([{":
            depth += 1
        elif len(t) == 1 and t in ")]}":
            depth -= 1
        if depth == 0 and t in seps:
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    parts.append(cur)
    return parts


def atoms(toks, limit=MAX_ATOMS):
    """The conjuncts of a clause, as (frozenset of premises, conclusion). `P → (A × B)` gives P→A and P→B."""
    out = []
    stack = [(strip_parens(toks), ())]
    while stack and len(out) < limit:
        cur, prem = stack.pop()
        if not cur:
            continue
        parts = split_top(cur, ("→",))
        if len(parts) > 1:
            head = " ".join(strip_parens(parts[0]))
            rest = [t for k, p in enumerate(parts[1:]) for t in (p if k == 0 else ["→"] + p)]
            stack.append((strip_parens(rest), prem + (head,)))
            continue
        parts = split_top(cur, ("×", "∧"))
        if len(parts) > 1:
            for p in reversed(parts):
                stack.append((strip_parens(p), prem))
            continue
        out.append((frozenset(prem), " ".join(cur)))
    return out


def atom_text(atom):
    prem, concl = atom
    return " → ".join(sorted(prem) + [concl]) if prem else concl


def similarity(a, b):
    return difflib.SequenceMatcher(None, a[:600], b[:600], autojunk=False).ratio()


def compare_atoms(old, new, requires=False):
    """Pair what was lost with what was gained.

    Returns (rows, lost_only, gained_only); a row is (tier, why, old atom, new atom).
    For `requires` the direction of strong and weak is reversed: a premise added to a precondition
    asks less of the caller.
    """
    lost = [a for a in dict.fromkeys(old) if a not in set(new)]
    gained = [a for a in dict.fromkeys(new) if a not in set(old)]
    rows = []
    for a in list(lost):
        match = None
        for g in gained:
            if g[1] == a[1]:
                match = g
                break
        if match is not None:
            more = match[0] > a[0]
            fewer = match[0] < a[0]
            if more:
                rows.append((NOTE if requires else WEAKER, "assumption added", a, match))
            elif fewer:
                rows.append((WEAKER if requires else NOTE, "assumption removed", a, match))
            else:
                rows.append((UNKNOWN, "premises changed", a, match))
            lost.remove(a)
            gained.remove(match)
    for a in list(lost):
        for g in gained:
            if g[1] in TRIVIAL and a[1] not in TRIVIAL and g[0] == a[0]:
                rows.append((WEAKER, "made trivial", a, g))
                lost.remove(a)
                gained.remove(g)
                break
    for a in list(lost):
        best, score = None, 0.5
        for g in gained:
            s = similarity(atom_text(a), atom_text(g))
            if s >= score:
                best, score = g, s
        if best is not None:
            rows.append((UNKNOWN, "changed", a, best))
            lost.remove(a)
            gained.remove(best)
    return rows, lost, gained


def diff_fns(old, new, path_old, path_new, rows):
    """Compare two parsed functions (same key). Appends Rows."""
    name = new.name
    where = dict(path=path_new, subject=name)
    for mark in sorted(set(new.marks) - set(old.marks)):
        if mark in WEAK_MARKS:
            rows.append(Row(WEAKER, "mark added #[%s]" % mark, line=new.marks[mark], after="#[%s]" % mark, **where))
    for mark in sorted(set(old.marks) - set(new.marks)):
        if mark in STRONG_MARKS:
            rows.append(Row(WEAKER, "mark dropped #[%s]" % mark, line=new.line, before="#[%s]" % mark, **where))
    if old.clauses or new.clauses or old.key.startswith("scope "):
        for mark in sorted(set(old.marks) ^ set(new.marks)):
            if mark.startswith("cfg"):  # a condition can switch a contract off, as `#[cfg(any())]` does
                added = mark in new.marks
                rows.append(Row(UNKNOWN, "condition %s" % ("added" if added else "dropped"), line=new.marks.get(mark, new.line),
                                before="" if added else "#[%s]" % mark, after="#[%s]" % mark if added else "", **where))
    kinds = []
    for kind, _, _, _ in old.clauses + new.clauses:
        if kind not in kinds:
            kinds.append(kind)
    for kind in kinds:
        olds = [c for c in old.clauses if c[0] == kind]
        news = [c for c in new.clauses if c[0] == kind]
        if [(c[1], c[2]) for c in olds] == [(c[1], c[2]) for c in news]:
            continue
        is_req = kind.startswith("requires")
        old_atoms = [(a, c) for c in olds for a in atoms(c[2])]
        new_atoms = [(a, c) for c in news for a in atoms(c[2])]
        if any(sum(1 for a, c in group if c is it) >= MAX_ATOMS for group in (old_atoms, new_atoms) for _, it in group[:: MAX_ATOMS]):
            rows.append(Row(UNKNOWN, "%s changed, and is too long to compare" % kind, line=new.line, **where))
        first = len(rows)
        pairs, lost, gained = compare_atoms([a for a, _ in old_atoms], [a for a, _ in new_atoms], is_req)

        def clause_of(atom, group):
            for a, c in group:
                if a == atom:
                    return c
            return None

        for tier, why, a, g in pairs:
            co, cn = clause_of(a, old_atoms), clause_of(g, new_atoms)
            rows.append(Row(tier, "%s %s (%s)" % (kind, "weakened" if tier == WEAKER else "changed", why), before=atom_text(a),
                            after=atom_text(g), line=cn[3], label=cn[1] or co[1], **where))
        for a in lost:
            co = clause_of(a, old_atoms)
            if is_req:
                rows.append(Row(NOTE, "%s removed" % kind, before=atom_text(a), line=new.line, label=co[1], **where))
            else:
                rows.append(Row(WEAKER, "%s removed" % kind, before=atom_text(a), line=new.line, label=co[1], **where))
        for g in gained:
            cn = clause_of(g, new_atoms)
            if is_req:
                rows.append(Row(WEAKER, "%s added" % kind, after=atom_text(g), line=cn[3], label=cn[1], **where))
            elif g[1] in TRIVIAL and not g[0]:
                rows.append(Row(NOTE, "%s added, trivial" % kind, after=atom_text(g), line=cn[3], label=cn[1], **where))
            else:
                rows.append(Row(ADDED, "%s added" % kind, after=atom_text(g), line=cn[3], label=cn[1], **where))
        if kind.rstrip("*") not in ORDERED and len(rows) == first and len(olds) == len(news) and sorted(c[1] for c in olds) != sorted(c[1] for c in news):
            # the same text under other names: the name of a `spec` or `canceled` clause says which one it is (a renamed `ensures` is harmless, as it always was)
            rows.append(Row(UNKNOWN, "%s renamed" % kind, line=new.line, before=", ".join(sorted(str(c[1]) for c in olds)),
                            after=", ".join(sorted(str(c[1]) for c in news)), **where))
        if kind.rstrip("*") not in ORDERED:
            for row in rows[first:]:
                row.tier = UNKNOWN


# ---------------------------------------------------------------- AnTT source

DECL_WORDS = {"abbrev", "def", "data", "record", "class", "instance", "opaque", "axiom", "postulate", "theorem",
              "lemma", "unfolding", "unfoldable", "pub", "mod", "primitive", "syntax", "notation", "private",
              "inline", "irreducible", "unsafe"}
MODIFIERS = DECL_WORDS - {"mod"}
AXIOM_WORDS = {"axiom", "postulate"}


def antt_lines(text):
    """The lines of AnTT source without comments (`--` and nested `{- -}`); strings are kept."""
    out = []
    depth = 0
    for raw in text.split("\n"):
        keep = []
        i, n = 0, len(raw)
        in_string = False
        while i < n:
            c = raw[i]
            if depth:
                if raw.startswith("{-", i):
                    depth += 1
                    i += 2
                elif raw.startswith("-}", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
                continue
            if in_string:
                keep.append(c)
                if c == "\\" and i + 1 < n:
                    keep.append(raw[i + 1])
                    i += 1
                elif c == '"':
                    in_string = False
                i += 1
            elif c == '"':
                in_string = True
                keep.append(c)
                i += 1
            elif raw.startswith("{-", i):
                depth += 1
                i += 2
            elif raw.startswith("--", i) and (i == 0 or raw[i - 1].isspace() or raw[i - 1] in "([{"):
                break
            else:
                keep.append(c)
                i += 1
        out.append("".join(keep))
    return out


def starts_signature(words):
    """Whether a line is `name : ..` or `name {levels} : ..`, which is where a definition with no keyword starts."""
    if words[0] in ("}", ")", "]"):
        return False
    k = 1
    if words[1:2] and words[1].startswith("{"):  # the level names, in as many words as they are written
        depth = 0
        while k < len(words):
            if words[k] in (":", "="):  # a clause's `{x = p}`
                return False
            depth += words[k].count("{") - words[k].count("}")
            k += 1
            if depth <= 0:
                break
        if depth or not words[k - 1].endswith("}"):
            return False
    return words[k : k + 1] == [":"]


def is_mark(words, k):
    """Whether words[k] stands in front of what it defines. `abbrev instance : ..` defines `instance`."""
    if starts_signature(words[k:]):
        return False
    if words[k] == "pattern":
        return words[k + 1 : k + 2] in (["abbrev"], ["unfoldable"], ["pub"])
    if words[k] in ("ruleset", "instances"):  # a set of lemmas: `ruleset NAME = (..)`
        return words[k + 2 : k + 3] == ["="]
    return words[k] in MODIFIERS


def header_goes_on(header, words):
    """Whether a line still belongs to the `mod` header `header`, which has not reached its `where`."""
    text = " ".join(header)
    unclosed = sum(map(text.count, "([{⦃")) > sum(map(text.count, ")]}⦄"))
    return header[-1] != "where" and (unclosed or words[0][0] in "([{⦃" or words[-1] == "where")


def opens_mutual(words):
    """Whether a line is `mutual`, with or without the marks that AnTT takes in front of it (`abbrev mutual`)."""
    return words[-1] == "mutual" and all(w in MODIFIERS or w == "pattern" for w in words[:-1])


def parse_antt(text):
    """Top-level items as {key: (kind words, tokens, line)}; a key is `mod::name`, and repeats as `name#2`.

    An item starts at a keyword or at `name :`. A line `unfolding NAME` starts none: it belongs to the definition
    that it stands in or before. A `mod` header, in as many lines as it takes to its `where`, is an item of its own;
    the definitions indented under it are items too. So are those under `mutual`, however it is marked: the `mutual`
    line and the block's own lines, which stand before its first definition, are words of each of its definitions.
    """
    items = {}
    seen = Counter()
    current = None
    mods = []  # [indent of the `mod` or `mutual` line, indent of its first child or None, name, block or None]

    def close():
        nonlocal current
        block = mods.pop()[3]
        if block and not block["members"]:  # no definition took its words: none may be lost
            if current is None:
                current = "mutual"
                seen[current] += 1
                items[current] = [(), [], block["at"]]
            items[current][1].extend(block["head"] + block["lines"])

    for number, raw in enumerate(antt_lines(text), 1):
        if not raw.strip():
            continue
        words = raw.split()
        indent = len(raw) - len(raw.lstrip())
        while mods and indent <= mods[-1][0] and words[0] not in ("}", ")"):
            close()
        if mods and mods[-1][1] is None and not mods[-1][3] and indent > mods[-1][0] and header_goes_on(items[current][1], words):
            items[current][1].extend(words)
            continue
        if mods and mods[-1][1] is None:
            mods[-1][1] = indent
        top = (indent == 0) if not mods else (indent == mods[-1][1])
        if top and opens_mutual(words):
            mods.append([indent, None, "", {"head": words, "lines": [], "members": 0, "at": number}])
            continue
        block = mods[-1][3] if mods else None
        # before the first item there is none to belong to, and no line may be lost
        starts = words[0] in DECL_WORDS and (words[0] != "unfolding" or current is None) or words[0] not in DECL_WORDS and is_mark(words, 0) or starts_signature(words)
        if block and not block["members"] and not (top and starts and words[0] != "unfolding"):
            block["lines"].extend(words)  # the block's own `unfolding` line
            continue
        if top and starts:
            lead = []
            k = 0
            while k < len(words) and is_mark(words, k):
                lead.append(words[k])
                k += 1
            is_mod = k < len(words) and words[k] == "mod"
            if is_mod:
                lead, k = lead + ["mod"], k + 1
            name = words[k].rstrip(":") if k < len(words) else "?"
            qualified = "::".join([m[2] for m in mods if m[2]] + [name])
            seen[qualified] += 1
            key = qualified if seen[qualified] == 1 else "%s#%d" % (qualified, seen[qualified])
            current = key
            blocks = [m[3] for m in mods if m[3]]
            own = [word for b in blocks for word in b["head"] + b["lines"]]
            for b in blocks:
                b["members"] += 1
            items[key] = [tuple(lead), own + words, number]
            if is_mod:
                mods.append([indent, None, name, None])
        elif current is not None:
            items[current][1].extend(words)
    while mods:
        close()
    return {k: (v[0], tuple(v[1]), v[2]) for k, v in items.items()}


def antt_imports(text):
    """{name: module} for the `from M use a, b` lines of a spec file."""
    out = {}
    module = None
    for raw in antt_lines(text):
        if not raw.strip():
            continue
        if raw[0].isspace():
            names = raw if module else ""
        else:
            words = raw.split()
            module = words[1] if words[0] == "from" and "use" in words[2:] and len(words) > 3 else None
            names = " ".join(words[words.index("use") + 1 :]) if module else ""
        for piece in names.split(","):
            if piece.strip():
                out[piece.strip()] = module
    return out


def is_spec_path(path):
    return "/specs/" in "/" + path or path.startswith("rattle/logic/")


def antt_crate(path):
    if "/specs/" in "/" + path:
        return ("/" + path).split("/specs/")[0].lstrip("/")
    return path.rsplit("/", 1)[0] if "/" in path else ""


def rt_crate(path):
    if "/src/" in path:
        return path.split("/src/")[0]
    return path.rsplit("/", 1)[0] if "/" in path else ""


def first_difference(old, new, context=6):
    """The tokens that differ between two token lists, with some context either side."""
    k = 0
    while k < len(old) and k < len(new) and old[k] == new[k]:
        k += 1
    m = 0
    while m < len(old) - k and m < len(new) - k and old[-1 - m] == new[-1 - m]:
        m += 1
    lo = max(0, k - context)
    a = old[lo : len(old) - m + context if m else len(old)]
    b = new[lo : len(new) - m + context if m else len(new)]
    return " ".join(a), " ".join(b)


# ---------------------------------------------------------------- Bazel source

def bazel_tokens(text):
    out = []
    n = len(text)
    i = 0
    line = 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif c.isspace():
            i += 1
        elif c == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c in "\"'":
            quote = c * 3 if text.startswith(c * 3, i) else c
            j = i + len(quote)
            while j < n and not text.startswith(quote, j):
                if text[j] == "\\":
                    j += 1
                if j < n and text[j] == "\n":
                    line += 1
                j += 1
            out.append((text[i : j + len(quote)], line))
            i = j + len(quote)
        elif is_word(c) or c == ".":
            j = i + 1
            while j < n and (is_word(text[j]) or text[j] == "."):
                j += 1
            out.append((text[i:j], line))
            i = j
        else:
            out.append((c, line))
            i += 1
    return out


def assignment_end(toks, i):
    """Index after the value of the top-level `NAME = value` that starts at i (a new line at depth 0 ends it)."""
    depth = 0
    for j in range(i + 2, len(toks)):
        t = toks[j][0]
        depth += 1 if t in ("[", "(", "{") else -1 if t in ("]", ")", "}") else 0
        if depth <= 0 and j + 1 < len(toks) and toks[j + 1][1] > toks[j][1] and t not in ("+", "=", ",", "(", "[", "{") \
                and toks[j + 1][0] not in ("+", ".", "for", "if", "else", "in", "and", "or"):
            return j + 1
    return len(toks)


def expand_names(tokens, consts):
    """The tokens with each name that the file assigned at top level replaced by its value, in parentheses."""
    for _ in range(3):
        out = []
        changed = False
        for k, t in enumerate(tokens):
            if t in consts and not (k + 1 < len(tokens) and tokens[k + 1] == "="):
                out += ["("] + consts[t] + [")"]
                changed = True
            else:
                out.append(t)
        tokens = out
        if not changed or len(tokens) > 20000:
            break
    return tokens


def srcs_parts(tokens):
    """(patterns, excluded, other) of a `srcs`-like value: its strings, the strings in `exclude = [...]`,
    and every word or sign that is neither (select, +, for, a name, allow_empty, ...)."""
    include, exclude, other = set(), set(), set()
    depth = 0
    skip_to = None  # depth at which an exclude list closes
    k = 0
    while k < len(tokens):
        t = tokens[k]
        if t in ("[", "(", "{"):
            depth += 1
        elif t in ("]", ")", "}"):
            depth -= 1
            if skip_to is not None and depth < skip_to:
                skip_to = None
        elif t[:1] in "\"'":
            (exclude if skip_to is not None else include).add(t)
        elif t == "exclude" and k + 2 < len(tokens) and tokens[k + 1] == "=":
            other.add("exclude")
            skip_to = depth + 1
            k += 1
        elif t not in (",", "=", "glob"):
            other.add(t)
        k += 1
    return include, exclude, other


def parse_bazel(text):
    """Rules as {key: (kind, attrs, line)} and loops as {key: items}; attrs map a name to its tokens."""
    toks = bazel_tokens(text)
    n = len(toks)
    rules = {}
    loops = {}
    seen = Counter()
    opened = []  # stack of (index of the opener, rules recorded when it opened)
    i = 0
    first_call = {}
    calls_in = []
    consts = {}  # NAME = value at top level, so that `srcs = NAME` is read with its value
    while i < n:
        t = toks[i][0]
        if not opened and i + 2 < n and is_word(t[0]) and toks[i + 1][0] == "=" and toks[i + 2][0] != "=":
            consts[t] = [x[0] for x in toks[i + 2 : assignment_end(toks, i)]][:5000]
        if t in ("[", "(", "{"):
            opened.append((i, len(calls_in)))
            if t == "(" and i > 0 and is_word(toks[i - 1][0][0]) and toks[i - 1][0] not in ("for", "in", "if", "not", "else", "and", "or"):
                end = match_close(toks, i, "(", ")")
                args = split_top([x[0] for x in toks[i + 1 : end]], (",",))
                attrs = {}
                for arg in args:
                    if len(arg) >= 2 and arg[1] == "=" and is_word(arg[0][0]):
                        attrs[arg[0]] = expand_names(arg[2:], consts) if consts else arg[2:]
                if "name" in attrs:
                    kind = toks[i - 1][0]
                    base = "%s %s" % (kind, " ".join(attrs["name"]))
                    seen[base] += 1
                    key = base if seen[base] == 1 else "%s#%d" % (base, seen[base])
                    rules[key] = (kind, attrs, toks[i - 1][1])
                    calls_in.append(key)
        elif t in ("]", ")", "}"):
            if opened:
                start, mark = opened.pop()
                if t == "]":
                    # a comprehension: `for names in LIST` inside this bracket
                    depth = 0
                    for k in range(start + 1, i):
                        x = toks[k][0]
                        if x in ("[", "(", "{"):
                            depth += 1
                        elif x in ("]", ")", "}"):
                            depth -= 1
                        elif x == "for" and depth == 0 and calls_in[mark:]:
                            j = k + 1
                            while j < i and toks[j][0] != "in":
                                j += 1
                            source = [x[0] for x in toks[j + 1 : i]]
                            if source and source[0] == "[" and source[-1] == "]":
                                items = split_top(source[1:-1], (",",))
                                loops[calls_in[mark]] = [" ".join(x) for x in items if x]
                            break
        i += 1
    return rules, loops


# ---------------------------------------------------------------- rows

class Row:
    def __init__(self, tier, kind, path, subject, line=0, before="", after="", label="", cited=None, base_side=False):
        self.tier = tier
        self.kind = kind
        self.path = path
        self.subject = subject
        self.line = line
        self.before = before
        self.after = after
        self.label = label
        self.cited = cited or []
        self.base_side = base_side

    @property
    def risky(self):
        return self.tier <= UNKNOWN

    def sort_key(self):
        return (self.tier, self.path, self.line, self.kind)

    def names(self):
        """What a `## Contracts` section may say to name this row: its subject, its file or its folder."""
        out = [self.subject, self.path]
        if "/" in self.path:
            out.append(self.path.rsplit("/", 1)[0])
        return [x for x in out if x]


def rule_rows(path, old, new, rows):
    """Proof switches of one BUILD.bazel."""
    old_rules, old_loops = old
    new_rules, new_loops = new
    for key in sorted(set(old_rules) | set(new_rules)):
        o, nw = old_rules.get(key), new_rules.get(key)
        subject = key.split(" ", 1)[1] if " " in key else key
        if o is None:
            kind, attrs, line = nw
            if attrs.get("proved") == ["False"]:
                tests = any(part in ("tests", "test", "examples") for part in path.split("/"))
                rows.append(Row(NOTE if tests else UNKNOWN, "target added with proved = False", path, subject, line, after="proved = False"))
            for sw in SWITCH_LISTS:
                if attrs.get(sw) and attrs[sw] != ["[", "]"]:
                    rows.append(Row(UNKNOWN, "target added with %s" % sw, path, subject, line, after="%s = %s" % (sw, cell(" ".join(attrs[sw])))))
            continue
        if nw is None:
            kind = o[0]
            if "test" in kind or "proved" in o[1]:
                rows.append(Row(UNKNOWN, "target removed (%s)" % kind, path, subject, o[2], before=key, base_side=True))
            continue
        kind, attrs, line = nw
        _, oattrs, _ = o
        for sw in ("proved", "proves_on_build"):
            a, b = oattrs.get(sw), attrs.get(sw)
            if a != b:
                if b == ["False"]:
                    rows.append(Row(WEAKER, "%s = False" % sw, path, subject, line, before=sw + " = " + (" ".join(a) if a else "(default)"), after=sw + " = False"))
                else:
                    rows.append(Row(NOTE, "%s changed" % sw, path, subject, line, before=" ".join(a or ["(default)"]), after=" ".join(b or ["(default)"])))
        for sw in SWITCH_LISTS:
            a, b = oattrs.get(sw, []), attrs.get(sw, [])
            if a != b:
                ai = set(x for x in a if x not in "[](),")
                bi = set(x for x in b if x not in "[](),")
                if bi - ai:
                    rows.append(Row(WEAKER, "%s grew" % sw, path, subject, line, before=" ".join(a), after=" ".join(b)))
                elif ai - bi:
                    rows.append(Row(NOTE, "%s shrank" % sw, path, subject, line, before=" ".join(a), after=" ".join(b)))
                else:
                    rows.append(Row(UNKNOWN, "%s changed" % sw, path, subject, line, before=" ".join(a), after=" ".join(b)))
        for sw in ("srcs", "root", "src"):  # a file that leaves the target takes its contracts with it
            a, b = oattrs.get(sw), attrs.get(sw)
            if a is not None and a != b:
                ai, ae, ao = srcs_parts(a)
                bi, be, bo = srcs_parts(b or [])
                # a target keeps its files only if every old pattern stays and nothing is excluded or computed anew
                if b is None or not ai or ai - bi or be - ae or bo - ao:
                    rows.append(Row(UNKNOWN, "%s of a target changed" % sw, path, subject, line, before=" ".join(a), after=" ".join(b or [])))
        a, b = oattrs.get("tags", []), attrs.get("tags", [])
        if a != b and '"manual"' in b and '"manual"' not in a:
            rows.append(Row(UNKNOWN, "target tagged manual", path, subject, line, before=" ".join(a), after=" ".join(b)))
        if "test" in kind or "program" in kind:
            for sw in ("status", "expected"):
                if oattrs.get(sw) != attrs.get(sw):
                    rows.append(Row(UNKNOWN, "%s of a test changed" % sw, path, subject, line,
                                    before=" ".join(oattrs.get(sw, ["(none)"])), after=" ".join(attrs.get(sw, ["(none)"]))))
            for sw in ("deps", "data", "args", "crate", "program"):
                a, b = oattrs.get(sw), attrs.get(sw)
                if a != b and a is not None:
                    ai = set(x for x in a if x not in "[](),")
                    bi = set(x for x in (b or []) if x not in "[](),")
                    if ai - bi:
                        rows.append(Row(UNKNOWN, "%s of a test lost %s" % (sw, cell(", ".join(sorted(ai - bi)), 60)), path, subject, line,
                                        before=" ".join(a), after=" ".join(b or [])))
    for key in sorted(set(old_loops) | set(new_loops)):
        a, b = old_loops.get(key, []), new_loops.get(key, [])
        removed = [x for x in a if x not in b]
        if key in old_loops and removed:
            kind = key.split(" ", 1)[0]
            tier = UNKNOWN if "test" in kind or "program" in kind else NOTE
            for x in removed:
                rows.append(Row(tier, "target taken out of a list", path, key.split(" ", 1)[1], 0, before=x, base_side=True))


# ---------------------------------------------------------------- the comparison

class Source:
    """Where files come from: Git objects of a repository, never a checkout."""

    def __init__(self, repo):
        self.repo = repo
        self.links = []  # the changed paths that are, or were, a link or a submodule

    def run(self, args, data=None):
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
        proc = subprocess.run(["git", "-c", "core.quotepath=off", "-c", "protocol.ext.allow=never"] + args, cwd=self.repo,
                              input=data, capture_output=True, env=env, timeout=600)
        if proc.returncode != 0:
            raise RuntimeError("git %s failed: %s" % (args[0], printable(proc.stderr.decode("utf-8", "replace"))[:300]))
        return proc.stdout

    def changed(self, base, head):
        """[(path, old sha or None, new sha or None)] for regular files."""
        out = self.run(["diff-tree", "-r", "-z", "--raw", "--no-renames", "--no-abbrev", base, head])
        parts = out.split(b"\0")
        files = []
        k = 0
        while k + 1 < len(parts):
            meta = parts[k].decode("ascii", "replace")
            path = parts[k + 1].decode("utf-8", "replace")
            k += 2
            fields = meta.lstrip(":").split()
            if len(fields) < 5:
                continue
            old_mode, new_mode, old_sha, new_sha = fields[:4]
            zero = "0" * len(old_sha)
            if "120000" in (old_mode, new_mode) or "160000" in (old_mode, new_mode):
                self.links.append(path)  # a link or a submodule: its content is a path, not source
                old_sha = zero if old_mode in ("120000", "160000") else old_sha
                new_sha = zero if new_mode in ("120000", "160000") else new_sha
                if old_sha == new_sha:
                    continue
            files.append((path, None if old_sha == zero else old_sha, None if new_sha == zero else new_sha))
        return files

    def blobs(self, shas):
        """{sha: text or None}; None when the blob is over the limit."""
        shas = sorted(set(s for s in shas if s))
        if not shas:
            return {}
        sizes = {}
        listing = self.run(["cat-file", "--batch-check"], ("\n".join(shas) + "\n").encode())
        for line in listing.decode("ascii", "replace").splitlines():
            f = line.split()
            if len(f) == 3 and f[1] == "blob":
                sizes[f[0]] = int(f[2])
        wanted = [s for s in shas if s in sizes and sizes[s] <= MAX_BYTES]
        out = {s: None for s in shas}
        if wanted:
            data = self.run(["cat-file", "--batch"], ("\n".join(wanted) + "\n").encode())
            pos = 0
            for _ in wanted:
                eol = data.index(b"\n", pos)
                f = data[pos:eol].split()
                size = int(f[2])
                out[f[0].decode()] = data[eol + 1 : eol + 1 + size].decode("utf-8", "replace")
                pos = eol + 1 + size + 1
        return out

    def grep(self, rev, words, glob, whole_word=True):
        """Paths in rev whose text holds one of the words (or, whole_word False, one of the strings)."""
        args = ["grep", "-l", "-I", "-F", "--no-color", "-z"] + (["-w"] if whole_word else [])
        for w in words:
            args += ["-e", w]
        try:
            out = self.run(args + [rev, "--", glob])
        except RuntimeError:
            return []
        prefix = (rev + ":").encode()
        paths = []
        for p in out.split(b"\0"):
            if p.startswith(prefix):
                p = p[len(prefix):]
            if p:
                paths.append(p.decode("utf-8", "replace"))
        return paths

    def read_many(self, rev, paths):
        """{path: text or None} for paths of rev, in two Git calls."""
        paths = [p for p in dict.fromkeys(paths) if "\n" not in p]
        if not paths:
            return {}
        listing = self.run(["cat-file", "--batch-check"], "".join("%s:%s\n" % (rev, p) for p in paths).encode())
        shas = []
        for line in listing.decode("utf-8", "replace").splitlines():
            f = line.rsplit(" ", 2)
            shas.append(f[0] if len(f) == 3 and f[1] == "blob" else None)
        got = self.blobs(shas)
        return {p: got.get(s) if s else None for p, s in zip(paths, shas)}

    def merge_base(self, a, b):
        return self.run(["merge-base", a, b]).decode().strip()

    def read(self, rev, path):
        try:
            sha = self.run(["rev-parse", "--verify", "-q", "%s:%s" % (rev, path)]).decode().strip()
        except RuntimeError:
            return None
        return next(iter(self.blobs([sha]).values()), None)


def relevant(path):
    base = path.rsplit("/", 1)[-1]
    return path.endswith(".rt") or path.endswith(".antt") or base == "BUILD.bazel"




# ---------------------------------------------------------------- snapshots

class Snapshot:
    """What the relevant files of one side hold."""

    def __init__(self):
        self.fns = {}  # (crate, key) -> (Fn, path)
        self.ghosts = {}  # (path, key) -> (tokens, line, declared)
        self.macros = {}  # (crate, key) -> (tokens, line, has clauses, path)
        self.defs = {}  # (crate, key) -> (kinds, tokens, line, path)
        self.axioms = defaultdict(list)  # (crate, name) -> [(path, line, tokens)]
        self.bazel = {}  # path -> (rules, loops)
        self.binds = {}  # path -> what each name that `use` and `mod` bind means
        self.modules = {}  # path -> `mod x;` -> its conditions
        self.clause_words = {}  # path -> every token of its contract clauses
        self.imports = {}  # path -> spec imports: name -> module
        self.paths = set()


def snapshot(entries, rows, base_side):
    """entries: [(path, text or None)]. A file that cannot be read becomes an unknown row, never nothing."""
    snap = Snapshot()
    for path, text in entries:
        snap.paths.add(path)
        if text is None:
            rows.append(Row(UNKNOWN, "file too large to read", path, path, 0, base_side=base_side))
            continue
        try:
            if path.endswith(".rt"):
                parsed = parse_rt(text)
                crate = rt_crate(path)
                for key, fn in parsed.fns.items():
                    snap.fns[(path, key)] = (fn, path)  # also one with no contract: a name that lost its promise
                snap.binds[path] = parsed.binds
                snap.modules[path] = parsed.modules
                snap.clause_words[path] = {t for fn in parsed.fns.values() for c in fn.clauses for t in c[2]}
                for key, ghost in parsed.ghosts.items():
                    snap.ghosts[(path, key)] = ghost
                for key, (body, line, inner) in parsed.macros.items():
                    snap.macros[(path, key)] = (tuple(body), line, inner, path)
                for key, marks in parsed.items.items():
                    scope = Fn(key, key, 0)
                    scope.marks = marks
                    snap.fns[(path, key)] = (scope, path)
            elif path.endswith(".antt"):
                spec = is_spec_path(path)
                crate = antt_crate(path)
                if spec:
                    snap.imports[path] = antt_imports(text)
                for key, (kinds, toks, line) in parse_antt(text).items():
                    if set(kinds) & AXIOM_WORDS:
                        snap.axioms[(crate, key)].append((path, line, tuple(toks)))
                    if spec:
                        snap.defs[(path, key)] = (kinds, toks, line, path)
            else:
                snap.bazel[path] = parse_bazel(text)
        except Exception as error:  # a file the parser cannot take is reported, never skipped
            rows.append(Row(UNKNOWN, "file could not be read (%s)" % type(error).__name__, path, path, 0, base_side=base_side))
    return snap


def signature(fn):
    return (fn.name, tuple((k, l, t) for k, l, t, _ in fn.clauses), tuple(sorted(fn.marks)))


def moved_signature(fn):
    """What a function keeps when it moves or is renamed: its clauses and marks."""
    if fn.clauses:
        return (tuple((k, l, t) for k, l, t, _ in fn.clauses), tuple(sorted(fn.marks)))
    return signature(fn)


def diff_snapshots(old, new, rows):
    """Append the rows for everything that differs. Returns the changed spec definitions [(crate, name, path)]."""
    # functions; the marks a file or a module gives itself (`#![..]`) are one item, which is there on both sides or compared with an empty one
    for here, there in ((old, new), (new, old)):
        for path, key in list(here.fns):
            if key.startswith("scope ") and key.endswith("the whole file") and (path, key) not in there.fns and path in there.paths:
                there.fns[(path, key)] = (Fn(key, key, 0), path)
    gone = {k: v for k, v in old.fns.items() if k not in new.fns}
    fresh = {k: v for k, v in new.fns.items() if k not in old.fns}
    moved_sigs = Counter(moved_signature(v[0]) for v in fresh.values())
    for key in sorted(set(old.fns) & set(new.fns)):
        (o, po), (n, pn) = old.fns[key], new.fns[key]
        if signature(o) != signature(n):
            diff_fns(o, n, po, pn, rows)
    removed_by_path = defaultdict(list)
    lost_tests = defaultdict(list)
    for key, (fn, path) in gone.items():
        sig = moved_signature(fn)
        if moved_sigs[sig] > 0:
            moved_sigs[sig] -= 1  # the same function turned up elsewhere
            continue
        if "test" in fn.marks:
            lost_tests[path].append(fn)
        elif key[1].startswith("scope ") and set(fn.marks) & STRONG_MARKS:  # `#![total]` of a file or module that is gone
            rows.append(Row(UNKNOWN, "marks of a file or module are gone", path, fn.name, fn.line,
                            before=" ".join("#![%s]" % m for m in sorted(fn.marks)), base_side=True))
        elif fn.clauses:
            removed_by_path[path].append(fn)
    new_tests = Counter(path for _, (fn, path) in fresh.items() if "test" in fn.marks)
    for path, fns in sorted(lost_tests.items()):
        for fn in fns[: max(0, len(fns) - new_tests[path])]:  # a test that was only renamed is not lost
            rows.append(Row(UNKNOWN, "test removed", path, fn.name, fn.line, before="#[test] fn " + fn.name, base_side=True))
    for path, fns in sorted(removed_by_path.items()):
        if len(fns) > 3:
            rows.append(Row(UNKNOWN, "%d functions with %d clauses removed" % (len(fns), sum(len(f.clauses) for f in fns)),
                            path, path, 0, before=", ".join(f.name for f in fns[:6]), base_side=True))
        else:
            for fn in fns:
                rows.append(Row(UNKNOWN, "function removed (%d clauses)" % len(fn.clauses), path, fn.name, fn.line,
                                before=" ".join(fn.clauses[0][2]), base_side=True))
    added_by_path = defaultdict(list)
    sigs_old = Counter(moved_signature(v[0]) for v in old.fns.values())
    for key, (fn, path) in fresh.items():
        if sigs_old[moved_signature(fn)] > 0:
            continue
        for mark in sorted(set(fn.marks) & WEAK_MARKS):
            rows.append(Row(NOTE, "function added with #[%s]" % mark, path, fn.name, fn.marks[mark], after="#[%s]" % mark))
        if fn.clauses:
            added_by_path[path].append(fn)
    for path, fns in sorted(added_by_path.items()):
        rows.append(Row(ADDED, "%d function%s with %d clauses added" % (len(fns), "" if len(fns) == 1 else "s", sum(len(f.clauses) for f in fns)),
                        path, fns[0].name if len(fns) == 1 else path, fns[0].line))
    # names: modules a crate holds, and what `use` and `mod` make a name mean
    held = {(rt_crate(p), m) for p, mods in new.modules.items() for m in mods}
    for path in sorted(set(old.binds) | set(new.binds)):
        ob, nb = old.binds.get(path, {}), new.binds.get(path, {})
        om, nm = old.modules.get(path, {}), new.modules.get(path, {})
        for m in sorted(set(om) - set(nm)):
            if (rt_crate(path), m) not in held:
                rows.append(Row(UNKNOWN, "module taken out of the crate", path, m, 0, before="mod %s;" % m, base_side=True))
        for m in sorted(set(om) & set(nm)):
            if om[m] != nm[m]:
                rows.append(Row(UNKNOWN, "condition on a module changed", path, m, 0, before=" ".join(om[m]), after=" ".join(nm[m])))
        if path not in old.binds:
            continue  # a new file binds what it likes
        was = old.clause_words.get(path, set())  # what the contracts of the base already said
        used = was | new.clause_words.get(path, set())
        found = []
        for name in sorted(set(ob) | set(nb)):
            o, n_ = ob.get(name), nb.get(name)
            if o == n_:
                continue
            if not used and not (o and n_ or name.startswith("*")) or not used and not "pub " in (o or "") + (n_ or ""):
                continue  # a file with no contract: only a re-export that points elsewhere matters
            if name.startswith("*"):
                found.append(Row(UNKNOWN, "glob import changed", path, name[1:], 0, before=o or "", after=n_ or ""))
            elif not used or (name in used if o and n_ else name in was):
                what = "bound to something else" if o and n_ else "bound anew" if n_ else "no longer bound here"
                found.append(Row(UNKNOWN, "a name that a contract uses is %s" % what, path, name, 0, before=o or "", after=n_ or ""))
        rows.extend(found if len(found) <= 5 else [Row(UNKNOWN, "%d names or globs that contracts use are bound differently" % len(found), path, path, 0,
                                                       before=", ".join(r.subject for r in found[:6]))])
    for path in sorted(set(old.imports) | set(new.imports)):
        oi, ni = old.imports.get(path, {}), new.imports.get(path, {})
        local = {k[1].split("#")[0].split("::")[-1] for k in new.defs if k[0] == path}
        for name in sorted(oi):
            if name in ni and oi[name] != ni[name]:
                rows.append(Row(UNKNOWN, "a spec's import now comes from elsewhere", path, name, 0, before=oi[name], after=ni[name]))
            elif name not in ni and name in local:
                rows.append(Row(UNKNOWN, "a spec definition now shadows an import", path, name, 0, before=oi[name]))
    # macros: what they promise is what their clauses say
    mac_new = Counter(v[0] for v in new.macros.values())
    for key in sorted(set(old.macros) | set(new.macros)):
        o, n = old.macros.get(key), new.macros.get(key)
        name = key[1].split(" ", 1)[1]
        if o and n and o[0] != n[0]:
            if o[2] - n[2]:
                before, after = first_difference(list(o[0]), list(n[0]))
                rows.append(Row(UNKNOWN, "macro lost or changed a clause", n[3], name, n[1], before=before, after=after))
            elif n[2] != o[2]:
                rows.append(Row(ADDED, "macro gained clauses", n[3], name, n[1]))
        elif o and not n and o[2] and mac_new[o[0]] == 0:
            rows.append(Row(UNKNOWN, "macro with clauses removed", o[3], name, o[1], before=" ".join(o[0][:30]), base_side=True))
    # ghosts: the invariant of a type, a law of a trait, or what an impl says of its type
    moved_ghosts = Counter((k[1], g[0]) for k, g in new.ghosts.items())  # the same ghost under another path
    for key in sorted(set(old.ghosts) | set(new.ghosts)):
        o, n = old.ghosts.get(key), new.ghosts.get(key)
        path, name = key[0], key[1].split("#")[0].split("::")[-1].split(" ")[-1]
        if o and n and o[0] != n[0]:
            before, after = first_difference(list(o[0]), list(n[0]))
            rows.append(Row(UNKNOWN if o[2] else NOTE, "ghost changed", path, name, n[1], before=before, after=after))
        elif o and not n and (key[1], o[0]) not in moved_ghosts:  # also when its file is gone or was renamed
            rows.append(Row(UNKNOWN if o[2] else NOTE, "ghost removed", path, name, o[1], before=" ".join(o[0][:40]), base_side=True))
    # axioms: BUILD.bazel allows one by its name, so what it states is compared and not only its name.
    # Each old axiom accounts for one new one with the same statement, in its own crate first, else as a move.
    new_names = {name for (_, name) in new.axioms}
    left = Counter((key, toks) for key, where in old.axioms.items() for _, _, toks in where)
    unmatched = []
    for key, where in sorted(new.axioms.items()):
        for path, line, toks in where:
            if left[(key, toks)] > 0:
                left[(key, toks)] -= 1
            else:
                unmatched.append((key, path, line, toks))
    movable = Counter()
    for ((_, name), toks), count in left.items():
        movable[(name, toks)] += count
    for (crate, name), path, line, toks in unmatched:
        if movable[(name, toks)] > 0:
            movable[(name, toks)] -= 1
            continue
        outside = any(part in ("tests", "test", "fixtures", "examples") for part in path.split("/"))
        before = [it for it in old.axioms.get((crate, name), []) if left[((crate, name), it[2])] > 0]
        kind = "axiom changed" if before else "axiom added"
        rows.append(Row(NOTE if outside else WEAKER, kind + (" (in tests)" if outside else ""), path, name, line,
                        before=" ".join(before[0][2][:40]) if before else "", after=" ".join(toks[:40]) if before else "axiom " + name))
    for (crate, name), where in sorted(old.axioms.items()):
        if name not in new_names:
            rows.append(Row(NOTE, "axiom removed", where[0][0], name, where[0][1], before="axiom " + name, base_side=True))
    # specs
    changed = []
    moved_defs = Counter((k[1].split("#")[0], v[1]) for k, v in new.defs.items() if k not in old.defs)
    for key in sorted(set(old.defs) | set(new.defs)):
        o, n = old.defs.get(key), new.defs.get(key)
        name = key[1].split("#")[0].split("::")[-1]
        if o and n:
            if o[1] != n[1]:
                before, after = first_difference(list(o[1]), list(n[1]))
                rows.append(Row(NOTE, "spec definition changed", n[3], name, n[2], before=before, after=after))
                changed.append((antt_crate(n[3]), name, n[3]))
        elif o and not n and not set(o[0]) & AXIOM_WORDS:
            if moved_defs[(name, o[1])] > 0:
                continue
            rows.append(Row(NOTE, "spec definition removed", o[3], name, o[2], before=" ".join(o[1][:40]), base_side=True))
            changed.append((antt_crate(o[3]), name, o[3]))
    # proof switches
    for path in sorted(set(old.bazel) | set(new.bazel)):
        rule_rows(path, old.bazel.get(path, ({}, {})), new.bazel.get(path, ({}, {})), rows)
    return changed


# ---------------------------------------------------------------- who cites a changed definition

def words_of(text):
    word = []
    out = set()
    for c in text:
        if is_word(c) or c == "'":
            word.append(c)
        elif word:
            out.add("".join(word))
            word = []
    if word:
        out.add("".join(word))
    return out


def citations(source, rev, changed):
    """{(crate, name): [text]} the contracts and spec definitions of rev that use each changed definition."""
    cited = defaultdict(list)
    affected = {}  # name -> crates that define it (changed, or reached through another definition)
    origin = {}  # (crate, name) -> the changed definition it goes back to
    for crate, name, _ in changed[:MAX_NAMES]:
        if len(name) >= 2:
            affected.setdefault(name, set()).add(crate)
            origin[(crate, name)] = (crate, name)
    names = list(affected)
    # through other spec definitions, three steps at most
    for _ in range(3):
        if not names:
            break
        files = source.grep(rev, names, ":(glob)**/specs/**/*.antt") + source.grep(rev, names, ":(glob)rattle/logic/**/*.antt")
        texts = source.read_many(rev, list(dict.fromkeys(files))[:MAX_CITING_FILES])
        fresh = []
        for path, text in texts.items():
            if text is None:
                continue
            crate = antt_crate(path)
            tokens_here = words_of(text)
            seeing = [a for a in names if a in tokens_here and _visible(affected[a], crate, tokens_here)]
            if not seeing:
                continue
            for key, (kinds, toks, line) in parse_antt(text).items():
                name = key.split("#")[0]
                used = [a for a in seeing if a in set(toks) and a != name]
                if used and crate not in affected.get(name, set()) and len(name) >= 2 and len(affected) < 2 * MAX_NAMES:
                    affected.setdefault(name, set()).add(crate)
                    first = used[0]
                    origin[(crate, name)] = origin.get((sorted(affected[first])[0], first), (crate, first))
                    fresh.append(name)
        names = fresh
    files = source.grep(rev, list(affected), ":(glob)**/*.rt")
    texts = source.read_many(rev, files[:MAX_CITING_FILES])
    for path, text in texts.items():
        if text is None:
            continue
        crate = rt_crate(path)
        tokens_here = words_of(text)
        seeing = {a for a in affected if a in tokens_here and _visible(affected[a], crate, tokens_here)}
        if not seeing:
            continue
        for fn in parse_rt(text).fns.values():
            for kind, label, toks, line in fn.clauses:
                for name in set(toks) & seeing:
                    for c in affected[name]:
                        root = origin.get((c, name), (c, name))
                        cited[root].append("%s:%d %s" % (path, line, fn.name))
    return cited


def _visible(def_crates, crate, tokens_here):
    """Whether code in `crate` can see a definition made in one of def_crates (the same crate, or one it names)."""
    if crate in def_crates:
        return True
    return any(c.rsplit("/", 1)[-1] in tokens_here for c in def_crates if c)


# ---------------------------------------------------------------- the whole comparison

def same_name_crates(source, base, old, new, rows):
    """A library added under a name that another library already has: which one a dependent means is then unclear."""
    added = {}  # the written name -> [(path, line)]
    for path, (rules, _) in sorted(new.bazel.items()):
        before = old.bazel.get(path, ({}, {}))[0]
        for key, (kind, attrs, line) in rules.items():
            literal = attrs.get("name", [])
            if key not in before and "library" in kind and len(literal) == 1 and literal[0][:1] in "\"'":
                added.setdefault(literal[0], []).append((path, line))
    for literal, where in sorted(added.items())[:40]:
        found = [p for p in source.grep(base, ["name = " + literal], ":(glob)**/BUILD.bazel", whole_word=False)
                 if p not in [w[0] for w in where]]
        others = []
        for p, text in source.read_many(base, found[:20]).items():  # a rule of that name, and a library
            if text is not None and any("library" in k and a.get("name") == [literal] for k, a, _ in parse_bazel(text)[0].values()):
                others.append(p)
        others += [w[0] for w in where[1:]]
        if others:
            in_tests = any(part in ("tests", "test", "examples") for p in [where[0][0], others[0]] for part in p.split("/"))
            rows.append(Row(NOTE if in_tests else UNKNOWN, "a library named like an existing one (%s)" % cell(others[0], 60), where[0][0], literal.strip("\"'"),
                            where[0][1], after="name = " + literal))


def analyze(source, base, head, cite_rev=None):
    rows = []
    files = [f for f in source.changed(base, head) if relevant(f[0])]
    for path in source.links:
        if relevant(path) or "/specs" in "/" + path or "/src" in "/" + path:
            rows.append(Row(UNKNOWN, "a link was added, changed or removed", path, path))
    if len(files) > MAX_FILES:
        rows.append(Row(UNKNOWN, "%d relevant files changed; only %d were read" % (len(files), MAX_FILES), "", "files"))
        files = files[:MAX_FILES]
    old_text = source.blobs([f[1] for f in files])
    new_text = source.blobs([f[2] for f in files])
    old = snapshot([(p, old_text.get(s)) for p, s, _ in files if s], rows, True)
    new = snapshot([(p, new_text.get(s)) for p, _, s in files if s], rows, False)
    changed = diff_snapshots(old, new, rows)
    same_name_crates(source, base, old, new, rows)
    if changed:
        found = citations(source, cite_rev or head, changed)
        for row in rows:
            if row.kind.startswith("spec definition"):
                crate = antt_crate(row.path)
                hits = list(dict.fromkeys(found.get((crate, row.subject), [])))
                row.cited = hits
                if hits or row.path.endswith(READ_SPECS):
                    row.tier = UNKNOWN
    rows.sort(key=Row.sort_key)
    return rows


# ---------------------------------------------------------------- the pull request's text

def strip_comments(text):
    out = []
    i = 0
    while True:
        j = text.find("<!--", i)
        if j < 0:
            out.append(text[i:])
            break
        out.append(text[i:j])
        k = text.find("-->", j + 4)
        if k < 0:
            break
        i = k + 3
    return "".join(out)


def contracts_section(body):
    """The text under a `## Contracts` heading, up to the next heading of that level or higher."""
    lines = strip_comments(body or "").splitlines()
    out = []
    inside = False
    for line in lines:
        s = line.strip()
        if s.startswith("#"):
            level = len(s) - len(s.lstrip("#"))
            title = s.lstrip("#").strip().lower()
            if inside and level <= 2:
                break
            if level == 2 and title == "contracts":
                inside = True
                continue
        elif inside:
            out.append(line)
    return "\n".join(out) if inside else None


def names_in(section, name):
    start = 0
    while True:
        k = section.find(name, start)
        if k < 0:
            return False
        before = section[k - 1] if k else " "
        after = section[k + len(name)] if k + len(name) < len(section) else " "
        if not is_word(before) and not is_word(after):
            return True
        start = k + 1


def unnamed(rows, body):
    risky = [r for r in rows if r.risky]
    section = contracts_section(body)
    if section is None or not section.strip():
        return risky
    return [r for r in risky if not any(names_in(section, n) for n in r.names())]


# ---------------------------------------------------------------- output

def render(rows, missing=None, limit=MAX_ROWS):
    if not rows:
        return ""
    count = Counter(r.tier for r in rows)
    out = ["### Contracts compared with the base", ""]
    out.append("%s. %s" % (", ".join("%d %s" % (count[t], TIER_NAME[t]) for t in sorted(count)),
               "Weaker and unknown rows need a `## Contracts` section in the pull request text that names them."
               if any(r.risky for r in rows) else "Nothing here needs a name."))
    out.append("")
    out.append("| Risk | What | Where | Before | After | Cited by |")
    out.append("|---|---|---|---|---|---|")
    for r in rows[:limit]:
        where = "%s:%d%s" % (r.path, r.line, " (base)" if r.base_side else "") if r.line else r.path
        label = (" " + r.label) if r.label else ""
        what = r.subject + label
        cited = "; ".join(r.cited[:MAX_CITED]) + (" (+%d more)" % (len(r.cited) - MAX_CITED) if len(r.cited) > MAX_CITED else "")
        out.append("| %s | %s `%s` | `%s` | `%s` | `%s` | `%s` |" % (
            TIER_NAME[r.tier], cell(r.kind, 70), cell(what, 80),
            cell(where, 120), cell(r.before), cell(r.after), cell(cited, 160)))
    if len(rows) > limit:
        out.append("")
        out.append("%d more rows are not shown." % (len(rows) - limit))
    if missing:
        out.append("")
        out.append("**Not named in a `## Contracts` section: %d risky row%s.**" % (len(missing), "" if len(missing) == 1 else "s"))
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--merge-base", action="store_true", help="compare from the merge base of BASE and HEAD")
    ap.add_argument("--cite-rev", help="the revision whose contracts are searched for citations (default: HEAD)")
    ap.add_argument("--body-file", help="the pull request's text, as a file")
    ap.add_argument("--body-env", help="the name of an environment variable that holds the pull request's text")
    ap.add_argument("--summary", help="append the table to this file (GITHUB_STEP_SUMMARY)")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    body = ""
    if args.body_file:
        with open(args.body_file, encoding="utf-8", errors="replace") as f:
            body = f.read(1_000_000)
    elif args.body_env:
        body = os.environ.get(args.body_env, "")[:1_000_000]
    try:
        source = Source(args.repo)
        base = source.merge_base(args.base, args.head) if args.merge_base else args.base
        rows = analyze(source, base, args.head, args.cite_rev)
    except Exception as error:
        print("contracts: could not compare %s" % printable(str(error))[:300], file=sys.stderr)
        return 2
    missing = unnamed(rows, body)
    text = render(rows, missing)
    if text:
        sys.stdout.write(text)
        if args.summary:
            with open(args.summary, "a", encoding="utf-8") as f:
                f.write(text)
    if missing:
        print("::error::A contract, spec, axiom or proof switch changed and the pull request text has no `## Contracts` section that names it.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

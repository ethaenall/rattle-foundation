#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Files of rattle/ that no Bazel target reads, though the nearest BUILD file above them is the root one.

A file in a folder that has no BUILD file belongs to no package. The root package of `rattle/` (`rattle/BUILD.bazel`)
can still read it, through a glob or by naming it; if it does neither, no target can see the file, and a change to it
reaches no proof and no test. Until now the plan took such a file for a file of the root package, and the root package
holds `//:bootstrapped`, which every test depends on: a new folder with no BUILD file (a benchmark, say) selected all
4,380 tests and 369 proofs of Rattle, about 28 shards and 1,270 minutes of work.

`reason(path, build_text)` says why a file is read by nothing, or None when it may be read. It never says so when it is
in doubt: a BUILD file that loads a macro, a glob whose pattern is not a literal list, or one that cannot be read.
A file that another BUILD or .bzl file names as a label of the root package (`//:benchmarks/x`, `@rattle//:benchmarks/x`)
is read too: Labels asks git grep once.

A README of the bootstrap folder (`rattle/bootstrap/release/README-linux.md`) is the one global path that is also named
here: `bootstrap/` as a whole is read by every rule, but its prose is read by none.

Standard library only: the plan runs from a sparse checkout of tools/ci.
"""
import posixpath
import re
import subprocess

# What every rule of rattle/ reads (the same text as plan.BAZEL_BUILD; test_unread.py keeps the two equal).
GLOBAL = re.compile(r"^rattle/(MODULE\.bazel(\.lock)?|\.bazelrc|\.bazelversion|REPO\.bazel|BUILD\.bazel|bazel/|third_party/|bootstrap(\.sh|/)|antt/)|\.bzl$")
# A file that Bazel itself loads is never unread, wherever it lies and whether it exists or not (a deleted BUILD file takes its package away).
BAZEL_FILE = re.compile(r"(?:^|/)(?:BUILD|BUILD\.bazel|MODULE\.bazel|MODULE\.bazel\.lock|REPO\.bazel|WORKSPACE|WORKSPACE\.bazel|\.bazelignore|\.bazelversion|[^/]*\.bazelrc|[^/]*\.bzl)$")
README = re.compile(r"^rattle/bootstrap/(?:.*/)?README[^/]*\.md$")
STRING = re.compile(r"\"([^\"\n]*)\"|'([^'\n]*)'")
# What, outside a string, makes a BUILD file compute a name instead of writing it: a loaded or defined macro, string
# arithmetic, a comprehension, a select, a call that lists packages, a triple-quoted string. Any of them leaves the file in doubt.
DOUBT = re.compile(r"[+%]|\b(?:load|def|lambda|for|select|subpackages|native|exec|eval|struct)\b|\.\s*(?:format|join)\b|\*\*")
# The only words that may stand in a glob's argument besides strings: these parameters and booleans. No `exclude_directories`, and no
# number, which is how it is given by its place: with 0 a glob also returns folders, and Bazel reads all that is in them.
GLOB_ARGUMENT = re.compile(r"(?:\s|,|\[|\]|=|S|True|False|include|exclude|allow_empty)*")


# What a string of a BUILD or .bzl file may be and still be judged by its own letters: a complete literal that is only given, as an
# argument of a call, or of an attribute, that takes labels. A literal that is followed by `+`, `%`, `.` or `[` (also behind closing
# brackets), is assigned to a name, is returned, or is handed to a call that is not listed, may be put together
# with other text on its way to a label: then no file of the root package can be called unread. (A literal behind a `+` ends the label,
# so what it names is what it says.) The same holds for one that reaches the other text by a detour: it is put into a format
# (`"%s.py" % "//:bench/x"`), it holds a `%` or a `{` and may be one, it stands behind the `for` of a comprehension
# (`[r + ":x" for r in ["//"]]`), or in a list, dict or tuple that is indexed (`["//:ben"][0] + n`).
LABEL_CALLS = {"Label", "label", "label_list", "select", "glob", "exports_files", "filegroup", "alias"}
LABEL_ATTRS = {"srcs", "data", "deps", "tools", "default", "build_setting_default", "actual", "visibility", "compile_data", "resources",
               "outs", "src", "exports", "extra_srcs", "runtime_deps", "hdrs", "textual_hdrs", "proc_macro_deps", "env", "args"}
# A label of the root package: `//:x`, `@rattle//:x`, `@@//:x`, and the pieces that may be completed to one: `//`, `@rattle`, `@ra`.
# `//lib/` is a piece of a label of another package, and a lone `/` joins paths everywhere.
LABEL_PIECE = re.compile(r"(?:@@?(?P<repo>[\w.~+-]*))?(?://:.*|//?|)")


def _next(text, k, skip="", end=""):
    """The next character from `k` on that is not blank, in a comment or one of `skip`; "" at one of `end` and at the end of the text."""
    while k < len(text) and text[k] not in end and (text[k].isspace() or text[k] == "#" or text[k] in skip):
        if text[k] == "#":
            k = text.find("\n", k)
            if k < 0:
                return ""
        else:
            k += 1
    return text[k] if k < len(text) and text[k] not in end else ""


def strings(text):
    """Every string of a BUILD or .bzl file as (value, joined, known, line), or None when the text cannot be read. `joined`: the string
    is put together with other text, or formatted, or may be by a detour. `known`: it stands as an argument of a call or attribute that
    takes labels. `line`: the line it is on, without its blanks."""
    out, i, n = [], 0, len(text)
    frames = []                    # [bracket, callee, keyword, strings before it, strings before its `for`] of every bracket that is open
    detours = []                   # (from, to): the strings behind a `for`, or in a bracket that is indexed
    word, last = "", ""            # the last name; the last character that is not blank or comment ("a" for a name)
    while i < n:
        c = text[i]
        if c == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif c.isspace():
            i += 1
        elif c in "\"'":
            q = c * 3 if text.startswith(c * 3, i) else c
            j = i + len(q)
            while j < n and not text.startswith(q, j):
                if text[j] == "\n" and len(q) == 1:
                    return None
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                return None
            value, begin, i = text[i + len(q):j], i, j + len(q)
            after = _next(text, i, ")")
            call = next((f for f in reversed(frames) if f[0] == "("), None)
            known = call is not None and (call[1] in LABEL_CALLS or call[2] in LABEL_ATTRS)
            joined = after in ("+", "%", ".", "[", "*") or last == "%" or "%" in value or "{" in value
            line = text[text.rfind("\n", 0, begin) + 1:(text.find("\n", i) if text.find("\n", i) >= 0 else n)].strip()
            out.append((value, joined, known, line))
            last, word = '"', ""
        elif c.isalnum() or c == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            word, last, i = text[i:j], "a", j
            if word == "for" and frames and frames[-1][4] is None:
                frames[-1][4] = len(out)
        else:
            if c in "([{":
                frames.append([c, word if c == "(" and last == "a" else None, None, len(out), None])
            elif c in ")]}":
                if frames:
                    bracket, callee, _, first, behind_for = frames.pop()
                    if behind_for is not None:
                        detours.append((behind_for, len(out)))
                    # What is done to the whole: `[...][0]`, `{...}.get(k)`, `(a if b else c) + n`. Behind a list, a `+` adds a list.
                    # Outside every bracket the statement ends with its line, and a `[` on the next one begins another.
                    after = _next(text, i + 1, end="" if frames else "\n")
                    if after in (("[", ".", "*", "+", "%") if bracket == "(" and callee is None else ("[", ".")):
                        detours.append((first, len(out)))
            elif c == "," and frames:
                frames[-1][2] = None
            elif c == "=" and last == "a" and frames and text[i + 1:i + 2] != "=":
                frames[-1][2] = word
            last, word = c, ""
            i += 1
    for first, end in detours:
        out[first:end] = [(value, True, known, line) for value, _, known, line in out[first:end]]
    return out


# The places in the tree that put a string together or give one to a call that is not listed, and that were read: each of them
# builds the label of another package (`//` and the name of a crate or folder, which is a package) or names the one file that its tag
# reads. A new one is in doubt. Changing the file is itself a change of a file that Bazel loads, which reads everything.
EXEMPT = {
    "rattle/bazel/crates.bzl": {'return "//" + name'},
    "rattle/compiler/backend/refinement/model/source/x86_model.bzl": {'deps = ["//" + it for it in _FOLDERS[:index]],'},
    "rattle/logic/linux/table/model.bzl": {'workspace = rctx.path(Label("//:MODULE.bazel")).realpath.dirname'},
    "rattle/tests/packages/MODULE.bazel": {'crates.from_file(file = "//:Rattle.json")'},
}


def _checked(text, path):
    """The strings of the text that are not exempt, as `strings` gives them; an exempt string that only names a file is
    given as plain, so that it is read as such. None when the text cannot be read."""
    found = strings(text)
    if found is None:
        return None
    out = []
    for value, joined, known, line in found:
        if line in EXEMPT.get(path, ()):
            if "//:" in value:
                out.append((value, False, True, line))
            continue
        out.append((value, joined, known, line))
    return out


def piece(value):
    """True when the string is, or may be completed to, a label of the root package: `//:x`, `@rattle//:x`, `//`, `@rattle`, `@ra`."""
    m = LABEL_PIECE.fullmatch(value)
    return bool(m) and value not in ("", "/") and "rattle".startswith(m.group("repo") or "")


def in_doubt(text, path=""):
    """True when a string of this BUILD or .bzl file may be put together into a label of the root package: a string that is
    put together or formatted and looks like a piece of a label, or a literal label of the root package that is not
    plainly given (assigned to a name, returned, or handed to a call that is not listed)."""
    found = _checked(text, path)
    if found is None:
        return True
    for value, joined, known, _ in found:
        if (joined or not known) and piece(value):
            return True
    return False


def plain_labels(text, path=""):
    """The names that the plain labels of the root package in this text read: `//:x` and `@rattle//:x` stand for `x`."""
    return [v.partition("//:")[2] for v, joined, known, _ in _checked(text, path) or () if not joined and known and "//:" in v]


def _pattern(text):
    """A Bazel glob pattern as a regular expression: `*` stays inside a folder, `**` is whole folders."""
    out, i = "", 0
    while i < len(text):
        if text.startswith("**/", i):
            out += "(?:[^/]+/)*"
            i += 3
        elif text.startswith("**", i):
            out += ".*"
            i += 2
        elif text[i] == "*":
            out += "[^/]*"
            i += 1
        elif text[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(text[i])
            i += 1
    return re.compile(out + r"\Z")


def _code(text):
    """The text with every comment cut and every string replaced by `S`; None if a string or a bracket is left open."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            j = i + 1
            while j < n and text[j] not in (c, "\n"):
                j += 2 if text[j] == "\\" else 1
            if j >= n or text[j] != c:
                return None
            out.append("S")
            i = j + 1
        elif c == "#":
            while i < n and text[i] != "\n":
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _glob_arguments(code):
    """The text between the brackets of every `glob(` call of `code`, or None when one is not closed."""
    found = []
    for m in re.finditer(r"\bglob\s*\(", code):
        depth, j = 1, m.end()
        while j < len(code) and depth:
            depth += {"(": 1, ")": -1}.get(code[j], 0)
            j += 1
        if depth:
            return None
        found.append(code[m.end():j - 1])
    return found


def known(build_text):
    """True when the text of the root BUILD file only writes the names it reads, as plain strings: no macro, no arithmetic on
    strings, no glob whose argument is anything but a list of strings (and `exclude=`, `allow_empty=`), none that may return folders."""
    if build_text is None:
        return False
    code = _code(build_text)
    if code is None or DOUBT.search(code) or '"""' in build_text or "'''" in build_text:
        return False
    args = _glob_arguments(code)
    return args is not None and all(GLOB_ARGUMENT.fullmatch(a) for a in args)


def _names(literal):
    """The path that a string of a BUILD file names, lower case: labels of the root package lose their `//:` or `:`."""
    s = re.sub(r"^(?:@[\w.~+-]*)?(?://)?:?", "", literal).lstrip("/")
    s = s[2:] if s.startswith("./") else s
    return s.rstrip("/").lower()


def _matches(literal, name):
    """A string of a BUILD file reads `name` (a path from the folder of that file): it is the name, a glob that matches it, or
    a folder above it (Bazel accepts a folder as a source). Case is ignored: in doubt, a name that differs in case is read."""
    s, low = _names(literal), name.lower()
    return bool(s) and (s == low or low.startswith(s + "/") or bool(_pattern(s).match(low)))


def root_reads(build_text, name):
    """True unless the root BUILD file (its text) provably does not read `name`, a path relative to its folder."""
    if not known(build_text):
        return True
    return any(_matches(a or b, name) for a, b in STRING.findall(build_text))


class Labels:
    """What the files around the root BUILD file can read, besides it, found once with git grep, on the first question:
    the files that BUILD and .bzl files name as `//:file` (also behind `@rattle`), the strings of every .bzl, MODULE.bazel
    and REPO.bazel file (and the paths they point to, such as `path = "../.."` of a local override) and the words of
    .bazelrc. Called with a name, it says whether one of them reads it, as a file or as a folder above it. When the folder
    cannot be searched, or a file builds a label out of `//:` and a variable, every name counts as read."""

    def __init__(self, folder):
        self.folder, self.names = folder, None

    def _grep(self, pattern, *globs, flags=("-o",)):
        done = subprocess.run(["git", "grep", "--no-index", *flags, "-E", pattern, "--", *globs], cwd=self.folder, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=120)
        if done.returncode > 1:
            raise OSError("git grep failed")
        return done.stdout.splitlines()

    def _load(self):
        names = set()
        files = {}
        for line in self._grep("^", "*.bazel", "*.bzl", "BUILD", "*/BUILD", flags=("-n",)):
            path, _, rest = line.partition(":")
            files.setdefault(path, []).append(rest.partition(":")[2])
        for path, lines in files.items():
            text = "\n".join(lines) + "\n"
            if in_doubt(text, path):
                return False                       # `"//:" + name`, `"//:%s" % name`, `x = "//:ben"`: any file may be meant
            for label in plain_labels(text, path):
                if not label.strip():
                    return False
                names.add(label.strip().rstrip("/").lower())
        # A repository rule or module extension reads files with a path that is not a label, and nothing says which: when one
        # writes a path that goes up (`../x`), any file may be meant.
        rules = {line.partition(":")[0] for line in self._grep("repository_rule\\(|module_extension\\(", "*.bzl")}
        for line in self._grep("\"[^\"]*\"|'[^']*'", "*.bzl", "MODULE.bazel", "*/MODULE.bazel", "REPO.bazel", "*/REPO.bazel"):
            path, _, literal = line.partition(":")
            literal = literal[1:-1]
            if path in rules and literal.startswith("../"):
                return False
            names.add(_names(literal))
            if path.endswith(".bazel"):               # a path of a module file is read from that file's folder
                where = posixpath.normpath(posixpath.join(posixpath.dirname(path), literal))
                if where.startswith("rattle/"):
                    names.add(where[len("rattle/"):].lower())
        try:
            with open(f"{self.folder}/rattle/.bazelrc", encoding="utf-8", errors="replace") as fh:
                for word in re.split(r"[\s=,]+", fh.read()):
                    names.add(_names(word.replace("%workspace%", "")))
        except FileNotFoundError:
            pass
        names.discard("")
        return names

    def __call__(self, name):
        if self.names is None:
            try:
                self.names = self._load()
            except (OSError, subprocess.SubprocessError, UnicodeError):
                self.names = False
        if self.names is False:
            return True
        low = name.lower()
        return any(low == n or low.startswith(n + "/") for n in self.names)


def _git(root, *args, check=True):
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=300)
    if check and done.returncode:
        raise OSError(f"git {' '.join(args)} failed")
    return done.stdout


def _under(path, names):
    """True when `path` or a folder above it is in `names`."""
    while path:
        if path in names:
            return True
        path = path.rpartition("/")[0]
    return False


class Tree:
    """What git says about the change that decides whether a file is read by nothing.

    Links: a symbolic link of the tree (rattle/library/alloc/src/vec/buffer.rt points to rattle/library/third_party/...) makes
    Bazel read the file it points to, while git reports only that file as changed. `linked(path)` is true for a file that
    any link resolves to, also when the link points to a folder above it, also through a chain of links, whether the link
    is in the tree now or was at the base (a link that the change removes or moves is read from the base).

    Packages at the base: `root_at_base(path)` is true when the nearest BUILD file above `path` in the base was the root
    one, so that a file whose package the change deletes is not taken for a file of no package.

    Whenever git cannot answer (no repository, no base), both answer the careful way: linked, and not root at the base."""

    def __init__(self, root, base):
        self.root, self.base = root, base
        self.targets = self.builds = None
        self.ok = self.wild = False
        self.config_changed = False    # set by the caller when the change itself edits a file that Bazel loads

    def _load(self):
        if self.targets is not None:
            return
        self.targets, self.builds = set(), set()
        try:
            links = {}
            for line in _git(self.root, "ls-files", "-s", "-z").decode("utf-8", "replace").split("\0"):
                if line.startswith("120000 "):
                    meta, _, path = line.partition("\t")
                    links[path] = meta.split()[1]
            if self.base:
                raw = _git(self.root, "diff", "--raw", "--no-renames", "-z", self.base, "HEAD").decode("utf-8", "replace").split("\0")
                for meta, path in zip(raw[0::2], raw[1::2]):
                    fields = meta.lstrip(":").split()
                    if fields and fields[0] == "120000":
                        links.setdefault("\0old/" + path, fields[2])
                tree = _git(self.root, "ls-tree", "-r", "--name-only", "-z", self.base).decode("utf-8", "replace").split("\0")
                self.builds = {p.rpartition("/")[0] for p in tree if p.rpartition("/")[2] in ("BUILD", "BUILD.bazel")}
            target, texts = {}, []
            for path, sha in links.items():
                text = _git(self.root, "cat-file", "blob", sha).decode("utf-8", "replace")
                texts.append(text)
                real = path[5:] if path.startswith("\0old/") else path
                target[path] = posixpath.normpath(posixpath.join(posixpath.dirname(real), text))
            current = {p: t for p, t in target.items() if not p.startswith("\0old/")}
            both = {**{p[5:]: t for p, t in target.items() if p.startswith("\0old/")}, **current}
            for text, t in zip(texts, target.values()):
                if re.search(r"[^/.]/+\.\.(?:/|$)", text):   # `a/../b` goes through what `a` is, not through the folder above it
                    self.wild = True
                self.targets.add(t)
                for walk in (current, both):
                    self._resolve(t, walk, steps=self.targets)
            self.ok = bool(self.base)
        except (OSError, subprocess.SubprocessError, ValueError):
            self.targets = None

    @staticmethod
    def _resolve(path, links, rounds=60, steps=None):
        """The path with every link in it (itself, or a folder above it) replaced by what it points to. Every link that is
        walked through, and every path on the way, is put into `steps` (a set), since retargeting any of them changes what
        the first link reads."""
        for _ in range(rounds):
            parts = path.split("/")
            for i in range(len(parts), 0, -1):
                head = "/".join(parts[:i])
                if head in links:
                    if steps is not None:
                        steps.add(head)
                    path = posixpath.normpath(posixpath.join(links[head], *parts[i:])) if parts[i:] else links[head]
                    if steps is not None:
                        steps.add(path)
                    break
            else:
                return path
        if steps is not None:
            steps.add(path)
            steps.add("\0loop")           # a cycle that never ends: nothing is known
        return path

    def linked(self, path):
        self._load()
        return self.targets is None or self.wild or "\0loop" in self.targets or _under(path, self.targets)

    def root_at_base(self, path, workspace):
        """True when, in the base, no BUILD file lay between `path` and the workspace's own."""
        self._load()
        if not self.ok:
            return False
        d = path.rpartition("/")[0]
        while d and d != workspace:
            if d in self.builds:
                return False
            d = d.rpartition("/")[0]
        return True


def reason(path, build_text, package, labelled=None, tree=None):
    """Why no target reads `path` (a path from the root of the repository), or None.

    `package` is the folder of the nearest BUILD file above it, relative to the repository ("rattle" for the root
    package of the workspace). Only a file of a folder below the root package is judged here. `labelled(name)`, when
    given, says whether another BUILD or .bzl file names the file as `//:name`: such a file is not judged unread.
    `tree` (a Tree) is asked about links and about the base; without one nothing is judged unread, since nothing is known."""
    parts = path.split("/")
    if BAZEL_FILE.search(path):
        return None
    if parts[0] != "rattle" or len(parts) < 3 or package != "rattle":
        return None
    if tree is None or tree.config_changed or tree.linked(path) or not tree.root_at_base(path, "rattle"):
        return None
    if GLOBAL.search(path) and not README.match(path):
        return None
    name = "/".join(parts[1:])
    if not root_reads(build_text, name) and not (labelled is not None and labelled(name)):
        if README.match(path):
            return "a README of the bootstrap folder: no target reads it"
        return "in a folder with no BUILD file that rattle/BUILD.bazel does not name: no target reads it"
    return None

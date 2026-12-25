#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Which stack/ crates a pull request's negative controls cover, and on how many runners.

stack/controls.py holds about 2,400 controls. A pull request used to run all of
them however small the change. A control plants a bug in one crate and
needs that crate's tests to catch it, so a change can only break the controls
of the crates it changes and of the crates built on them (test.sh's CRATES
lists each crate's dependencies).

So a pull request runs the controls of the changed crates and every crate that
depends on them, on one runner for every PER_PART of them (at least one). A change to anything in stack/ that is not one crate's folder (test.sh,
controls.py, a shared file) runs everything, and so does every run on main.

A change to controls.py that only adds or alters rows of CONTROLS (the code around the list is the same, byte for byte
as a syntax tree) can break the new rows and nothing else: changed_rows() names their crates, and the plan runs those
crates' controls instead of all of them. The merge queue still runs every control.

A folder of stack/ that test.sh does not build and no control plants a bug in (cargo-rattle, a Python program with
tests of its own that the first stage runs on every pull request) can break no control: quiet() says so, and the
plan then selects no stack job for a change that only touches such files. A file that a Rust source of stack/ includes
(the lsp tests read cargo-rattle/PROVE-JSON.md) is never quiet.

tools/ci/plan.py calls plan() and prints the answer with the rest of the plan:
the crates whose controls run (empty: every crate), whether any control is in scope,
and the matrix of parts.
"""
import ast
import functools
import math
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# A part is sized by time, not by count: the controls of one part take about this long
# on a free runner. SECONDS_PER_CONTROL is the measured mean (tools/ci/timings.json says the real one).
PART_SECONDS = 420
SECONDS_PER_CONTROL = 2.2
PER_PART = int(PART_SECONDS / SECONDS_PER_CONTROL)
# Files outside stack/ that decide how the controls run: changing one runs them all.
RUNS_ALL = {".github/workflows/ci.yml", "tools/ci/stack_scope.py"}


def crates(test_sh):
    """{folder: {folders it depends on}} from test.sh's CRATES."""
    block = re.search(r"^CRATES=\(\n(.*?)^\)", test_sh, re.M | re.S)[1]
    rows = re.findall(r'^\s*"([\w-]+):(\w+):([\w,]*)"', block, re.M)
    folder_of = {name: folder for folder, name, _ in rows}
    return {folder: {folder_of[d] for d in deps.split(",") if d} for folder, _, deps in rows}


# The folders of stack/ that are quiet, each with why, and the job that tests it on every pull request. A new folder is not
# quiet by itself: it has to be named here, and test_stack_scope.py checks that a step of the first stage runs its tests.
QUIET = {
    "cargo-rattle": "a Python program that test.sh does not build and no control plants a bug in; its unit tests run in the "
                    "job `stage1-scripts` (step `tests-cargo-rattle`, stack/cargo-rattle/tests) on every pull request",
}
INCLUDE = re.compile(r'\binclude(?:_str|_bytes)?!\s*\(\s*"([^"]+)"')


def planted(controls):
    """The folders of stack/ in which a control plants its bug (the crate that runs the test is controls' first field)."""
    return {c[1].split("/")[0] for c in controls} | {c[0] for c in controls}


def included(root):
    """The files that a Rust source of stack/ includes (include_str!, include_bytes!, include!), as paths from the root."""
    root = Path(root)
    out = set()
    for source in sorted((root / "stack").rglob("*.rs")):
        try:
            text = source.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        for m in INCLUDE.finditer(text):
            there = os.path.normpath(os.path.join(os.path.dirname(source.relative_to(root).as_posix()), m[1]))
            out.add(there.replace(os.sep, "/"))
    return out


def quiet(path, graph, planted_in, test_sh, included_files):
    """True for a file of stack/ that no stack test and no control can see: it lies in a folder named in QUIET that test.sh does
    not build and does not name, no control plants a bug in that folder, and no Rust source of stack/ includes the file.
    Anything shared (a file straight in stack/, test.sh, controls.py) and anything in doubt is not quiet."""
    parts = path.split("/")
    if len(parts) < 3 or parts[0] != "stack" or parts[1] not in QUIET or parts[1] in graph or parts[1] in planted_in:
        return False
    if re.search(r"(?<![\w.-])" + re.escape(parts[1]) + r"(?![\w.-])", test_sh):
        return False
    return path not in included_files


def counts(controls):
    """{crate folder: number of controls} from controls.py's CONTROLS rows."""
    out = {}
    for control in controls:
        out[control[0]] = out.get(control[0], 0) + 1
    return out


def load_controls(path):
    """controls.py's CONTROLS list, read as data. The file is never run: this is called
    on a pull request's copy in a job whose answer decides what must pass, and a
    program that the pull request wrote must not give that answer (ast.literal_eval
    refuses anything that is not a plain literal)."""
    return controls_in(path, Path(path).read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def controls_in(path, text):
    """The list in `text`, the content of `path`. The last one is kept: the tests make a hundred plans from the same file."""
    tree = ast.parse(text)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "CONTROLS" for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(f"{path} has no CONTROLS list")


def _is_controls(node):
    return isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "CONTROLS" for t in node.targets)


def changed_rows(before, after, folders):
    """The crates of the rows that `after` (the text of controls.py) has and `before` has not, or None when anything
    else differs: code outside the CONTROLS list, a text that is not plain data, a row of a folder that test.sh does
    not build. An empty set means that no row was added or altered (rows were removed or moved): nothing to run."""
    try:
        old, new = ast.parse(before), ast.parse(after)
        parts = [([n for n in tree.body if not _is_controls(n)], [n for n in tree.body if _is_controls(n)]) for tree in (old, new)]
        (rest_old, lists_old), (rest_new, lists_new) = parts
        if len(lists_old) != 1 or len(lists_new) != 1:
            return None
        if [ast.dump(n) for n in rest_old] != [ast.dump(n) for n in rest_new]:
            return None
        rows_old, rows_new = ast.literal_eval(lists_old[0].value), ast.literal_eval(lists_new[0].value)
        seen = {repr(r) for r in rows_old}
        crates = {r[0] for r in rows_new if repr(r) not in seen}
    except (SyntaxError, ValueError, TypeError, IndexError, KeyError):
        return None
    return crates if crates <= set(folders) else None


def scope(files, graph, extra=()):
    """The folders whose controls a change can break, or None for every crate. `extra` are crates whose own controls
    changed (changed_rows): they run, and the crates built on them do not."""
    changed = set()
    for f in files:
        if f in RUNS_ALL:
            return None
        if not f.startswith("stack/"):
            continue
        parts = f.split("/")
        if len(parts) < 3 or parts[1] not in graph:
            return None  # test.sh, controls.py or another shared file
        changed.add(parts[1])
    reach = set(changed)
    grew = True
    while grew:
        grew = False
        for folder, deps in graph.items():
            if folder not in reach and deps & reach:
                reach.add(folder)
                grew = True
    return reach | set(extra)


def parts(controls, per_part=PER_PART):
    """The matrix for this many controls: one part for every PER_PART, at least one."""
    return list(range(1, max(1, math.ceil(controls / per_part)) + 1))


def plan(files, graph, per_crate, everything=False, per_part=PER_PART, extra=()):
    """(crate names for controls.py, whether controls run, the parts matrix)."""
    reach = None if everything else scope(files, graph, extra)
    if reach is None:
        return [], True, parts(sum(per_crate.values()), per_part)
    wanted = sorted(f for f in reach if per_crate.get(f))
    if not wanted:
        return [], False, [1]
    return wanted, True, parts(sum(per_crate[f] for f in wanted), per_part)

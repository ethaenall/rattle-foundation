#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Packs the proof kit of a compiler package: what `cargo rattle prove` needs to prove a crate
without this repository and without Bazel.

It reads what Bazel did, and makes no proof of its own:

  bazel build //library/std //bazel:checked_linux_logic
  bazel aquery 'mnemonic("Rattle(Logic|Contracts|Theorem|Typing|Interface|Bodies)",
      deps(//library/std:std) + deps(//bazel:checked_linux_logic))' --output=jsonproto > aquery.json
  make-prove-kit.py --execroot EXECROOT --aquery aquery.json --compiler build/rattle --commit COMMIT --out KIT

COMMIT is the full commit of the tree that Bazel built. Make the kit of a release after `bazel clean`, with no disk or remote cache:
nothing here can tell a cached result from one that was made now.
EXECROOT is Bazel's execution root (`bazel info execution_root`), which has the sources and `bazel-out`.
The kit holds the steps that Bazel ran, as a recipe that `cargo rattle prove --recheck` replays from the
texts; the sources that those steps read; and their results, which `cargo rattle prove` takes as they are.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor

BIN = "bazel-out/k8-fastbuild/bin/"
MNEMONICS = {"RattleLogic", "RattleContracts", "RattleTheorem", "RattleTyping", "RattleInterface",
             "RattleBodies"}
# What a later step reads of a library crate's results, and the checks that its own proofs of them hold.
KEPT = ("rti", "rtc", "rtb", "contracts", "contracts.below", "contracts.layouts", "contracts.records",
        "theorem", "typing")
LIBRARY = ["core", "os", "access", "global", "alloc", "heap", "std"]
FORMAT = 1


def die(text):
    print("error: " + text, file=sys.stderr)
    sys.exit(1)


class Query:
    """The actions of an aquery in jsonproto, with their files by path."""

    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        fragments = {it["id"]: it for it in data["pathFragments"]}
        self.paths = {}
        for art in data["artifacts"]:
            parts, frag = [], fragments[art["pathFragmentId"]]
            while True:
                parts.append(frag["label"])
                if "parentId" not in frag:
                    break
                frag = fragments[frag["parentId"]]
            self.paths[art["id"]] = "/".join(reversed(parts))
        self.sets = {it["id"]: it for it in data["depSetOfFiles"]}
        self.targets = {it["id"]: it["label"] for it in data["targets"]}
        self.actions = [a for a in data["actions"] if a["mnemonic"] in MNEMONICS]

    def inputs(self, action):
        seen, files, todo = set(), [], list(action.get("inputDepSetIds", []))
        while todo:
            ident = todo.pop()
            if ident in seen:
                continue
            seen.add(ident)
            node = self.sets[ident]
            files += [self.paths[i] for i in node.get("directArtifactIds", [])]
            todo += node.get("transitiveDepSetIds", [])
        return files

    def outputs(self, action):
        return [self.paths[i] for i in action["outputIds"]]


def check_library(steps):
    """Every crate of the library has its interface step in the recipe, and the recipe has no other."""
    found = sorted(s["label"].rpartition(":")[2] for s in steps
                   if s["mnemonic"] == "RattleInterface" and s["label"].startswith("//library/")
                   and not s["label"].endswith(".tests"))
    if found != sorted(LIBRARY):
        die("the steps of the aquery are for the crates %s, and the kit is for %s" % (found, sorted(LIBRARY)))


def check_proved(steps):
    """No step is one of a crate that is not proved: its results say nothing, and the kit would vouch for them."""
    for step in steps:
        for word in ("--unproved", "--lossy-casts", "--checks"):
            if word in step["args"]:
                die("the step %s of %s has %s: a kit holds only the results of proved crates"
                    % (step["mnemonic"], step["label"], word))


def check_compiler(root, compiler):
    """The compiler that goes in the kit is the one that Bazel ran, since its hash is what binds the results."""
    ran = os.path.join(root, BIN + "rattle")
    if not os.path.isfile(ran):
        die("%s is missing: Bazel has not built with a compiler in %s" % (BIN + "rattle", root))
    if sha256_of(ran) != sha256_of(compiler):
        die("%s is not the compiler that Bazel ran (%s): the kit's results were made by another one"
            % (compiler, ran))


def check_fresh(root, steps, allow_newer):
    """No result is older than a text that its step read: a source edited since Bazel built is not in them."""
    for step in steps:
        newest = max([os.path.getmtime(os.path.join(root, r)) for r in step["reads"]
                      if os.path.exists(os.path.join(root, r))] or [0])
        for out in step["writes"]:
            path = os.path.join(root, out)
            if out.endswith(".cache") or not os.path.exists(path):
                continue  # a folder that Bazel empties before a step, and a result that no later step reads
            if os.path.getmtime(path) < newest and not allow_newer:
                die("%s is older than a file that its step read: build again with Bazel (or, if you know "
                    "that no text changed, pass --allow-newer-sources)" % out)


def step_of(query, action):
    """One step as a recipe entry: the compiler's arguments, with what it reads and writes."""
    args = list(action["arguments"])
    copy_from = None
    if action["mnemonic"] == "RattleLogic":
        # bash -c 'set -e [cp -RL BASE/. OUT, chmod] exec rattle "$@"' - ARGS...
        script = args[2]
        if "cp -RL" in script:
            line = [it for it in script.splitlines() if it.startswith("cp -RL")][0]
            copy_from = line.split()[2].removesuffix("/.")
        args = args[args.index("logic"):]
    else:
        if not args[0].endswith("/rattle"):
            die("an action does not start with the compiler: %s" % args[:3])
        args = args[1:]
    reads = [p for p in query.inputs(action) if not p.endswith("/rattle") and p != "bazel-out/k8-fastbuild/bin/rattle"]
    return {
        "label": query.targets[action["targetId"]],
        "mnemonic": action["mnemonic"],
        "args": args,
        "copy_from": copy_from,
        "reads": sorted(reads),
        "writes": sorted(query.outputs(action)),
    }


def order(steps):
    """The steps, each after those that make what it reads."""
    made = {}
    for i, step in enumerate(steps):
        for out in step["writes"]:
            made[out] = i
    done, result = set(), []

    def visit(i, active):
        if i in done:
            return
        if i in active:
            die("steps need each other in a circle")
        active.add(i)
        step = steps[i]
        before = {made[p] for p in step["reads"] + ([step["copy_from"]] if step["copy_from"] else []) if p in made}
        for j in sorted(before):
            visit(j, active)
        active.discard(i)
        done.add(i)
        result.append(step)

    for i in range(len(steps)):
        visit(i, set())
    return result


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(1 << 22)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def copy_file(source, target):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copyfile(source, target)  # follows links, so a link in the tree becomes a file in the kit
    os.chmod(target, 0o644)


def copy_tree(source, target):
    for base, _, names in os.walk(source, followlinks=True):
        for name in names:
            copy_file(os.path.join(base, name), os.path.join(target, os.path.relpath(base, source), name))


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--execroot", required=True)
    p.add_argument("--aquery", required=True)
    p.add_argument("--compiler", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--allow-newer-sources", action="store_true",
                   help="do not refuse a result that is older than a source (a checkout can touch sources)")
    args = p.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        die("--commit is %r, and has to be a full commit: 40 lower-case hex digits" % args.commit)
    root, out = os.path.abspath(args.execroot), os.path.abspath(args.out)
    if os.path.exists(out):
        die("%s is there already" % out)
    query = Query(args.aquery)
    steps = order([step_of(query, a) for a in query.actions])
    print("%d steps" % len(steps))
    check_library(steps)
    check_proved(steps)
    check_compiler(root, args.compiler)
    check_fresh(root, steps, args.allow_newer_sources)

    # The sources that the steps read, at the paths that the steps name.
    sources = sorted({p for s in steps for p in s["reads"] if not p.startswith("bazel-out/")})
    for path in sources:
        if not os.path.isfile(os.path.join(root, path)):
            die("%s is a source of a step, and is not in %s" % (path, root))
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda s: copy_file(os.path.join(root, s), os.path.join(out, "source", s)), sources))
    print("%d source files" % len(sources))

    # The logic's hash lists are made by Bazel, and are inputs of the logic steps.
    for name in ("logic.hashes", "linux_logic.hashes"):
        copy_file(os.path.join(root, BIN + "bazel", name), os.path.join(out, name))

    pre = os.path.join(out, "prebuilt")
    copy_tree(os.path.join(root, BIN + "bazel/checked_logic"), os.path.join(pre, "checked_logic"))
    copy_tree(os.path.join(root, BIN + "bazel/checked_linux_logic"), os.path.join(pre, "checked_linux_logic"))
    for crate in LIBRARY:
        for ext in KEPT:
            name = "%s/%s.%s" % (crate, crate, ext)
            copy_file(os.path.join(root, BIN + "library", name), os.path.join(pre, "library", name))

    recipe = [{k: v for k, v in s.items() if k not in ("reads",)} for s in steps]
    with open(os.path.join(out, "recipe.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(recipe, f, indent=1)
        f.write("\n")

    files = {}
    paths = []
    for base, _, names in os.walk(out):
        for name in names:
            paths.append(os.path.join(base, name))
    paths.sort()
    with ThreadPoolExecutor(8) as pool:
        sums = list(pool.map(sha256_of, paths))
    for path, digest in zip(paths, sums):
        files[os.path.relpath(path, out).replace(os.sep, "/")] = [os.path.getsize(path), digest]
    kit = {
        "format": FORMAT,
        "compiler_sha256": sha256_of(args.compiler),
        "commit": args.commit,
        "library": LIBRARY,
        "files": files,
    }
    with open(os.path.join(out, "KIT.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(kit, f, indent=1, sort_keys=True)
        f.write("\n")
    print("%d files, %d bytes" % (len(files), sum(v[0] for v in files.values())))


if __name__ == "__main__":
    main()

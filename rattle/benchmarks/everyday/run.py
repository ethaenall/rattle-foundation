#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""How many everyday functions are proved with nothing but their contract?

    python3 rattle/benchmarks/everyday/run.py --compiler ~/rattle-x86_64-linux
    python3 rattle/benchmarks/everyday/run.py --only clamp,merge --goals

functions/NAME/ holds lib.rt (the contract and a body that meets it), wrong.rt (the same contract with a body that
doesn't) and, where the contract needs a word of its own, specs.antt. For each one this makes packages in a temporary
folder and

  * runs the call of examples.json in both, with no proof, and stops if an answer isn't the one written there,
  * runs `cargo rattle prove` on both. The only file in proofs/ is the one line that turns on the default tactic, as
    `cargo rattle new` writes it: no invariant, no lemma, no answer to a goal.

A refusal says that the tactic ran and found no proof, and no more: it also refuses a right body with a loop. The values
that it prints are a hint and no counterexample (stack/cargo-rattle/PROVE-JSON.md, `broken_by`). So this prints both as
what they are, and counts apart the wrong versions beside a right one that isn't proved either. A goal that the tactic
left at a limit of its own, or never tried, is not proved, and refuses nothing.

Exit status: 0 if everything ran. 1 if a wrong version was proved, or if none of its clauses was refused although the
right one is proved. 2 if something broke: no compiler, code or a contract that doesn't compile, an example with another
answer, a proof run that crashed, took too long, contradicts itself or says something that open_goals() doesn't know.
Then nothing is counted.

Standard library only; Python 3.11 or newer, as `cargo rattle` needs.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
FUNCTIONS = HERE / "functions"
CARGO_RATTLE = HERE.parents[2] / "stack/cargo-rattle/cargo-rattle"
TACTIC = "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n"
FORMAT = 1  # the `version` of cargo rattle's JSON lines that this reads

# What `prove` says of a wrong version, in the words of the last lines.
SUGGESTED = "refused at a clause, with values that the tactic suggests"
REFUSED = "refused at a clause, without values"
SAME = "not proved, like the right version"
NO_CLAUSE = "NOT PROVED, BUT NO CLAUSE IS REFUSED"
PROVED = "PROVED"


class Broken(Exception):
    """Something that is no result: the benchmark or the tools have to be mended first."""


def names(folder=FUNCTIONS):
    return sorted(p.name for p in folder.iterdir() if p.is_dir())


def examples():
    return json.loads((HERE / "examples.json").read_text(encoding="utf-8"))


def package(work, name, source, main=None, functions=FUNCTIONS):
    """A package with SOURCE (`lib.rt` or `wrong.rt`) of the function, in a new folder: a library, or with MAIN a program."""
    folder = Path(work) / f"{name}-{Path(source).stem}{'-example' if main else ''}"
    (folder / "src").mkdir(parents=True)
    (folder / "proofs").mkdir()
    text = (functions / name / source).read_text(encoding="utf-8")
    if re.search(r"^(?!\s*//).*\breturns\b", text, re.M):
        raise Broken(f"{source} uses the name `returns`, so a goal of that name could be taken for a clause")
    if main:
        text += f"\n#[unconfined]\nfn main() {{\n    println!(\"{{:?}}\", {main});\n}}\n"
    write = lambda path, body: (folder / path).write_text(body, encoding="utf-8", newline="\n")  # noqa: E731
    write("src/main.rt" if main else "src/lib.rt", text)
    write("proofs/Lib.antt", TACTIC)
    write("Rattle.json", json.dumps({"name": name, "version": "0.1.0", "crates": {name: {"path": ".", "deps": ["std"]}}}, indent=2) + "\n")
    specs = functions / name / "specs.antt"
    if specs.is_file():
        (folder / "specs").mkdir()
        shutil.copy(specs, folder / "specs/Lib.antt")
    return folder


def known(place, value, *allowed):
    """VALUE, if it is one of those that this knows how to read."""
    if value not in allowed or isinstance(value, bool):
        raise Broken(f"`prove` says {place} = {value!r}, and this knows {' or '.join(map(repr, allowed))}")
    return value


def open_goals(name, status, out, err):
    """The goals that a finished `prove --message-format json` of the crate NAME left open, which are none if it proved it.
    STATUS is how it ended, OUT and ERR what it printed. Only what is named here is a result, and all else is Broken.
    PROVE-JSON.md lets a reader skip a line or a key that it doesn't know. This stops, since a number may hang on it."""
    try:
        lines = [json.loads(line) for line in out.splitlines() if line.strip()]
        for line in lines:
            known("version", line["version"], FORMAT)
            known("reason", line["reason"], "goal", "unfold-suggestion", "error", "prove-finished")  # a suggestion closes no goal
        if [line["reason"] for line in lines].count("prove-finished") != 1 or lines[-1]["reason"] != "prove-finished":
            raise Broken(f"`prove` did not end with its one last line (exit status {status})")
        end = lines[-1]
        goals = [line for line in lines if line["reason"] == "goal"]
        errors = [line for line in lines if line["reason"] == "error"]
        for error in errors:
            if known("severity of an error", error["severity"], "error", "warning") == "error":
                raise Broken(f"`prove` stopped at an error, which is no open goal: {error['message']}")
        for key in end:
            known("a key of the last line", key, "reason", "version", "verdict", "exit_status", "goals", "errors", "message", "alone")
        verdict = known("verdict", end["verdict"], "proved", "refused")
        known("message", end["message"], None)
        known("alone", end.get("alone", [name]), [name])  # a library is proved with no program that uses it
        for place, found in (("the exit status of `prove`", status), ("exit_status", end["exit_status"])):
            known(f"{verdict}, and {place}", found, 0 if verdict == "proved" else 101)
        known("goals", end["goals"], len(goals))
        known("errors", end["errors"], len(errors))
        if bool(goals) != (verdict == "refused"):
            raise Broken(f"`prove` says {verdict}, with {len(goals)} open goals")
        if goals and not re.search(r"^found [1-9]\d* errors?$", err, re.M):  # its last words, which a compiler that crashed doesn't say
            raise Broken("the compiler printed goals and did not come to its end")
        for goal in goals:
            for key, allowed in (("crate", [name]), ("kind", ["goal"]), ("severity", ["error"]), ("code", ["rattle.open-goal"]),
                                 ("status", ["open", "refused", "timed_out"])):
                known(f"{key} of a goal", goal[key], *allowed)
            for key, kind in (("declaration", str), ("name", str), ("line", int), ("notes", list), ("facts", list)):
                known(f"the type of {key} of a goal", type(goal[key]).__name__, kind.__name__)
            goal["asked"] = {fact["name"]: str(fact["text"]) for fact in goal["facts"] if fact["given"]}  # what proofs/Invariants.antt gives
            goal["values"] = values_of(goal)
        return goals
    except (ValueError, KeyError, TypeError, AttributeError) as why:
        raise Broken(f"`prove` printed something that this can't read ({why!r}), exit status {status}") from None


class Tools:
    """`cargo rattle` with one compiler package."""

    def __init__(self, compiler, threads=None, timeout=1800):
        own = Path(compiler) / "cargo-rattle"  # the one that knows the options of this compiler
        self.script = own if own.is_file() else CARGO_RATTLE
        self.env = dict(os.environ, RATTLE_COMPILER=str(compiler), CARGO_RATTLE_PROVE_CACHE="0")
        self.threads, self.timeout = threads, timeout

    def call(self, folder, *words):
        command = [sys.executable, "-B", str(self.script), *words]
        with subprocess.Popen(command, cwd=folder, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, encoding="utf-8", errors="replace", start_new_session=True) as process:
            try:
                out, err = process.communicate(timeout=self.timeout)
            except BaseException as why:  # too slow, or Ctrl+C: stop the compiler too, which is a process of its own
                os.killpg(process.pid, signal.SIGKILL)
                if isinstance(why, subprocess.TimeoutExpired):
                    raise Broken(f"`cargo rattle {words[0]}` gave no answer in {self.timeout} s") from None
                raise
        return process.returncode, out, err

    def run(self, folder):
        """What the program of the package prints, built with no proof."""
        status, out, err = self.call(folder, "run", "--quiet")
        if status:
            raise Broken(f"the example does not build or run (exit status {status}):\n{out}{err}")
        return out.strip()

    def prove(self, name, folder):
        """The goals that stay open, with no result kept from an earlier run."""
        jobs = ["--jobs", str(self.threads)] if self.threads else []
        status, out, err = self.call(folder, "prove", "--message-format", "json", *jobs)
        try:
            return open_goals(name, status, out, err)
        except Broken as why:
            raise Broken(f"{why}\n{err[-2000:]}".rstrip()) from None


def reason(goals):
    """What the prover was not given for the right version, in words that are the same for functions that need the same."""
    asked = {name: text for goal in goals for name, text in goal["asked"].items()}
    if all(goal["status"] == "open" for goal in goals):
        measures = any(name.endswith("-measure") for name in asked)
        return "`while` loops with no measure, so the tactic is not even tried" if measures else "the tactic is not even tried"
    if any(text.endswith("Type κ") for text in asked.values()):  # the type of a loop's invariant
        return "a loop with no invariant"
    return "the tactic finds no proof"


def is_clause(name, goal):
    """Whether a goal asks for a clause of the contract of the function NAME. Others are of another function in the file, or
    ask for what any code owes: no overflow, an index in bounds, a loop that ends."""
    return goal["declaration"] == name and (goal["name"] == "returns" or goal["name"].startswith("returns-"))


def judge(name, right, wrong):
    """What is said of a wrong version, from the open goals of both."""
    if not wrong:
        return PROVED
    if right:
        return SAME
    clauses = [goal for goal in wrong if is_clause(name, goal) and goal["status"] == "refused"]
    if not clauses:
        return NO_CLAUSE
    return SUGGESTED if any(goal["values"] for goal in clauses) else REFUSED


def values_of(goal):
    """The values that the tactic suggests for a goal, as `a = 3, b = 4`, or "". They fit what is known there, and that may be
    less than what is true. Newer packages say them in `broken_by`, preview 2 only in the tactic's notes."""
    if goal.get("broken_by") is not None:
        return ", ".join(f"{v['name']} = {v['value']}" for v in goal["broken_by"]["values"])
    said = " ".join(goal["notes"])
    if not re.search(r"\bhold\b.*\bfails\b", said):
        return ""
    pairs = re.findall(r"`known\.args\.([\w.]+)` = `(?:[\w.]+\.)?(?:pos )?([^`]+)`", said)
    return ", ".join(f"{name} = {value}" for name, value in sorted(pairs)) or "some, for no argument"


def measure(name, tools, work, example):
    """The open goals of the right and of the wrong version, after a look at the example of each."""
    goals = {}
    for kind, source in (("right", "lib.rt"), ("wrong", "wrong.rt")):
        answer = tools.run(package(work, name, source, main=example["call"]))
        if answer != example[kind]:
            raise Broken(f"the example of the {kind} version gives {answer}, and examples.json says {example[kind]}")
        goals[kind] = tools.prove(name, package(work, name, source))
    return goals


def summary(results):
    """The last lines, from the open goals of each function."""
    reasons = Counter(reason(r["right"]) for r in results.values() if r["right"])
    said = Counter(judge(name, **r) for name, r in results.items())
    alone = len(results) - reasons.total()
    lines = [f"everyday functions: {len(results)}",
             f"  {alone:3}  proved by the default tactic alone",
             "    -  proved with a language model's help: not measured",
             f"  {reasons.total():3}  not proved by the default tactic"]
    lines += [f"       {count:3}  {why}" for why, count in reasons.most_common()]
    lines.append(f"wrong versions: {len(results)}")
    lines += [f"  {said[what]:3}  {what}" for what in (SUGGESTED, REFUSED, SAME, NO_CLAUSE, PROVED)]
    return "\n".join(lines)


def find_compiler(given):
    if not sys.platform.startswith("linux"):
        raise Broken("proofs need Linux")
    folder = given or os.environ.get("RATTLE_COMPILER")
    if not folder:
        raise Broken("say where the unpacked Linux package is, with --compiler or RATTLE_COMPILER")
    folder = Path(folder).expanduser().resolve()
    if not (folder / "prove").is_dir():
        raise Broken(f"{folder} has no prove/ folder, so it can't prove")
    return folder


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--compiler", metavar="DIR", help="an unpacked Linux package with a prove/ folder (default: $RATTLE_COMPILER)")
    ap.add_argument("--only", metavar="NAMES", help="these functions, with commas between them")
    ap.add_argument("--goals", action="store_true", help="also print the goals that stay open")
    ap.add_argument("--keep", metavar="DIR", help="make the packages in this new folder and leave them there, to try one by hand")
    ap.add_argument("--threads", metavar="N", type=int, help="the prover's threads (default: one for each processor)")
    args = ap.parse_args(argv)
    results = {}
    try:
        chosen = list(dict.fromkeys(args.only.split(","))) if args.only else names()  # a name given twice counts once
        calls = examples()
        for name in chosen:
            if name not in names() or name not in calls:
                raise Broken(f"no such function, or no example for it: {name}")
        tools = Tools(find_compiler(args.compiler), args.threads)
        if args.keep:
            Path(args.keep).mkdir(parents=True)
        with tempfile.TemporaryDirectory(prefix="everyday-") as temporary:
            for name in chosen:
                started = time.monotonic()
                try:
                    results[name] = r = measure(name, tools, args.keep or temporary, calls[name])
                except Broken as why:
                    raise Broken(f"{name}: {why}") from None
                state = "not proved" if r["right"] else "proved"
                print(f"{name:14} {state:11} wrong version: {judge(name, **r)}   ({time.monotonic() - started:.0f} s)", flush=True)
                for kind in r if args.goals else ():
                    for goal in r[kind]:
                        said = f"{goal['status']}, suggested: {goal['values']}" if goal["values"] else goal["status"]
                        print(f"    {kind}: {goal['name']} (line {goal['line']}): {said}", flush=True)
    except (Broken, OSError, ValueError) as why:
        print(f"run.py: {why}\nNothing is counted.", file=sys.stderr)
        return 2
    print("\n" + summary(results))
    return 1 if {judge(name, **r) for name, r in results.items()} & {NO_CLAUSE, PROVED} else 0


if __name__ == "__main__":
    sys.exit(main())

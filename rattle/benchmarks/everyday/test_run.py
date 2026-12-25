# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""The everyday functions are what the README says, and run.py counts only what a whole proof run says.

`Files` reads the files. `Runs` starts run.py on a stand-in for the compiler package: a `cargo-rattle` that prints what a
test tells it to and ends as it is told, so that every way in which a real one can break goes through the real processes.
`Compiler` uses the real one when $RATTLE_COMPILER names an unpacked Linux package that has a `prove/` folder.

Run: python3 -B -m unittest discover -s rattle/benchmarks/everyday -v
     RATTLE_COMPILER=/path/to/rattle-x86_64-linux python3 -B -m unittest discover -s rattle/benchmarks/everyday -v
"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as R  # noqa: E402


def read(path):
    return Path(path).read_text(encoding="utf-8")


def parts(text):
    """The code of a file as (all up to the body of its last function, that body), with comments and blank lines left out."""
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("//")]
    start = max(i for i, line in enumerate(lines) if line == "{")
    return "\n".join(lines[:start]), "\n".join(lines[start:])


def goal(name, status="refused", given=(), **more):
    """A goal line of the function that is tried, which the stand-in writes for NAME. GIVEN are the invariants and measures it lacks."""
    facts = [{"name": n, "text": "x → ℕ" if n.endswith("-measure") else "x → Type κ", "given": True} for n in given]
    return {"reason": "goal", "version": 1, "kind": "goal", "severity": "error", "code": "rattle.open-goal", "status": status, "crate": "NAME",
            "declaration": "NAME", "name": name, "line": 7, "facts": [*facts, {"name": "args", "text": "x", "given": False}], "notes": [], **more}


def error(severity="error", **more):
    return {"reason": "error", "version": 1, "severity": severity, "message": "`lowest` is not in scope", "file": "src/lib.rt", **more}


def end(verdict, status, goals=0, errors=0, **more):
    return {"reason": "prove-finished", "version": 1, "verdict": verdict, "exit_status": status, "goals": goals, "errors": errors, "message": None, **more}


def refused(*goals):
    return {"lines": [*goals, end("refused", 101, len(goals))], "status": 101}


YES = {"lines": [end("proved", 0)], "status": 0}
NO = refused(goal("returns"))
VALUES = {"broken_by": {"values": [{"name": "value", "value": "3"}, {"name": "low", "value": "4"}]}}
SUGGESTED = refused(goal("returns-clause-below", **VALUES))
LOOP = refused(goal("returns", given=["loop-n"]))
WHILE = refused(goal("loop-i-init", "open", ["loop-i", "loop-i-measure"]), goal("returns", "open", ["loop-i", "loop-i-measure"]))


class Files(unittest.TestCase):
    def test_each_function_has_its_files_and_an_example(self):
        self.assertEqual(sorted(R.examples()), R.names())
        for name in R.names():
            files = {p.name for p in (R.FUNCTIONS / name).iterdir()}
            self.assertLessEqual({"lib.rt", "wrong.rt"}, files, name)
            self.assertLessEqual(files, {"lib.rt", "wrong.rt", "specs.antt"}, f"{name}: there is no place for a proof here")
            example = R.examples()[name]
            self.assertIn(f"{name}(", example["call"])
            self.assertNotEqual(example["right"], example["wrong"], name)

    def test_the_wrong_version_has_the_same_contract_and_another_body(self):
        for name in R.names():
            contract, body = parts(read(R.FUNCTIONS / name / "lib.rt"))
            same, wrong = parts(read(R.FUNCTIONS / name / "wrong.rt"))
            self.assertEqual(contract, same, f"{name}: the two contracts differ")
            self.assertNotEqual(body, wrong, name)
            self.assertIn("/// Wrong on purpose: ", read(R.FUNCTIONS / name / "wrong.rt"))

    def test_each_contract_is_total_promises_something_and_is_said_in_words(self):
        for name in R.names():
            text = read(R.FUNCTIONS / name / "lib.rt")
            contract, _ = parts(text)
            self.assertRegex(contract, rf"#\[total\]\npub fn {name}\(", name)
            self.assertRegex(contract, r"\n    ensures ", name)
            self.assertIn("/// The contract in words: ", text, name)

    def test_no_file_holds_a_proof_or_a_way_round_one(self):
        for path in R.FUNCTIONS.rglob("*"):
            if path.is_file():
                for word in ("axiom", "unproved", "postulate", "prove!", "#[partial]", "unsafe", "default_tactic"):
                    self.assertNotIn(word, read(path), f"{path} says {word}")

    def test_a_package_holds_the_function_and_only_the_line_of_the_tactic(self):
        self.assertIn(R.TACTIC.strip(), read(R.CARGO_RATTLE), "`cargo rattle new` writes another line")
        with tempfile.TemporaryDirectory() as work:
            folder = R.package(work, "count_words", "wrong.rt")
            self.assertEqual(read(folder / "src/lib.rt"), read(R.FUNCTIONS / "count_words/wrong.rt"))
            self.assertEqual(read(folder / "specs/Lib.antt"), read(R.FUNCTIONS / "count_words/specs.antt"))
            self.assertEqual([p.name for p in (folder / "proofs").iterdir()], ["Lib.antt"])
            self.assertEqual(read(folder / "proofs/Lib.antt"), R.TACTIC)
            self.assertIn("count_words(\"a\")", read(R.package(work, "count_words", "lib.rt", main="count_words(\"a\")") / "src/main.rt"))

    def test_a_body_with_a_name_that_makes_goals_look_like_clauses_is_not_tried(self):
        """`returns-n-requires` would be a goal of a call to a function `returns`, and `returns-init` of a loop with that label."""
        with tempfile.TemporaryDirectory() as work:
            for body, broken in (("    fn returns(n: u8) {}\n", True), ("    'returns: loop {}\n", True), ("    // it returns\n", False), ("    returned();\n", False)):
                folder = Path(work) / str(len(body)) / "functions/clamp"
                folder.mkdir(parents=True)
                (folder / "lib.rt").write_text("pub fn clamp()\n{\n" + body + "}\n", encoding="utf-8")
                with self.assertRaisesRegex(R.Broken, "the name `returns`") if broken else contextlib.nullcontext():
                    R.package(folder, "clamp", "lib.rt", functions=folder.parent)

    def test_the_readme_lists_each_function_and_its_block_is_what_run_py_prints_for_that_table(self):
        text = read(HERE / "README.md")
        rows = re.findall(r"^\| \[`(\w+)`\]\(functions/(\w+)/lib\.rt\) \|[^|]*\| (yes|no) \| [^|]* \|$", text, re.M)
        self.assertEqual([r[0] for r in rows], R.names())
        self.assertEqual([r[0] for r in rows], [r[1] for r in rows])
        read_as = lambda name, plan: R.open_goals(name, plan["status"], "\n".join(map(json.dumps, plan["lines"])).replace("NAME", name), "found 1 error\n")  # noqa: E731
        results = {}
        for name, _, proved in rows:
            right, wrong = (YES, SUGGESTED) if proved == "yes" else (WHILE, WHILE) if name == "merge" else (LOOP, LOOP)
            results[name] = {"right": read_as(name, right), "wrong": read_as(name, wrong)}
        self.assertIn("\n" + R.summary(results) + "\n```\n", text)

    def test_the_second_spec_of_count_words_is_compared_with_the_first_as_it_is(self):
        folder = HERE / "spec-checks/src"
        self.assertEqual((folder / "CountWords/First.antt").read_bytes(), (R.FUNCTIONS / "count_words/specs.antt").read_bytes())
        self.assertIn("\npub specs_agree : (text : List ℕ) → word_count text ≡ piece_count text\n", read(folder / "CountWords.antt"))


STAND_IN = r"""
import json, os, signal, sys
from pathlib import Path
name, kind = Path.cwd().name.split("-")[:2]
plan = json.loads((Path(__file__).parent / "plan.json").read_text(encoding="utf-8"))
part = plan.get(f"{name}-{kind}") or plan[kind]
if sys.argv[1:] == ["run", "--quiet"]:
    print(part.get("answer") or json.loads(Path(plan["examples"]).read_text(encoding="utf-8"))[name]["right" if kind == "lib" else "wrong"])
    sys.exit(part.get("run_status", 0))
if sys.argv[1:] != ["prove", "--message-format", "json", *plan["jobs"]] or os.environ["CARGO_RATTLE_PROVE_CACHE"] != "0":
    sys.exit("the stand-in was called in another way: " + repr(sys.argv))
lines = part.get("lines", ())
for line in lines:
    print(json.dumps(line).replace("NAME", name), flush=True)
sys.stderr.write(part.get("err", "found 1 error\n" if any(line["reason"] == "goal" for line in lines) else ""))
sys.stdout.buffer.write(bytes.fromhex(part.get("raw", "")))
sys.stdout.flush()
if part.get("signal"):
    os.kill(os.getpid(), signal.SIGKILL)
sys.exit(part["status"])
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "run.py proves on Linux only")
class Runs(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.package = Path(temporary.name)
        (self.package / "prove").mkdir()
        (self.package / "cargo-rattle").write_text(STAND_IN, encoding="utf-8")

    def plan(self, right, wrong, jobs=(), **others):
        plan = {"lib": right, "wrong": wrong, "jobs": jobs, "examples": str(HERE / "examples.json"), **others}
        (self.package / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    def main(self, right, wrong, *argv, only="clamp", **more):
        self.plan(right, wrong, **more)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = R.main(["--compiler", str(self.package), "--only", only, *argv])
        return code, out.getvalue(), err.getvalue()

    def test_what_is_said_of_a_wrong_version(self):
        slow, untried = goal("returns", "timed_out", **VALUES), goal("returns", "open", **VALUES)
        safety, helper = goal("overflow_add-sum", **VALUES), goal("returns", declaration="helper", **VALUES)
        for right, wrong, code, said in (
            (YES, SUGGESTED, 0, "refused at a clause, with values that the tactic suggests"),
            (YES, NO, 0, "refused at a clause, without values"),
            (YES, refused(slow, untried, safety, helper, goal("returns-clause-a")), 0, "refused at a clause, without values"),
            (NO, SUGGESTED, 0, "not proved, like the right version"),
            (WHILE, WHILE, 0, "not proved, like the right version"),
            (YES, refused(safety), 1, "NOT PROVED, BUT NO CLAUSE IS REFUSED"),
            (YES, refused(slow), 1, "NOT PROVED, BUT NO CLAUSE IS REFUSED"),
            (YES, refused(untried), 1, "NOT PROVED, BUT NO CLAUSE IS REFUSED"),
            (YES, WHILE, 1, "NOT PROVED, BUT NO CLAUSE IS REFUSED"),
            (YES, refused(helper), 1, "NOT PROVED, BUT NO CLAUSE IS REFUSED"),
            (YES, refused(goal("returnsaved", **VALUES)), 1, "NOT PROVED, BUT NO CLAUSE IS REFUSED"),
            (YES, YES, 1, "PROVED"),
            (NO, YES, 1, "PROVED"),
        ):
            with self.subTest(said=said, right=right, wrong=wrong):
                got, out, err = self.main(right, wrong)
                self.assertEqual((got, err), (code, ""))
                self.assertRegex(out, rf"^clamp +{'proved' if right is YES else 'not proved'} +wrong version: {said} ")
                self.assertEqual(re.findall(r"^    1  (.*)$", out.split("wrong versions: 1\n")[1], re.M), [said])

    def test_the_numbers_add_up(self):
        code, out, _ = self.main(YES, SUGGESTED, only="clamp,largest,merge,to_clock,has_digit,count_words,transfer",
                                 **{"largest-lib": LOOP, "largest-wrong": LOOP, "merge-lib": WHILE, "merge-wrong": WHILE, "has_digit-lib": NO,
                                    "count_words-lib": refused(goal("returns", given=["loop-i", "loop-i-measure"])),
                                    "transfer-lib": refused(goal("returns", "open"))})
        self.assertEqual(code, 0)
        self.assertTrue(out.endswith(
            "everyday functions: 7\n"
            "    2  proved by the default tactic alone\n"
            "    -  proved with a language model's help: not measured\n"
            "    5  not proved by the default tactic\n"
            "         2  a loop with no invariant\n"
            "         1  `while` loops with no measure, so the tactic is not even tried\n"
            "         1  the tactic finds no proof\n"
            "         1  the tactic is not even tried\n"
            "wrong versions: 7\n"
            "    2  refused at a clause, with values that the tactic suggests\n"
            "    0  refused at a clause, without values\n"
            "    5  not proved, like the right version\n"
            "    0  NOT PROVED, BUT NO CLAUSE IS REFUSED\n"
            "    0  PROVED\n"), out)

    def test_a_name_that_is_given_twice_counts_once(self):
        code, out, _ = self.main(YES, SUGGESTED, only="clamp,to_clock,clamp")
        self.assertEqual((code, len(re.findall("^clamp ", out, re.M))), (0, 1))
        self.assertIn("everyday functions: 2\n", out)

    def test_a_run_that_broke_is_never_counted(self):
        broken = {
            "killed before it said anything": {"status": 0, "signal": True},
            "no last line": {"lines": [goal("returns")], "status": 101},
            "nothing at all": {"status": 0},
            "killed after `proved`": dict(YES, signal=True),
            "`proved`, and then exit status 101": dict(YES, status=101),
            "`refused`, and then exit status 0": dict(NO, status=0),
            "`refused` with another exit status than it says": dict(NO, status=1),
            "`proved` that says exit status 101": {"lines": [end("proved", 101)], "status": 101},
            "`refused` that says exit status 0": {"lines": [goal("returns"), end("refused", 0, 1)], "status": 0},
            "refused with no goal": refused(),
            "proved with an open goal": {"lines": [goal("returns"), end("proved", 0, 1)], "status": 0},
            "fewer goals than it says": {"lines": [goal("returns"), end("refused", 101, 2)], "status": 101},
            "more errors than it says": {"lines": [error("warning"), end("proved", 0)], "status": 0},
            "two last lines": {"lines": [goal("returns"), end("refused", 101, 1), end("proved", 0, 1)], "status": 0},
            "the same last line twice": {"lines": [goal("returns"), end("refused", 101, 1), end("refused", 101, 1)], "status": 101},
            "a goal after the last line": {"lines": [end("refused", 101, 1), goal("returns")], "status": 101},
            "a proof kit that is damaged": {"lines": [end("failed", 1)], "status": 1},
            "a proof kit that is damaged, with the status of a refusal": {"lines": [end("failed", 101)], "status": 101},
            "a step that took too long": {"lines": [end("timed_out", 1)], "status": 1},
            "a verdict that this doesn't know": {"lines": [goal("returns"), end("perhaps", 101, 1)], "status": 101},
            "a contract that doesn't compile": {"lines": [error(), end("refused", 101, 0, 1)], "status": 101},
            "an error beside a goal": {"lines": [goal("returns"), error(), end("refused", 101, 1, 1)], "status": 101},
            "an option that the compiler lacks": {"lines": [error(file=None), end("refused", 101, 0, 1)], "status": 101},
            "a goal with a status that this doesn't know": refused(goal("returns", "skipped")),
            "a step that crashed after a goal, as main says it": {"lines": [goal("returns"), end("refused", 102, 1)], "status": 102},
            "a limit of the compiler after a goal": {"lines": [goal("returns"), end("refused", 3, 1)], "status": 3},
            "a file that changed after a goal": {"lines": [goal("returns"), end("refused", 4, 1)], "status": 4},
            "a compiler that crashed after a goal, as preview 2 says it": dict(NO, err="error: the theorem of `clamp` failed\n"),
            "a proof that rests on foreign contracts": {"lines": [end("proved", 0, assumed=["getpid"])], "status": 0},
            "a last line with a key that this doesn't know": {"lines": [end("proved", 0, sampled=True)], "status": 0},
            "a last line with a message": {"lines": [end("proved", 0) | {"message": "only half of it"}], "status": 0},
            "another library that was proved alone": {"lines": [end("proved", 0, alone=["other"])], "status": 0},
            "an exit status that is no number": {"lines": [end("proved", False)], "status": 0},
            "a kind of line that this doesn't know": {"lines": [{"reason": "skipped", "version": 1}, end("proved", 0)], "status": 0},
            "an error of a severity that this doesn't know": {"lines": [error("fatal"), end("proved", 0, 0, 1)], "status": 0},
            "a goal of another crate": refused(goal("returns", crate="other")),
            "a goal of another kind": refused(goal("returns", kind="hint")),
            "a goal that is a warning": refused(goal("returns", severity="warning")),
            "a goal with another code": refused(goal("returns", code="rattle.closed-goal")),
            "a goal with no name": refused(goal(None)),
            "a goal of no function": refused(goal("returns", declaration=None)),
            "a goal with no line": refused(goal("returns", line=None)),
            "a goal with no facts": refused(goal("returns", facts=None)),
            "facts that are no list": refused(goal("returns", facts={})),
            "a fact with no text": refused(goal("returns", facts=[{"name": "loop-n", "given": True}])),
            "notes that are no list": refused(goal("returns", notes="none")),
            "values that can't be read": refused(goal("returns", broken_by={"values": [{"name": "value"}]})),
            "another version of the lines": {"lines": [dict(end("proved", 0), version=2)], "status": 0},
            "a last line with a field less": {"lines": [{"reason": "prove-finished", "version": 1, "verdict": "proved"}], "status": 0},
            "text between the lines": {"raw": (b"Proving\n" + json.dumps(end("proved", 0)).encode()).hex(), "status": 0},
            "a line that is cut off": {"raw": json.dumps(end("proved", 0)).encode()[:-9].hex(), "status": 0},
            "bytes that are no text": {"raw": b"\xff\xfe\n".hex(), "status": 0},
            "a line that is no object": {"raw": b"7\n".hex(), "status": 0},
            "an example that crashes after its answer": dict(YES, run_status=132),
            "an example with another answer": dict(YES, answer="16"),
        }
        both = ("no last line", "killed after `proved`", "an example that crashes after its answer", "an example with another answer")
        for what, plan in broken.items():  # each as the right version, which is tried first, and these four as the wrong one too
            for right, wrong in ((plan, NO), (NO, plan))[:1 + (what in both)]:
                with self.subTest(what=what, place="right" if right is plan else "wrong"):
                    code, out, err = self.main(right, wrong)
                    self.assertEqual((code, out), (2, ""))
                    self.assertRegex(err, r"^run\.py: clamp: (?s:.*)\nNothing is counted\.\n$")

    def test_a_function_that_broke_takes_the_numbers_of_the_others_with_it(self):
        code, out, err = self.main(YES, NO, only="clamp,merge", **{"merge-wrong": dict(YES, signal=True)})
        self.assertEqual(code, 2)
        self.assertNotIn("everyday functions:", out)
        self.assertIn("run.py: merge: ", err)

    def test_what_takes_nothing_from_a_result(self):
        """A warning, a proof of a library that no program uses, and a text that would close a goal but is not in proofs/."""
        for lines in ([error("warning"), end("proved", 0, 0, 1)], [end("proved", 0, alone=["NAME"])]):
            code, out, _ = self.main({"lines": lines, "status": 0}, NO)
            self.assertEqual(code, 0)
            self.assertIn("    1  proved by the default tactic alone\n", out)
        hint = {"lines": [goal("returns"), {"reason": "unfold-suggestion", "version": 1, "goal_id": 0}, end("refused", 101, 1)], "status": 101}
        code, out, _ = self.main(hint, hint)
        self.assertEqual(code, 0)
        self.assertIn("    1  not proved by the default tactic\n", out)

    def test_the_goals_are_printed_with_what_the_tactic_suggests(self):
        notes = ["the goal does not follow.", "The hypotheses hold, and the goal fails, where it asks for `x`, at `known.args.a`",
                 "= `RattleIntegers.Integer.pos 1`, `known.if-a-b.c` = `2`, `known.args.b.old` = `3`"]
        for more, shown in ((VALUES, ", suggested: value = 3, low = 4"), ({"notes": notes, "broken_by": None}, ", suggested: a = 1, b.old = 3"),
                            ({"notes": ["The hypotheses hold, and the goal fails, at `x` = `1`"]}, ", suggested: some, for no argument"),
                            ({"notes": ["each loop's invariant is ⊤ until Invariants.antt gives these"]}, "")):
            _, out, _ = self.main(YES, refused(goal("returns-clause-below", **more)), "--goals")
            self.assertIn(f"    wrong: returns-clause-below (line 7): refused{shown}\n", out)
            self.assertIn("with values" if shown else "without values", out.splitlines()[0])

    def test_the_command_ends_with_the_status_and_passes_the_threads_on(self):
        for right, wrong, status in ((YES, NO, 0), (YES, YES, 1), (YES, dict(YES, signal=True), 2)):
            self.plan(right, wrong, jobs=["--jobs", "3"])
            done = subprocess.run([sys.executable, "-B", str(HERE / "run.py"), "--only", "clamp", "--threads", "3"],
                                  env=dict(os.environ, RATTLE_COMPILER=str(self.package)), capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(done.returncode, status, done.stderr)

    def test_without_a_compiler_or_a_function_nothing_is_tried(self):
        for argv, env in ((["--only", "nothing"], str(self.package)), ([], ""), ([], str(HERE)), (["--keep", str(self.package)], str(self.package))):
            with mock.patch.dict(os.environ, {"RATTLE_COMPILER": env}), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(R.main(argv), 2)
            self.assertIn("Nothing is counted.", err.getvalue())

    def test_a_prover_that_is_too_slow_is_no_result_and_is_stopped_with_all_that_it_started(self):
        note = self.package / "child"
        (self.package / "cargo-rattle").write_text(
            "import subprocess, sys\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(note)!r}, 'w').write(str(child.pid))\n"
            "child.wait()\n", encoding="utf-8")
        with self.assertRaisesRegex(R.Broken, "gave no answer in 3 s"):
            R.Tools(self.package, timeout=3).prove("clamp", self.package)
        state = Path(f"/proc/{read(note)}/stat")
        for _ in range(50):  # a killed child is a zombie until init takes it, which may happen at any moment
            try:
                if read(state).rsplit(")", 1)[1].split()[0] == "Z":
                    return
            except (FileNotFoundError, ProcessLookupError):
                return
            time.sleep(0.1)
        self.fail("the child of the prover still runs")


@unittest.skipUnless(os.environ.get("RATTLE_COMPILER"), "set RATTLE_COMPILER to an unpacked Linux package that has a prove/ folder")
class Compiler(unittest.TestCase):
    def prove(self, change, change_wrong=lambda text: text):
        """What the real compiler says of the two versions of `to_clock`, after a change to both and one to the wrong one."""
        with tempfile.TemporaryDirectory() as temporary:
            functions = Path(temporary) / "functions"
            shutil.copytree(R.FUNCTIONS / "to_clock", functions / "to_clock")
            for source, changes in (("lib.rt", [change]), ("wrong.rt", [change, change_wrong])):
                path = functions / "to_clock" / source
                for each in changes:
                    path.write_text(each(read(path)), encoding="utf-8", newline="\n")
            tools = R.Tools(R.find_compiler(None))
            goals = [tools.prove("to_clock", R.package(temporary, "to_clock", source, functions=functions)) for source in ("lib.rt", "wrong.rt")]
            return R.judge("to_clock", *goals)

    @staticmethod
    def weak(text):
        """The contract without the two clauses that the wrong version breaks."""
        return re.sub(r"    ensures (same_time|minutes) .*\n", "", text)

    def test_a_contract_that_allows_the_wrong_version_is_noticed(self):
        self.assertEqual(self.prove(self.weak), "PROVED")

    def test_a_contract_that_allows_it_is_noticed_behind_a_loop_that_the_tactic_never_tries(self):
        slow = lambda text: text.replace("    (time / 3600, time / 60, time % 60)", "    let mut n = time;\n    while n >= 60 {\n        n -= 60;\n    }\n    (time / 3600, time / 60, n)")  # noqa: E731
        self.assertEqual(self.prove(self.weak, slow), "NOT PROVED, BUT NO CLAUSE IS REFUSED")

    def test_a_contract_that_allows_it_is_noticed_behind_a_helper_that_breaks_its_own_contract(self):
        helper = lambda text: text.replace("    (time / 3600, time / 60, time % 60)", "    #[total]\n    fn rest(n: u32) -> u32\n        ensures { result ≡ n % 60 }\n    {\n        n % 61\n    }\n    (time / 3600, time / 60, rest(time))")  # noqa: E731
        self.assertEqual(self.prove(self.weak, helper), "NOT PROVED, BUT NO CLAUSE IS REFUSED")

    def test_a_contract_that_does_not_compile_is_no_result(self):
        with self.assertRaisesRegex(R.Broken, "`sixty` is not in scope"):
            self.prove(lambda text: text.replace("result.1 < 60", "result.1 < sixty"))

    def test_the_two_specs_of_count_words_agree_and_nothing_is_assumed(self):
        command = [str(R.find_compiler(None) / "antt"), "report", "--no-cache", str(HERE / "spec-checks/src/CountWords.antt")]
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        said = json.loads(done.stdout)
        self.assertEqual((said["verdict"], said["trust"]["assumed"], said["trust"]["on_trust"]), ("accepted", [], []))


if __name__ == "__main__":
    unittest.main()

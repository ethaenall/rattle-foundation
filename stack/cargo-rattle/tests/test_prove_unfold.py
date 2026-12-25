# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for read-only top-3 `unfolding` + `grind` suggestions in `cargo rattle prove` (#444).

What these tests keep:
  - Local bindings (`known.`, `now.`, `args.`, `this-call.`) are dropped before ranking spec functions.
  - At most 3 `unfoldable pub` spec functions from the crate's own `specs/` are tried per open goal.
  - When a candidate closes a goal (either alone with status 0, or while other goals remain open),
    `prove` prints the pasteable text (and includes it under `paste` with `purpose: "unfolding"`
    in `--message-format json`), STILL exits refused, NEVER prints `Proved`, and NEVER modifies any
    file of the project (src/, specs/, proofs/, Rattle.json).
  - Probe runs with syntax/import/scope errors or compiler no-proof notes are never accepted.
  - `Controls` plants faults in the checks and shows that the tests above catch them.

Run: python3 -m unittest discover -s stack/cargo-rattle/tests -p 'test_prove_unfold.py' -v
"""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_build import write
from test_cargo_rattle import _cwd, cargo_rattle, run_cargo_rattle
from test_prove import Exec, ProveBase

REAL = unittest.skipUnless(
    os.environ.get("RATTLE_COMPILER")
    and (Path(os.environ.get("RATTLE_COMPILER", ".")) / "prove" / "KIT.json").is_file(),
    "needs $RATTLE_COMPILER, a compiler package with a prove/ folder",
)

SPECS_MULTI = """\
from Prim.Native.Nat use ℕ, ◌+◌, ◌*◌

abbrev pub helper_abbrev : ℕ → ℕ
helper_abbrev x = x + 1

unfoldable pub alpha_spec : ℕ → ℕ
alpha_spec x = x + 1

unfoldable pub beta_spec : ℕ → ℕ
beta_spec x = x + x

unfoldable pub gamma_spec : ℕ → ℕ
gamma_spec x = x * 2

unfoldable pub delta_spec : ℕ → ℕ
delta_spec x = x * 3
"""

OPEN_SINGLE = """\
error: `dbl` has goals that its tactic doesn't prove
 --> src/main.rt:4:1
  |
4 | pub fn dbl(x: u32) -> u32
  | ^
      this-call : ThisCall
      args : { x : ℕ; }
      requires : ⟦x < 1000⟧ where x = args.x
    goal returns, line 7 : ⟦result ≡ specs.beta_spec x⟧ where x = args.x, result = args.x + args.x
    otherwise answer each goal in proofs/, like this:
      from RattleGenerated.Prelude use ThisTarget
      mod proofs ⦃this_target : ThisTarget⦄ where
      from Rattle.demo.crate.needs use dbl-returns-goal
      pub dbl-returns {𝓁} : dbl-returns-goal {𝓁}
      dbl-returns known = grind_qf
"""

OPEN_TWO = OPEN_SINGLE + """\

error: `other` has goals that its tactic doesn't prove
  --> src/main.rt:10:1
   |
10 | pub fn other(x: u32) -> u32
   | ^
      this-call : ThisCall
      args : { x : ℕ; }
    goal returns, line 12 : ⟦result ≡ specs.delta_spec x⟧ where x = args.x, result = args.x
"""

ONLY_OTHER = """\
error: `other` has goals that its tactic doesn't prove
  --> src/main.rt:10:1
   |
10 | pub fn other(x: u32) -> u32
   | ^
      this-call : ThisCall
      args : { x : ℕ; }
    goal returns, line 12 : ⟦result ≡ specs.delta_spec x⟧ where x = args.x, result = args.x
"""


def snapshot_tree(folder):
    """{relative_path: sha256} for all project source files (excluding target/)."""
    sums = {}
    for base, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d != "target"]
        for name in sorted(names):
            p = Path(base) / name
            sums[p.relative_to(folder).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return sums


class ProbeExec(Exec):
    """Stand-in `_prove_exec` that fails the real `theorem` step and responds to unfold probes
    based on which spec function the scratch `Lib.antt` unfolds."""

    def __init__(self, initial_err, accept_spec=None, remaining_err="", probe_error=None):
        super().__init__()
        self.initial_err = initial_err
        self.accept_spec = accept_spec
        self.remaining_err = remaining_err
        self.probe_error = probe_error
        self.probes = []

    def __call__(self, command, cwd, env, what):
        self.calls.append((list(command), Path(cwd)))
        self.envs.append(dict(env))
        step = command[1]
        if step != "theorem":
            return super().__call__(command, cwd, env, what)
        # Distinguish the real theorem step from a scratch `_unfold` probe by `--output` path.
        out_path = Path(command[command.index("--output") + 1])
        is_probe = "_unfold" in out_path.parts
        if not is_probe:
            if "--tests" in command:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(b"out")
                return 0, "", ""
            return 1, "", self.initial_err
        lib_text = ""
        for i, w in enumerate(command):
            if w == "--antt" and i + 1 < len(command) and command[i + 1].startswith("Lib.antt="):
                lib_file = Path(cwd) / command[i + 1].split("=", 1)[1]
                lib_text = lib_file.read_text(encoding="utf-8")
                break
        self.probes.append(lib_text)
        if self.probe_error is not None:
            return 1, "", self.probe_error
        accepted = self.accept_spec if isinstance(self.accept_spec, (list, tuple, set)) else (
            [self.accept_spec] if self.accept_spec else [])
        if any(("unfolding %s\n" % spec) in lib_text for spec in accepted):
            if callable(self.remaining_err):
                rem = self.remaining_err(lib_text)
                if rem:
                    return 1, "", rem
            elif self.remaining_err:
                return 1, "", self.remaining_err
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"out")
            return 0, "", ""
        return 1, "", self.initial_err


class Ranking(unittest.TestCase):
    """Pure unit tests for symbol extraction, local-binding stripping, and MePo ranking."""

    def test_local_projections_are_dropped(self):
        goal = (
            "known.args.beta_spec + now.gamma_spec + args.delta_spec + this-call.alpha_spec"
            " ≡ specs.real_target x"
        )
        syms = cargo_rattle._unfold_symbols(goal)
        self.assertIn("real_target", syms)
        for dropped in ("beta_spec", "gamma_spec", "delta_spec", "alpha_spec"):
            self.assertNotIn(dropped, syms)

    def test_only_unfoldable_pub_specs_are_indexed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f = write(root / "specs/Lib.antt", SPECS_MULTI)
            specs = cargo_rattle._unfold_specs("demo", root, [f])
            names = [s["name"] for s in specs]
            self.assertEqual(names, ["alpha_spec", "beta_spec", "gamma_spec", "delta_spec"])
            self.assertNotIn("helper_abbrev", names)
            self.assertTrue(all(s["module"] == "Rattle.demo.specs" for s in specs))

    def test_nested_specs_and_lemmas_module_names(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f1 = write(root / "specs/Lib.antt", "unfoldable pub a : ℕ\n")
            f2 = write(root / "specs/Math.antt", "unfoldable pub b : ℕ\n")
            f3 = write(root / "specs/sub/Lib.antt", "unfoldable pub c : ℕ\n")
            f4 = write(root / "lemmas/Extra.antt", "unfoldable pub d : ℕ\n")
            specs = cargo_rattle._unfold_specs("demo", root, [f1, f2, f3, f4])
            by_name = {s["name"]: s["module"] for s in specs}
            self.assertEqual(by_name, {
                "a": "Rattle.demo.specs",
                "b": "Rattle.demo.specs.Math",
                "c": "Rattle.demo.specs.sub",
                "d": "Rattle.demo.specs.Lemmas.Extra",
            })

    def test_ranking_puts_mentioned_spec_first_and_caps_at_three(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f = write(root / "specs/Lib.antt", SPECS_MULTI)
            specs = cargo_rattle._unfold_specs("demo", root, [f])
            ranked = cargo_rattle._unfold_rank(specs, "⟦result ≡ specs.gamma_spec x⟧ where x = args.x", limit=3)
            self.assertEqual(len(ranked), 3)
            self.assertEqual(ranked[0]["name"], "gamma_spec")

    def test_ranking_finds_spec_mentioned_in_loop_invariant_fact(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f = write(root / "specs/Lib.antt", SPECS_MULTI)
            specs = cargo_rattle._unfold_specs("demo", root, [f])
            facts = [{"name": "loop-i", "text": "invariant : ⟦now.acc ≡ specs.delta_spec now.i⟧", "given": False}]
            ranked = cargo_rattle._unfold_rank(specs, "result ≡ loop-i.acc", facts=facts, limit=3)
            self.assertTrue(ranked)
            self.assertEqual(ranked[0]["name"], "delta_spec")


class Suggestions(ProveBase):
    """End-to-end `prove` tests using the stand-in `_prove_exec`."""

    def make_demo(self, extra_files=None):
        files = {"specs/Lib.antt": SPECS_MULTI,
                 "proofs/Lib.antt": "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n"}
        if extra_files:
            files.update(extra_files)
        return self.package(self.work / "p", {"demo": ("bin", ["std"], files)})

    def run_with_probe(self, pkg, probe, *extra):
        with mock.patch.object(cargo_rattle, "_prove_exec", probe):
            return self.prove(pkg, *extra)

    def test_closing_candidate_prints_pasteable_text_still_refuses_and_edits_nothing(self):
        pkg = self.make_demo()
        before = snapshot_tree(pkg)
        probe = ProbeExec(OPEN_SINGLE, accept_spec="beta_spec")
        status, out, err = self.run_with_probe(pkg, probe)
        self.assertEqual(status, 101)
        self.assertNotIn("Proved", err)
        self.assertIn("help: `dbl-returns` closes by unfolding `beta_spec`", err)
        self.assertIn("from Rattle.demo.specs use beta_spec", err)
        self.assertIn("unfolding beta_spec", err)
        self.assertIn("dbl-returns known = grind", err)
        # Candidate #1 closed it, so only 1 probe ran.
        self.assertEqual(len(probe.probes), 1)
        # Project files are byte-for-byte untouched and scratch folder is cleaned up.
        self.assertEqual(snapshot_tree(pkg), before)
        self.assertFalse((pkg / "target/prove/crates/demo/_unfold").exists())

    def test_second_or_third_candidate_closes_and_stops_at_three(self):
        pkg = self.make_demo()
        # OPEN_SINGLE mentions `beta_spec` and `+`, so `alpha_spec` (`x + 1`) ranks #2.
        probe = ProbeExec(OPEN_SINGLE, accept_spec="alpha_spec")
        status, _, err = self.run_with_probe(pkg, probe)
        self.assertEqual(status, 101)
        self.assertIn("help: `dbl-returns` closes by unfolding `alpha_spec`", err)
        self.assertEqual(len(probe.probes), 2)

        # When none of the top 3 closes the goal, stop at 3 probes and print no unfolding hint.
        open_mul = OPEN_SINGLE.replace("args.x + args.x", "args.x * 2 + args.x")
        probe_none = ProbeExec(open_mul, accept_spec="nonexistent_spec")
        status2, _, err2 = self.run_with_probe(pkg, probe_none)
        self.assertEqual(status2, 101)
        self.assertEqual(len(probe_none.probes), 3)
        self.assertNotIn("closes by unfolding", err2)

    def test_closes_one_goal_while_another_goal_remains_open(self):
        pkg = self.make_demo()
        probe = ProbeExec(OPEN_TWO, accept_spec="beta_spec", remaining_err=ONLY_OTHER)
        status, _, err = self.run_with_probe(pkg, probe)
        self.assertEqual(status, 101)
        self.assertIn("help: `dbl-returns` closes by unfolding `beta_spec`", err)
        self.assertNotIn("`other-returns` closes by unfolding", err)

    def test_probe_syntax_or_import_error_with_other_open_goal_is_never_treated_as_closed(self):
        pkg = self.make_demo()
        # Includes BOTH a real open-goal block for `other` (missing `dbl-returns`) AND a non-goal
        # compiler error — `saw_goal_block` is true, so only the non-goal-block guard stops this.
        probe = ProbeExec(
            OPEN_TWO,
            accept_spec="beta_spec",
            probe_error="error: level parameter `𝓁` is already in scope\n --> proofs/Lib.antt:5:1\n\n" + ONLY_OTHER,
        )
        status, _, err = self.run_with_probe(pkg, probe)
        self.assertEqual(status, 101)
        self.assertNotIn("closes by unfolding", err)

    def test_two_closing_goals_carry_header_and_spec_imports_without_duplicates(self):
        pkg = self.make_demo()
        two_same_spec = OPEN_SINGLE + "\n" + ONLY_OTHER.replace("delta_spec", "beta_spec")
        # First probe closes `dbl-returns` leaving `other-returns`; second closes `other-returns` (status 0).
        probe = ProbeExec(
            two_same_spec,
            accept_spec="beta_spec",
            remaining_err=lambda txt: "" if "other-returns known = grind" in txt else ONLY_OTHER.replace("delta_spec", "beta_spec"),
        )
        status, _, err = self.run_with_probe(pkg, probe)
        self.assertEqual(status, 101)
        self.assertIn("help: `dbl-returns` closes by unfolding `beta_spec`", err)
        self.assertIn("help: `other-returns` closes by unfolding `beta_spec`", err)
        # Second probe was checked with the first block carried in, so `mod proofs` and
        # `from Rattle.demo.specs use beta_spec` appear only once across both suggestions.
        self.assertEqual(probe.probes[1].count("mod proofs"), 1)
        self.assertEqual(probe.probes[1].count("from Rattle.demo.specs use beta_spec"), 1)
        second_hint = err.split("help: `other-returns` closes by unfolding `beta_spec`", 1)[1]
        self.assertNotIn("mod proofs", second_hint)
        self.assertNotIn("from Rattle.demo.specs use beta_spec", second_hint)
        self.assertIn("from Rattle.demo.crate.needs use other-returns-goal", second_hint)

    def test_no_unfold_flag_skips_all_unfold_probes(self):
        pkg = self.make_demo()
        probe = ProbeExec(OPEN_SINGLE, accept_spec="beta_spec")
        status, _, err = self.run_with_probe(pkg, probe, "--no-unfold")
        self.assertEqual(status, 101)
        self.assertEqual(probe.probes, [])
        self.assertNotIn("closes by unfolding", err)
        self.assertNotIn("Trying unfolding specs", err)

    def test_existing_mod_proofs_with_level_param_omits_duplicate_header_and_level(self):
        existing = (
            "from RattleGenerated.Prelude use ThisTarget\n"
            "mod proofs {𝓁} ⦃this_target : ThisTarget⦄ where\n"
            "from Rattle.demo.specs use beta_spec\n"
            "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n"
        )
        pkg = self.make_demo({"proofs/Lib.antt": existing})
        probe = ProbeExec(OPEN_SINGLE, accept_spec="beta_spec")
        status, _, err = self.run_with_probe(pkg, probe)
        self.assertEqual(status, 101)
        self.assertIn("help: `dbl-returns` closes by unfolding `beta_spec`", err)
        hint_part = err.split("help: `dbl-returns` closes by unfolding `beta_spec`", 1)[1]
        self.assertIn("pub dbl-returns : dbl-returns-goal {𝓁}", hint_part)
        self.assertNotIn("pub dbl-returns {𝓁} :", hint_part)
        # Already imported in Lib.antt -> omitted from pasteable snippet
        self.assertNotIn("  from Rattle.demo.specs use beta_spec", hint_part)
        # Scratch probe checks the exact pasteable text (no duplicate `mod proofs` or synthetic aliases)
        self.assertEqual(probe.probes[0].count("mod proofs"), 1)
        self.assertIn("pub dbl-returns : dbl-returns-goal {𝓁}", probe.probes[0])
        self.assertIn("unfolding beta_spec\ndbl-returns known = grind\n", probe.probes[0])

    def test_json_format_emits_goals_before_unfold_suggestion_lines(self):
        pkg = self.make_demo()
        probe = ProbeExec(OPEN_SINGLE, accept_spec="beta_spec")
        status, out, _ = self.run_with_probe(pkg, probe, "--message-format", "json")
        self.assertEqual(status, 101)
        lines = [json.loads(ln) for ln in out.splitlines()]
        self.assertEqual([ln["reason"] for ln in lines], ["goal", "unfold-suggestion", "prove-finished"])
        goal, sugg, end = lines
        self.assertEqual(end["verdict"], "refused")
        self.assertEqual(sugg["version"], 1)
        self.assertEqual(sugg["goal_id"], goal["id"])
        self.assertEqual((sugg["crate"], sugg["declaration"], sugg["name"]), ("demo", "dbl", "returns"))
        self.assertEqual((sugg["spec"], sugg["module"], sugg["file"]),
                         ("beta_spec", "Rattle.demo.specs", "proofs/Lib.antt"))
        self.assertIn("unfolding beta_spec\ndbl-returns known = grind\n", sugg["text"])

    def test_library_probe_strips_then_typing(self):
        pkg = self.package(self.work / "p_lib", {
            "demo": ("lib", ["std"], {
                "specs/Lib.antt": SPECS_MULTI,
                "proofs/Lib.antt": "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n",
            })
        })
        probe = ProbeExec(OPEN_SINGLE, accept_spec="beta_spec")
        status, _, err = self.run_with_probe(pkg, probe)
        self.assertEqual(status, 101)
        self.assertIn("help: `dbl-returns` closes by unfolding `beta_spec`", err)
        real_theorem_calls = [c for c, _ in probe.calls if c[1] == "theorem" and "--tests" not in c
                              and "_unfold" not in Path(c[c.index("--output") + 1]).parts]
        probe_theorem_calls = [c for c, _ in probe.calls if c[1] == "theorem"
                               and "_unfold" in Path(c[c.index("--output") + 1]).parts]
        self.assertTrue(real_theorem_calls and "--then-typing" in real_theorem_calls[0])
        self.assertTrue(probe_theorem_calls and all("--then-typing" not in c for c in probe_theorem_calls))

    def test_time_budget_stops_unfolding_and_reports_untried_goals(self):
        pkg = self.make_demo()
        clock = [0.0]

        class SlowProbe(ProbeExec):
            def __call__(self, command, cwd, env, what):
                res = super().__call__(command, cwd, env, what)
                if command[1] == "theorem" and "_unfold" in Path(command[command.index("--output") + 1]).parts:
                    clock[0] += 25.0
                return res

        probe = SlowProbe(OPEN_TWO, accept_spec="nonexistent_spec")
        with mock.patch.object(cargo_rattle.time, "monotonic", side_effect=lambda: clock[0]):
            status, _, err = self.run_with_probe(pkg, probe)
        self.assertEqual(status, 101)
        self.assertEqual(len(probe.probes), 1)
        self.assertIn("stopped trying unfoldings after 20s (2 open goals not tried; use --unfold-seconds to raise)", err)

        # --unfold-seconds 0 disables the search cleanly.
        probe2 = ProbeExec(OPEN_SINGLE, accept_spec="beta_spec")
        status2, _, err2 = self.run_with_probe(pkg, probe2, "--unfold-seconds", "0")
        self.assertEqual(status2, 101)
        self.assertEqual(probe2.probes, [])
        self.assertNotIn("closes by unfolding", err2)


class Controls(ProveBase):
    """Planted-fault controls proving the tests above catch broken guards."""

    def test_without_the_error_block_guard_a_syntax_error_would_be_reported_as_closed(self):
        err = "error: unknown identifier `oops`\n --> proofs/Lib.antt:2:1\n\n" + ONLY_OTHER
        self.assertFalse(cargo_rattle._unfold_closed(1, "", err, "dbl", "returns"))
        # Planted fault: skipping non-goal error blocks (`continue` instead of `return False`)
        # leaves `saw_goal_block = True` and `("dbl", "returns") not in remaining`.
        blocks, _ = cargo_rattle._blocks_of(err)
        saw_goal_block = False
        remaining = set()
        for lines in blocks:
            b = cargo_rattle._parse_block(lines)
            h = cargo_rattle._GOALS_HEAD.match(b["message"])
            if not h:
                continue  # the planted fault
            saw_goal_block = True
            for g in cargo_rattle._parse_goals(b["body"], h.group(1)):
                remaining.add((h.group(1), g["name"]))
        self.assertTrue(saw_goal_block and ("dbl", "returns") not in remaining)

    def test_without_the_local_prefix_filter_known_args_would_pollute_ranking(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f = write(root / "specs/Lib.antt", SPECS_MULTI)
            specs = cargo_rattle._unfold_specs("demo", root, [f])
            goal = "known.args.alpha_spec < 100 ∧ result ≡ specs.delta_spec x"
            # Real implementation ignores `known.args.alpha_spec` and puts `delta_spec` first.
            ranked = cargo_rattle._unfold_rank(specs, goal, limit=1)
            self.assertEqual(ranked[0]["name"], "delta_spec")
            # Planted fault: disabling `_UNFOLD_LOCAL_PREFIXES` lets `alpha_spec` leak into symbols.
            with mock.patch.object(cargo_rattle, "_UNFOLD_LOCAL_PREFIXES", ()):
                self.assertIn("alpha_spec", cargo_rattle._unfold_symbols(goal))


@REAL
class RealUnfold(unittest.TestCase):
    """Real compiler check: an open goal on an `unfoldable pub` spec gets a verified unfolding hint,
    `prove` still refuses and touches nothing, and pasting the hint makes `prove` succeed."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.work = Path(self.dir.name)

    def test_real_compiler_suggests_working_unfolding_and_leaves_files_untouched(self):
        pkg = self.work / "demo"
        write(pkg / "Rattle.json", json.dumps({
            "name": "demo", "version": "0.1.0",
            "crates": {"demo": {"path": ".", "deps": ["std"]}},
        }))
        write(pkg / "specs/Lib.antt", (
            "from Prim.Native.Nat use ℕ, ◌+◌\n\n"
            "unfoldable pub double_spec : ℕ → ℕ\n"
            "double_spec x = x + x\n\n"
            "unfoldable pub triple_spec : ℕ → ℕ\n"
            "triple_spec x = x + x + x\n"
        ))
        write(pkg / "src/main.rt", (
            '#![targets("x86_64-linux")]\n\n'
            "#[total]\n"
            "pub fn dbl(x: u32) -> u32\n"
            "    requires { x < 1000 }\n"
            "    ensures { result ≡ specs.double_spec x }\n"
            "{\n"
            "    x + x\n"
            "}\n\n"
            "#[unconfined]\n"
            "fn main() {}\n"
        ))
        write(pkg / "proofs/Lib.antt", "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n")
        before = snapshot_tree(pkg)
        with _cwd(pkg):
            status, out, err = run_cargo_rattle("prove", "--compiler", os.environ["RATTLE_COMPILER"])
        self.assertEqual(status, 101, err)
        self.assertNotIn("Proved", err)
        self.assertIn("help: `dbl-returns` closes by unfolding `double_spec`", err)
        self.assertEqual(snapshot_tree(pkg), before)

        # Extract the exact suggested pasteable lines and append them to proofs/Lib.antt -> must prove!
        lines = err.splitlines()
        idx = next(i for i, ln in enumerate(lines) if "closes by unfolding `double_spec`" in ln)
        paste = []
        for ln in lines[idx + 1:]:
            if ln.startswith("  "):
                paste.append(ln[2:])
            else:
                break
        self.assertTrue(paste)
        lib = pkg / "proofs/Lib.antt"
        lib.write_text(lib.read_text(encoding="utf-8") + "\n" + "\n".join(paste) + "\n", encoding="utf-8")
        with _cwd(pkg):
            status2, out2, err2 = run_cargo_rattle("prove", "--compiler", os.environ["RATTLE_COMPILER"])
        self.assertEqual(status2, 0, err2)
        self.assertIn("Proved `demo`", err2)


if __name__ == "__main__":
    unittest.main()

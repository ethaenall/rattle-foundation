# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `prove`: the steps that it runs, in what order and with which arguments, and above all
when it refuses. The compiler is a stand-in (`_prove_exec`, the one place where `prove` starts it),
so no proof kit of a real compiler is needed. A last layer runs the real compiler, and only when
$RATTLE_COMPILER names a compiler package that has a `prove/` folder.

The rule that these tests keep: a missing or changed file of the kit, a step that fails, and a step
that leaves no output are each a refusal, and the word `Proved` is printed only after every step
has run. `Controls` plants each fault in the check itself and shows that its test would then fail.

Run: python3 -m unittest discover -s tests -v
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_build import Base, make_compiler, write
from test_cargo_rattle import _cwd, cargo_rattle, run_cargo_rattle

LIBRARY = ["core", "os", "access", "global", "alloc", "heap", "std"]
LIB_DEPS = {"core": [], "os": ["core"], "global": ["core"], "access": ["core", "os"],
            "alloc": ["core", "global"], "heap": ["core", "access", "os"],
            "std": ["core", "access", "alloc", "global", "heap", "os"]}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_kit(compiler):
    """prove/ beside the stand-in compiler: the files that a kit has, each as KIT.json lists it."""
    kit = Path(compiler) / "prove"
    recipe = []
    for name in LIBRARY:
        args = ["interface", "--crate-name", name]
        for dep in LIB_DEPS[name]:
            args += ["--interface", "bazel-out/k8-fastbuild/bin/library/%s/%s.rti" % (dep, dep)]
        recipe.append({"label": "//library/%s:%s" % (name, name), "mnemonic": "RattleInterface",
                       "args": args, "copy_from": None, "writes": []})
    for label, hashes in (("//bazel:checked_logic", "logic.hashes"), ("//bazel:checked_linux_logic", "linux_logic.hashes")):
        logic = ["logic", "--logic-hashes", hashes, "--logic", "std=antt/lib/src", "--logic", "native=antt/lib/native/src"]
        if "linux" in label:
            logic += ["--logic", "RattleLinuxHost=logic/linux/host/src"]
        recipe.append({"label": label, "mnemonic": "RattleLogic", "args": logic, "copy_from": None, "writes": []})
    write(kit / "recipe.json", json.dumps(recipe))
    write(kit / "logic.hashes", "std x\n")
    write(kit / "linux_logic.hashes", "std x\n")
    write(kit / "source/antt/lib/src/Lib.antt", "-- logic\n")
    write(kit / "source/antt/lib/native/src/Lib.antt", "-- native\n")
    write(kit / "source/logic/linux/host/src/Lib.antt", "-- host\n")
    write(kit / "prebuilt/checked_logic/libraries", "x")
    write(kit / "prebuilt/checked_linux_logic/libraries", "x")
    for name in LIBRARY:
        for ext in ("rti", "rtc", "rtb", "contracts", "contracts.below", "contracts.layouts",
                    "contracts.records", "theorem", "typing"):
            write(kit / "prebuilt/library" / name / ("%s.%s" % (name, ext)), "%s %s" % (name, ext))
    seal(compiler)
    return kit


def seal(compiler):
    """Writes KIT.json for what prove/ holds now, for the stand-in compiler."""
    kit = Path(compiler) / "prove"
    files = {}
    for base, _, names in os.walk(kit):
        for n in names:
            p = Path(base) / n
            rel = p.relative_to(kit).as_posix()
            if rel != "KIT.json":
                files[rel] = [p.stat().st_size, sha(p.read_bytes())]
    exe = Path(compiler) / cargo_rattle.compiler_names()[0]
    data = {"format": 1, "compiler_sha256": sha(exe.read_bytes()), "library": LIBRARY, "files": files}
    write(kit / "KIT.json", json.dumps(data))


class Exec:
    """The stand-in for `_prove_exec`: records each command and writes what that step writes."""

    def __init__(self):
        self.calls = []
        self.fail_on = None  # a step name, like `theorem`
        self.fail_status = 1  # how a failing step ends
        self.fail_at = None  # the number of the call that fails
        self.silent_on = None  # a step that ends with status 0 and writes nothing
        self.say_on = None  # (step, text): a step that says this on stderr and succeeds
        self.envs = []  # the environment of each step
        self.after = None  # called with the number of the call, once the call has been recorded

    def __call__(self, command, cwd, env, what):
        self.calls.append((list(command), Path(cwd)))
        self.envs.append(dict(env))
        if self.after:
            self.after(len(self.calls))
        step = command[1]
        if self.say_on and step == self.say_on[0]:
            return 0, "", self.say_on[1]
        if step == self.fail_on or self.fail_at == len(self.calls):
            return self.fail_status, "", "error: `small` has goals that its tactic doesn't prove\n"
        if step == self.silent_on:
            return 0, "", ""
        for flag in ("--output", "--codegen-output", "--export-output"):
            if flag in command:
                path = Path(command[command.index(flag) + 1])
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"out")
                if step == "contracts" and flag == "--output":
                    for suffix in (".below", ".layouts", ".records"):
                        Path(str(path) + suffix).write_bytes(b"out")
        return 0, "", ""

    def steps(self):
        return [c[1] for c, _ in self.calls]

    def words(self, i, flag):
        c = self.calls[i][0]
        return [c[j + 1] for j, w in enumerate(c) if w == flag]


class ProveBase(Base):
    def setUp(self):
        super().setUp()
        self.kit = make_kit(self.compiler)
        self.exec = Exec()
        patcher = mock.patch.object(cargo_rattle, "_prove_exec", self.exec)
        patcher.start()
        self.addCleanup(patcher.stop)

    def package(self, folder, crates, name="app"):
        """A package: `crates` is {name: (kind, deps, {file: text})}."""
        folder = Path(folder)
        entries = {}
        for crate, (kind, deps, files) in crates.items():
            entries[crate] = {"path": "crates/" + crate, "deps": deps}
            root = "main.rt" if kind == "bin" else "lib.rt"
            write(folder / "crates" / crate / "src" / root, "fn f() {}\n")
            for rel, text in files.items():
                write(folder / "crates" / crate / rel, text)
        write(folder / "Rattle.json", json.dumps({"name": name, "version": "0.1.0", "crates": entries}))
        return folder

    def prove(self, folder, *extra):
        return self.run_in(folder, "prove", "--compiler", str(self.compiler), *extra)


class Steps(ProveBase):
    def test_step_limit_reaches_proof_steps(self):
        pkg = self.package(self.work / "p", {
            "sift": ("lib", ["std"], {}),
            "app": ("bin", ["sift"], {}),
        })
        status, _, err = self.prove(pkg, "--step-limit", "80000000")
        self.assertEqual(status, 0, err)
        bounded = {"contracts", "theorem", "typing", "verdict"}
        self.assertTrue(bounded.issubset(self.exec.steps()))
        for index, step in enumerate(self.exec.steps()):
            self.assertEqual(self.exec.words(index, "--step-limit"),
                             ["80000000"] if step in bounded else [])

    def test_step_limit_rejects_nonpositive_and_overflowing_values(self):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], {})})
        for value in ("0", "-1", str(2**64)):
            with self.subTest(value=value):
                status, _, err = self.prove(pkg, "--step-limit", value)
                self.assertNotEqual(status, 0)
                self.assertIn("--step-limit must be a positive number below 2^64", err)
        self.assertEqual(self.exec.steps(), [])

    def test_a_library_runs_the_steps_of_the_rules_in_order(self):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], {
            "specs/Lib.antt": "-- s\n", "proofs/Lib.antt": "-- p\n", "proofs/Invariants.antt": "-- i\n"})})
        status, out, err = self.prove(pkg)
        self.assertEqual(status, 0, err)
        self.assertEqual(self.exec.steps(), ["interface", "theorem", "contracts", "theorem", "typing"])
        self.assertIn("Proved `sift`", err)
        # the tests' theorem has the proofs, the specs and --tests; the crate's own has --contracts of its own
        tests = self.exec.calls[1][0]
        self.assertIn("--tests", tests)
        self.assertEqual(self.exec.words(1, "--spec")[0].split("=")[0], "Lib.antt")
        self.assertEqual([w.split("=")[0] for w in self.exec.words(1, "--antt")], ["Invariants.antt", "Lib.antt"])
        self.assertEqual(self.exec.words(2, "--library-crates"), [",".join(LIBRARY)])
        contracts = [Path(c).name for c in self.exec.words(2, "--contracts")]
        self.assertEqual(contracts, ["%s.contracts" % n for n in LIBRARY])
        own = [Path(c).name for c in self.exec.words(3, "--contracts")]
        self.assertEqual(own[-1], "sift.contracts")
        typing = [Path(c).name for c in self.exec.words(4, "--contracts")]
        self.assertEqual(typing, ["%s.contracts" % n for n in LIBRARY])
        self.assertIn("--untracked", self.exec.calls[3][0])
        self.assertIn("--then-typing", self.exec.calls[3][0])

    def test_every_step_gets_the_logic_of_the_kit_and_a_checked_logic(self):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], {})})
        self.assertEqual(self.prove(pkg)[0], 0)
        for i in (1, 2, 3, 4):
            self.assertEqual(Path(self.exec.words(i, "--logic-hashes")[0]).name, "logic.hashes")
            self.assertEqual(Path(self.exec.words(i, "--checked-logic")[0]).name, "checked_logic")
            logic = self.exec.words(i, "--logic")
            self.assertTrue(all(str(self.kit / "source") in w for w in logic), logic)

    def test_a_crate_that_names_another_gets_its_contracts_and_comes_after_it(self):
        pkg = self.package(self.work / "p", {
            "app_b": ("lib", ["std", "app_a"], {}), "app_a": ("lib", ["std"], {})})
        self.assertEqual(self.prove(pkg)[0], 0)
        names = [Path(c[c.index("--output") + 1]).name for c, _ in self.exec.calls if c[1] == "interface"]
        self.assertEqual(names, ["app_a.rti", "app_b.rti"])
        b_contracts = [c for c, _ in self.exec.calls if c[1] == "contracts" and "app_b" in c]
        self.assertIn("app_a.contracts", [Path(w).name for w in b_contracts[0]])
        typing = [c for c, _ in self.exec.calls if c[1] == "typing" and "app_b" in c][0]
        order = [Path(w).name for w in typing if w.endswith(".contracts")]
        self.assertEqual(order, ["%s.contracts" % n for n in LIBRARY] + ["app_a.contracts"])

    def test_a_program_gets_a_verdict_over_the_theorems_in_postorder(self):
        pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        status, out, err = self.prove(pkg)
        self.assertEqual(status, 0, err)
        self.assertEqual(self.exec.steps(), ["interface", "bodies", "theorem", "theorem", "verdict"])
        verdict = self.exec.calls[-1][0]
        self.assertEqual(Path(self.exec.words(4, "--logic-hashes")[0]).name, "linux_logic.hashes")
        theorems = [Path(w).name for w in verdict if w.endswith(".theorem")]
        self.assertEqual(theorems, ["%s.theorem" % n for n in LIBRARY] + ["app.theorem"])
        self.assertEqual(len(self.exec.words(4, "--bodies")), len(LIBRARY) + 1)
        self.assertTrue((pkg / "target" / "prove" / "bin" / "app").is_file())


class ConstantsOfDependencies(ProveBase):
    """A constant of a type that a crate below describes (`str`, `Option`) needs the codegen interface of
    that crate in every step that runs the crate's constants: the contracts and the theorems, as in the
    Bazel rules with `const_eval = True`. The steps that only check types and logic take none."""

    def interfaces(self, i):
        return [Path(w).name for w in self.exec.words(i, "--codegen-interface")]

    def test_the_theorems_and_the_contracts_get_the_codegen_interfaces_of_the_kit_and_of_the_package(self):
        pkg = self.package(self.work / "p", {
            "app_a": ("lib", ["std"], {}), "app_b": ("lib", ["std", "app_a"], {})})
        self.assertEqual(self.prove(pkg)[0], 0)
        wanted = ["%s.rtc" % n for n in ["core", "std", "alloc", "app_a"]]
        seen = 0
        for i, (command, _) in enumerate(self.exec.calls):
            step = command[1]
            if "app_b" not in command or step not in ("interface", "theorem", "contracts", "typing", "verdict"):
                continue
            if step in ("typing", "verdict"):
                self.assertEqual(self.interfaces(i), [], step)
                continue
            self.assertEqual(self.interfaces(i), wanted, step)
            interfaces = [Path(w).name for w in self.exec.words(i, "--interface")]
            self.assertEqual(interfaces, [n[:-1] + "i" for n in wanted], step)  # one for each --interface
            seen += 1
        self.assertEqual(seen, 4)  # interface, the tests' theorem, contracts, theorem

    def test_a_program_gets_them_in_both_of_its_theorems_and_in_its_bodies(self):
        pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        self.assertEqual(self.prove(pkg)[0], 0)
        for i, (command, _) in enumerate(self.exec.calls):
            if command[1] in ("bodies", "theorem"):
                self.assertEqual(self.interfaces(i), ["core.rtc", "std.rtc"], command[1])

    def test_the_files_are_those_of_the_kit_whose_hashes_were_checked(self):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], {})})
        self.assertEqual(self.prove(pkg)[0], 0)
        for path in self.exec.words(1, "--codegen-interface"):
            self.assertTrue(Path(path).is_relative_to(self.kit / "prebuilt" / "library"), path)

    def test_a_kit_without_the_codegen_interface_of_a_crate_is_refused(self):
        (self.kit / "prebuilt/library/core/core.rtc").unlink()
        got, out, err = self.prove(self.package(self.work / "p", {"sift": ("lib", ["std"], {})}))
        self.assertNotEqual(got, 0)
        self.assertNotIn("Proved", err)


class LibraryAndProgram(ProveBase):
    """A crate with src/lib.rt and src/main.rt, as in Cargo: the library is the crate, and the program is
    the crate `NAME_main` above it. The specs and proofs of the folder are the library's."""

    def both(self, files=None, extra=None):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], files or {
            "specs/Lib.antt": "-- the spec\n", "proofs/Lib.antt": "-- the proof\n"})})
        write(pkg / "crates/sift/src/main.rt", "fn main() {}\n")
        return pkg

    def test_both_are_proved_the_library_first(self):
        pkg = self.both()
        status, out, err = self.prove(pkg)
        self.assertEqual(status, 0, err)
        self.assertIn("Proved `sift`, `sift_main`", err)
        names = [Path(c[c.index("--output") + 1]).name for c, _ in self.exec.calls if c[1] == "interface"]
        self.assertEqual(names, ["sift.rti", "sift_main.rti"])
        self.assertTrue((pkg / "target/prove/bin/sift_main").is_file())

    def test_the_program_names_the_library_and_has_none_of_its_specs_and_proofs(self):
        pkg = self.both()
        self.assertEqual(self.prove(pkg)[0], 0)
        program = [i for i, (c, _) in enumerate(self.exec.calls) if "sift_main" in c and c[1] == "theorem"]
        self.assertTrue(program)
        for i in program:
            self.assertIn("sift.rtc", [Path(w).name for w in self.exec.words(i, "--codegen-interface")])
            self.assertEqual(self.exec.words(i, "--spec"), [])
            # only the default tactic: no file of the library's proofs/
            self.assertEqual([w.split("=")[0] for w in self.exec.words(i, "--antt")], ["Lib.antt"])
            file = [w for w in self.exec.words(i, "--antt")][0].partition("=")[2]
            self.assertEqual((self.work / "p" / file).read_text().strip() if not Path(file).is_absolute()
                             else Path(file).read_text().strip(), cargo_rattle.DEFAULT_TACTIC)
        # the library keeps its own
        lib = [i for i, (c, _) in enumerate(self.exec.calls) if c[1] == "theorem" and "sift" in c and "sift_main" not in c]
        self.assertTrue(any(self.exec.words(i, "--spec") for i in lib))

    def test_the_program_does_not_need_the_library_to_name_its_folder_twice(self):
        # the verdict of the program reads the library's theorem and the program's own
        self.assertEqual(self.prove(self.both())[0], 0)
        verdict = [c for c, _ in self.exec.calls if c[1] == "verdict"][0]
        self.assertEqual([Path(w).name for w in verdict if w.endswith(".theorem") or w.endswith(".typing")][-2:],
                         ["sift.typing", "sift_main.theorem"])

    def test_a_program_that_fails_says_what_to_do_and_a_library_that_fails_does_not(self):
        pkg = self.both()
        real = self.exec.__call__

        def fail_program(command, cwd, env, what):
            if command[1] == "theorem" and "sift_main" in command:
                return 1, "", "error: `specs.in_array` has no name here\n"
            return real(command, cwd, env, what)
        with mock.patch.object(cargo_rattle, "_prove_exec", fail_program):
            got, out, err = self.prove(pkg)
        self.assertEqual(got, 101)
        self.assertIn("`sift_main` is the program of the package's library `sift`", err)
        self.assertIn("give the program a crate of its own in Rattle.json", err)
        self.assertNotIn("Proved", err)
        self.exec.fail_on = "contracts"
        got, out, err = self.prove(self.both())
        self.assertEqual(got, 101)
        self.assertNotIn("is the program of the package's library", err)

    def test_the_programs_copy_has_the_default_tactic_and_what_it_read_is_watched(self):
        # (found when a merge put the lines of `snapshot` in the wrong place: nothing failed but the file)
        pkg = self.both()
        self.assertEqual(self.prove(pkg)[0], 0)
        copy = pkg / "target/prove/in/sift_main"
        self.assertEqual((copy / "proofs/Lib.antt").read_text().strip(), cargo_rattle.DEFAULT_TACTIC)
        self.assertEqual(sorted(p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file()),
                         ["proofs/Lib.antt", "src/lib.rt", "src/main.rt"])
        # the library's copy has its own proofs, and not the generated line
        self.assertEqual((pkg / "target/prove/in/sift/proofs/Lib.antt").read_text(), "-- the proof\n")

    def test_a_change_of_main_while_the_proof_runs_is_refused(self):
        pkg = self.both()
        main = pkg / "crates/sift/src/main.rt"
        self.exec.after = lambda number: main.write_text("fn main() { let _x = 1; }\n") if number == 1 else None
        got, out, err = self.prove(pkg)
        self.assertNotEqual(got, 0)
        self.assertIn("changed while the proof ran", err)
        self.assertNotIn("Proved", err)

    def test_a_crate_that_is_already_called_like_the_program_is_refused(self):
        pkg = self.both()
        data = json.loads((pkg / "Rattle.json").read_text())
        data["crates"]["sift_main"] = {"path": "crates/sift_main", "deps": ["std"]}
        write(pkg / "crates/sift_main/src/lib.rt", "pub fn f() {}\n")
        (pkg / "Rattle.json").write_text(json.dumps(data))
        got, out, err = self.prove(pkg)
        self.assertEqual(got, 1)
        self.assertIn("the crate `sift_main`, and a crate of that name exists", err)

    def test_the_settings_of_the_entry_belong_to_the_library_and_the_program_takes_only_the_time_ones(self):
        pkg = self.both()
        data = json.loads((pkg / "Rattle.json").read_text())
        data["crates"]["sift"].update(large=True, threads=2, axioms=["Prim.Axiom.lem"])
        (pkg / "Rattle.json").write_text(json.dumps(data))
        self.prove_refused = Refusals.prove_refused.__get__(self)
        got, out, err = self.prove(pkg)
        self.assertEqual(got, 1)  # `axioms` is refused for the library, and is not handed to the program
        self.assertIn("sets `axioms`", err)
        self.assertIn("`sift`", err.split("sets `axioms`")[0][-40:])


class Refusals(ProveBase):
    def prove_refused(self, pkg, text, status=1):
        got, out, err = self.prove(pkg)
        self.assertEqual(got, status, err)
        self.assertIn(text, err)
        self.assertNotIn("Proved", err)
        return err

    def lib(self, **settings):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], {})})
        if settings:
            data = json.loads((pkg / "Rattle.json").read_text())
            data["crates"]["sift"].update(settings)
            (pkg / "Rattle.json").write_text(json.dumps(data))
        return pkg

    def test_a_compiler_package_with_no_kit_cannot_prove(self):
        (self.kit / "KIT.json").unlink()
        self.prove_refused(self.lib(), "no proof kit")
        self.assertEqual(self.exec.calls, [])

    def test_the_message_for_a_missing_kit_names_the_package_that_brings_it(self):
        (self.kit / "KIT.json").unlink()
        text = self.prove_refused(self.lib(), "no proof kit")
        for words in ("`rattle-x86_64-linux.tar.xz`", "of a release", "`prove/`", "use the `cargo-rattle` and the `rattle` of that package"):
            self.assertIn(words, text)

    def test_a_file_that_differs_from_the_kit_is_refused(self):
        (self.kit / "prebuilt/library/core/core.contracts").write_bytes(b"changed")
        self.prove_refused(self.lib(), "core.contracts has another size")
        self.assertEqual(self.exec.calls, [])

    def test_a_file_with_the_same_size_and_other_bytes_is_refused(self):
        file = self.kit / "prebuilt/library/std/std.theorem"
        size = file.stat().st_size
        file.write_bytes(b"x" * size)
        self.prove_refused(self.lib(), "std.theorem differs from the proof kit's hash")
        self.assertEqual(self.exec.calls, [])

    def test_a_missing_file_is_refused(self):
        (self.kit / "prebuilt/library/heap/heap.typing").unlink()
        self.prove_refused(self.lib(), "heap.typing is missing")

    def test_a_file_that_the_kit_does_not_list_is_refused(self):
        write(self.kit / "source/antt/lib/src/Extra.antt", "-- planted\n")
        self.prove_refused(self.lib(), "does not list")

    def test_a_compiler_of_the_same_size_and_time_but_other_bytes_is_refused(self):
        exe = self.compiler / cargo_rattle.compiler_names()[0]
        was = exe.stat()
        text = exe.read_bytes()
        exe.write_bytes(bytes(reversed(text)) if text != bytes(reversed(text)) else b"x" * len(text))
        os.utime(exe, ns=(was.st_atime_ns, was.st_mtime_ns))
        self.assertEqual((exe.stat().st_size, exe.stat().st_mtime_ns), (was.st_size, was.st_mtime_ns))
        self.prove_refused(self.lib(), "for another compiler")

    def test_a_kit_of_another_compiler_is_refused(self):
        (self.compiler / cargo_rattle.compiler_names()[0]).write_bytes(b"another compiler")
        self.prove_refused(self.lib(), "for another compiler")

    def test_a_failing_step_stops_the_proof_and_says_nothing_of_proved(self):
        self.exec.fail_on = "contracts"
        err = self.prove_refused(self.lib(), "nothing is proved", status=101)
        self.assertIn("has goals that its tactic doesn't prove", err)
        self.assertEqual(self.exec.steps(), ["interface", "theorem", "contracts"])

    def test_a_step_that_crashes_is_no_refusal_and_has_a_status_of_its_own(self):
        for status, word, code in ((-11, "crashed", 102), (132, "crashed", 102), (137, "crashed", 102),
                                   (3, "limits", 3), (4, "changed while it ran", 4)):
            self.exec.fail_status = status
            self.exec.fail_on = "contracts"
            err = self.prove_refused(self.lib(), word, status=code)
            self.assertNotIn("the contracts of `sift` failed", err)
            self.assertNotIn("Proved", err)

    def test_the_theorem_of_the_tests_counts(self):
        self.exec.fail_at = 2
        self.prove_refused(self.lib(), "theorem of the tests of `sift` failed", status=101)

    def test_a_step_with_status_0_and_no_output_is_not_a_yes(self):
        self.exec.silent_on = "typing"
        self.prove_refused(self.lib(), "made no sift.typing", status=101)

    def test_a_setting_that_prove_does_not_know_is_refused_before_any_step(self):
        for key, value in (("unproved", ["m"]), ("axioms", ["Prim.Axiom.lem"]), ("sliced", True),
                           ("test_deps", []), ("unproved_tests", [])):
            with self.subTest(key):
                self.exec.calls.clear()
                self.prove_refused(self.lib(**{key: value}), "does not support yet")
                self.assertEqual(self.exec.calls, [])

    def test_const_eval_is_taken_as_a_boolean_and_nothing_else(self):
        for value in (True, False):
            with self.subTest(value):
                self.assertEqual(self.prove(self.lib(const_eval=value))[0], 0)
        for value in ("yes", 1, None):
            with self.subTest(value):
                self.prove_refused(self.lib(const_eval=value), "has to be a boolean")

    def test_a_constant_that_nothing_describes_says_what_to_do_in_the_words_of_cargo_rattle(self):
        self.exec.fail_on = "theorem"
        self.exec.say_on = None
        text = ("error: the codegen interfaces don't describe `core::str::RefStr`, so one is out of date, "
                "or a constant needs it and the crate's rule lacks `const_eval = True`\n")
        real = self.exec.__call__

        def say(command, cwd, env, what):
            if command[1] == "theorem":
                return 1, "", text
            return real(command, cwd, env, what)
        with mock.patch.object(cargo_rattle, "_prove_exec", say):
            err = self.prove_refused(self.lib(), "nothing is proved", status=101)
        self.assertIn("`core::str::RefStr` is in none of them", err)
        self.assertIn("`deps` of this crate in Rattle.json", err)

    def test_settings_that_change_only_time_are_allowed(self):
        self.assertEqual(self.prove(self.lib(large=True, threads=4, proof_megabytes=9000))[0], 0)

    def test_a_crate_that_needs_a_library_crate_the_kit_lacks_is_refused(self):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std", "arena"], {})})
        # `arena` is neither a crate of the package nor of the kit
        got, out, err = self.prove(pkg)
        self.assertNotEqual(got, 0)
        self.assertNotIn("Proved", err)

    def test_a_link_in_a_crate_is_refused(self):
        pkg = self.lib()
        link = pkg / "crates/sift/proofs"
        link.mkdir(parents=True)
        try:
            os.symlink(pkg / "Rattle.json", link / "Lib.antt")
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("no symbolic links here")
        self.prove_refused(pkg, "symbolic link")

    def test_a_file_that_is_not_antt_in_proofs_is_refused(self):
        pkg = self.lib()
        write(pkg / "crates/sift/proofs/notes.txt", "x")
        self.prove_refused(pkg, "may have only .antt files")

    def test_windows_has_nothing_to_prove_with(self):
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", True):
            got, out, err = self.run_in(self.lib(), "prove", "--compiler", str(self.compiler))
        self.assertNotEqual(got, 0)
        self.assertNotIn("Proved", err)

    def test_on_windows_prove_asks_for_no_package_and_no_compiler_first(self):
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", True), \
             mock.patch.object(cargo_rattle, "locate_compiler", return_value=None):
            got, out, err = self.run_in(self.work, "prove")
        self.assertNotEqual(got, 0)
        self.assertIn("`prove` is for Linux only", err)

    def test_check_kit_alone_says_only_that_the_files_are_whole(self):
        got, out, err = self.run_in(self.work, "prove", "--check-kit", "--compiler", str(self.compiler))
        self.assertEqual(got, 0, err)
        self.assertIn("Checked", err)
        self.assertNotIn("Proved", err)


class Hardening(ProveBase):
    """What the Bazel rules refuse or isolate, and `prove` has to as well (found by an attack on it)."""

    prove_refused = Refusals.prove_refused
    lib = Refusals.lib

    def two_files(self):
        return self.package(self.work / "p", {"sift": ("lib", ["std"], {
            "specs/Lib.antt": "-- the spec\n", "proofs/Lib.antt": "-- the proof\n"})})

    def read_by_steps(self):
        """The text of every file that a step names, by its path, when that step runs."""
        seen = []

        def look(number):
            command = self.exec.calls[-1][0]
            names = [w.partition("=")[2] for w in command if w.partition("=")[2] and w[:1] != "-"
                     and w.partition("=")[0].endswith(".antt")]
            if command[1] in ("interface", "bodies") or command[-1].endswith(".rt"):
                names.append(command[-1])
            cwd = self.exec.calls[-1][1]
            seen.append([(n, (cwd / n).read_text() if (cwd / n).is_file() else None) for n in names])
        return seen, look

    def test_a_file_that_changes_while_the_steps_run_is_not_what_they_read_and_there_is_no_yes(self):
        pkg = self.two_files()
        crate = pkg / "crates" / "sift"
        seen, look = self.read_by_steps()

        def after(number):
            if number == 1:  # the interface has been made: now someone saves the files
                (crate / "src" / "lib.rt").write_text("fn f() { changed }\n")
                (crate / "proofs" / "Lib.antt").write_text("-- changed\n")
                (crate / "specs" / "Lib.antt").write_text("-- changed\n")
            look(number)
        self.exec.after = after
        status, _, err = self.prove(pkg)
        self.assertNotEqual(status, 0)
        self.assertIn("changed while the proof ran", err)
        self.assertNotIn("Proved", err)
        texts = {text for step in seen for _, text in step}
        self.assertNotIn("-- changed\n", texts)
        self.assertNotIn("fn f() { changed }\n", texts)
        self.assertIn("-- the proof\n", texts)
        # and the steps read copies, not the crate's own files
        for step in seen:
            for name, _ in step:
                self.assertIn("target/prove/in/sift/", name.replace(os.sep, "/"))

    def test_only_what_rattle_library_names_is_copied(self):
        pkg = self.two_files()
        write(pkg / "crates/sift/extra.rt", "fn g() {}\n")
        write(pkg / "crates/sift/notes.antt", "-- x\n")
        write(pkg / "crates/sift/src/data.txt", "text that a `crates.bzl` package would not have\n")
        self.assertEqual(self.prove(pkg)[0], 0)
        copied = {p.relative_to(pkg / "target/prove/in/sift").as_posix()
                  for p in (pkg / "target/prove/in/sift").rglob("*") if p.is_file()}
        self.assertEqual(copied, {"src/lib.rt", "specs/Lib.antt", "proofs/Lib.antt"})

    def test_a_file_for_bazel_is_refused(self):
        for name in ("src/BUILD.bazel", "src/build", "specs/MODULE.bazel", "proofs/x.bzl", "src/sub/WORKSPACE"):
            with self.subTest(name):
                pkg = self.two_files()
                write(pkg / "crates/sift" / name, "x\n")
                self.prove_refused(pkg, "is a file for Bazel")
                self.exec.calls.clear()

    def test_the_specs_and_lemmas_come_in_the_order_of_one_glob(self):
        pkg = self.two_files()
        write(pkg / "crates/sift/lemmas/Z.antt", "-- lemma\n")
        write(pkg / "crates/sift/specs/A.antt", "-- spec\n")
        self.assertEqual(self.prove(pkg)[0], 0)
        names = [w.split("=")[0] for w in self.exec.words(1, "--spec")]
        self.assertEqual(names, ["Lemmas/Z.antt", "A.antt", "Lib.antt"])  # lemmas/ sorts before specs/

    def test_a_folder_that_is_a_link_is_refused(self):
        pkg = self.two_files()
        real = pkg / "crates" / "sift" / "specs_real"
        (pkg / "crates/sift/specs").rename(real)
        try:
            os.symlink(real, pkg / "crates/sift/specs", target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("no symbolic links here")
        self.prove_refused(pkg, "symbolic link")
        self.assertEqual(self.exec.calls, [])

    def test_a_crate_folder_that_is_a_link_is_refused(self):
        pkg = self.two_files()
        (pkg / "crates/sift").rename(pkg / "real_sift")
        try:
            os.symlink(pkg / "real_sift", pkg / "crates/sift", target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("no symbolic links here")
        self.prove_refused(pkg, "symbolic link")

    def test_a_crate_with_the_name_of_a_library_crate_is_refused(self):
        for name in LIBRARY:
            with self.subTest(name):
                self.exec.calls.clear()
                pkg = self.package(self.work / ("p_" + name), {name: ("lib", [], {})})
                self.prove_refused(pkg, "name of a crate of the standard library")
                self.assertEqual(self.exec.calls, [])

    def test_a_crate_with_a_root_in_both_languages_is_refused(self):
        pkg = self.two_files()
        write(pkg / "crates/sift/src/lib.rs", "fn other() {}\n")
        self.prove_refused(pkg, "both src/lib.rt and src/lib.rs")
        self.assertEqual(self.exec.calls, [])

    def test_a_dependency_named_twice_is_refused(self):
        pkg = self.package(self.work / "p", {"a": ("lib", ["std"], {}), "b": ("lib", ["std", "a", "a"], {})})
        self.prove_refused(pkg, "names a crate twice")

    def test_a_setting_of_the_wrong_type_is_refused(self):
        for key, value in (("large", "yes"), ("large", 1), ("threads", "4"), ("threads", 0),
                           ("threads", True), ("proof_megabytes", 1 << 21), ("proof_megabytes", -1)):
            with self.subTest("%s %r" % (key, value)):
                self.exec.calls.clear()
                pkg = self.lib(**{key: value})
                self.prove_refused(pkg, "has to be a")
                self.assertEqual(self.exec.calls, [])

    def test_a_crate_name_with_a_newline_at_its_end_is_refused(self):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], {})})
        data = json.loads((pkg / "Rattle.json").read_text())
        data["crates"]["sift\n"] = data["crates"].pop("sift")
        (pkg / "Rattle.json").write_text(json.dumps(data))
        self.prove_refused(pkg, "named with lowercase letters")
        self.assertEqual(self.exec.calls, [])

    def test_a_step_gets_the_environment_of_bazel_and_nothing_of_the_callers(self):
        pkg = self.two_files()
        with mock.patch.dict(os.environ, {"ANTT_CACHE_DIR": "/poisoned", "HOME": "/home/x", "PATH": "/x",
                                          "TMPDIR": "/t", "XDG_CACHE_HOME": "/c", "LANG": "C",
                                          "RATTLE_COMPILER": "/other", "PYTHONPATH": "/p"}):
            self.assertEqual(self.prove(pkg)[0], 0)
        self.assertTrue(self.exec.envs)
        for env in self.exec.envs:
            self.assertEqual(env, {"GLIBC_TUNABLES": cargo_rattle._PROVE_TUNING})

    def test_a_step_that_says_that_it_checks_no_proof_is_no_yes(self):
        pkg = self.two_files()
        self.exec.say_on = ("theorem", "note: this build checks no proof, so nothing in it is proved.\n")
        self.prove_refused(pkg, "said that it checks no proof", status=101)

    # Windows has no `fcntl`, and `prove` takes no lock there. The test puts a stand-in for it in `sys.modules`,
    # which gets as far as `os.O_NOFOLLOW`, that Windows does not have: a fault of the test, not of `prove`.
    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "the lock is taken only where os.O_NOFOLLOW and fcntl are")
    def test_a_second_command_in_the_same_target_folder_is_refused(self):
        pkg = self.two_files()
        fake = mock.Mock()
        fake.LOCK_EX, fake.LOCK_NB = 2, 4
        fake.flock.side_effect = BlockingIOError("held")
        with mock.patch.dict("sys.modules", {"fcntl": fake}):
            self.prove_refused(pkg, "another `cargo rattle prove` is running")
        self.assertEqual(self.exec.calls, [])

    def test_the_yes_says_what_it_does_not_say(self):
        pkg = self.two_files()
        status, out, err = self.prove(pkg, "-q")
        self.assertEqual(status, 0, err)
        self.assertIn("Proved", err)  # -q hides the steps, never the yes or its note
        self.assertIn("not itself verified", err)
        self.assertIn("nothing about whether they say enough", err)
        self.assertIn("proved a library alone", err)

    def test_a_program_has_no_note_about_a_library_alone(self):
        pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        status, out, err = self.prove(pkg)
        self.assertEqual(status, 0, err)
        self.assertNotIn("library alone", err)


class LibraryAlone(ProveBase):
    """A program's verdict says nothing of a library that is not below it, so the yes names each such library."""

    def alone(self, crates, *extra):
        pkg = self.package(self.work / "p", crates)
        status, out, err = self.prove(pkg, "--message-format", "json", *extra)
        self.assertEqual(status, 0, err)
        end = json.loads(out.splitlines()[-1])
        self.assertEqual((end["reason"], end["verdict"]), ("prove-finished", "proved"))
        return end.get("alone"), err

    def test_a_library_beside_a_program_is_named(self):
        crates = {"app": ("bin", ["sift"], {}), "sift": ("lib", ["std"], {}), "grep": ("lib", ["std"], {})}
        alone, err = self.alone(crates, "-q")
        self.assertEqual(alone, ["grep"])
        self.assertIn("uses the library `grep`, which was proved alone", err)  # and not `sift`, which is below it

    def test_two_libraries_beside_a_program_are_both_named(self):
        alone, err = self.alone({"app": ("bin", ["std"], {}), "sift": ("lib", ["std"], {}), "grep": ("lib", ["std"], {})})
        self.assertEqual(alone, ["grep", "sift"])
        self.assertIn("libraries `grep`, `sift`, which were proved alone", err)

    def test_libraries_below_a_program_or_below_a_library_below_it_have_no_note(self):
        for crates in ({"app": ("bin", ["sift", "grep"], {}), "sift": ("lib", ["std"], {}), "grep": ("lib", ["std"], {})},
                       {"app": ("bin", ["top"], {}), "top": ("lib", ["mid"], {}), "mid": ("lib", ["std"], {})},
                       {"app": ("bin", ["sift"], {}), "app2": ("bin", ["sift"], {}), "sift": ("lib", ["std"], {})}):
            with self.subTest(crates=sorted(crates)):
                alone, err = self.alone(crates)
                self.assertIsNone(alone)
                self.assertNotIn("proved alone", err)
                self.work_clean()

    def test_a_library_below_only_a_library_that_is_beside_the_program_is_named_too(self):
        crates = {"app": ("bin", ["std"], {}), "top": ("lib", ["low"], {}), "low": ("lib", ["std"], {})}
        alone, _ = self.alone(crates)
        self.assertEqual(alone, ["low", "top"])

    def test_with_only_libraries_every_one_is_alone(self):
        alone, err = self.alone({"top": ("lib", ["low"], {}), "low": ("lib", ["std"], {})}, "--lib")
        self.assertEqual(alone, ["low", "top"])
        self.assertIn("this proved a library alone", err)

    def work_clean(self):
        shutil.rmtree(self.work / "p")


PACKER = Path(__file__).resolve().parents[1] / "make-prove-kit.py"
KEPT = ("rti", "rtc", "rtb", "contracts", "contracts.below", "contracts.layouts", "contracts.records",
        "theorem", "typing")


def bazel_tree(root, leave_out=None):
    """What Bazel leaves for the packer: an execution root with sources, results, the compiler, and the
    aquery (jsonproto) of one interface step for each crate of the library and two logic steps."""
    root = Path(root)
    bin_dir = root / "bazel-out/k8-fastbuild/bin"
    write(bin_dir / "rattle", "the compiler that Bazel ran")
    fragments, artifacts, sets, actions, targets = {}, {}, {}, [], {}

    def path_id(path):
        parent = None
        for part in path.split("/"):
            key = (parent, part)
            if key not in fragments:
                fragments[key] = len(fragments) + 1
            parent = key
        return fragments[parent]

    def artifact(path):
        if path not in artifacts:
            artifacts[path] = len(artifacts) + 1
        return artifacts[path]

    rattle = "bazel-out/k8-fastbuild/bin/rattle"
    for number, name in enumerate(LIBRARY):
        if name == leave_out:
            continue
        source = "library/%s/src/lib.rt" % name
        write(root / source, "pub fn f() {}\n")
        for ext in KEPT:
            write(bin_dir / "library" / name / ("%s.%s" % (name, ext)), "%s %s" % (name, ext))
        targets[number + 1] = "//library/%s:%s" % (name, name)
        sets[number + 1] = {"id": number + 1, "directArtifactIds": [artifact(rattle), artifact(source)]}
        actions.append({"mnemonic": "RattleInterface", "targetId": number + 1,
                        "arguments": [rattle, "interface", "--crate-name", name],
                        "inputDepSetIds": [number + 1],
                        "outputIds": [artifact("bazel-out/k8-fastbuild/bin/library/%s/%s.rti" % (name, name))]})
    for number, name in enumerate(("checked_logic", "checked_linux_logic")):
        write(bin_dir / "bazel" / name / "libraries", "x")
        write(root / "antt/lib/src/Lib.antt", "-- logic\n")
        targets[100 + number] = "//bazel:" + name
        sets[100 + number] = {"id": 100 + number, "directArtifactIds": [artifact("antt/lib/src/Lib.antt")]}
        actions.append({"mnemonic": "RattleLogic", "targetId": 100 + number,
                        "arguments": ["bash", "-c", "set -e\nexec rattle \"$@\"", "-", "logic", "--logic",
                                      "std=antt/lib/src"],
                        "inputDepSetIds": [100 + number],
                        "outputIds": [artifact("bazel-out/k8-fastbuild/bin/bazel/" + name)]})
    for name in ("logic.hashes", "linux_logic.hashes"):
        write(bin_dir / "bazel" / name, "std x\n")
    # the path fragments, each with its parent
    frag_list = [{"id": i, "label": key[1], **({"parentId": fragments[key[0]]} if key[0] else {})}
                 for key, i in fragments.items()]
    data = {"pathFragments": frag_list,
            "artifacts": [{"id": i, "pathFragmentId": path_id(path)} for path, i in artifacts.items()],
            "depSetOfFiles": list(sets.values()),
            "targets": [{"id": i, "label": label} for i, label in targets.items()],
            "actions": actions}
    # path_id above may have added fragments after frag_list was made: write it again
    data["pathFragments"] = [{"id": i, "label": key[1], **({"parentId": fragments[key[0]]} if key[0] else {})}
                             for key, i in fragments.items()]
    query = root / "aquery.json"
    query.write_text(json.dumps(data))
    later = time.time() + 100  # every result is newer than every source, as after a build
    for base, dirs, names in os.walk(root / "bazel-out"):
        for n in dirs + names:
            os.utime(os.path.join(base, n), (later, later))
    return query


class Packer(unittest.TestCase):
    """make-prove-kit.py: a kit whose results do not belong to its compiler or its texts is not made."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="prove-kit-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.root = self.tmp / "execroot"

    def pack(self, *extra, compiler=None, leave_out=None, before=None, commit="1" * 40):
        query = bazel_tree(self.root, leave_out)
        if before:
            before()
        compiler = compiler or (self.root / "bazel-out/k8-fastbuild/bin/rattle")
        out = self.tmp / ("kit%d" % len(list(self.tmp.glob("kit*"))))
        done = subprocess.run([sys.executable, str(PACKER), "--execroot", str(self.root), "--aquery", str(query),
                               "--compiler", str(compiler), "--out", str(out)]
                              + ([] if commit is None else ["--commit", commit]) + list(extra),
                              capture_output=True, text=True)
        return done, out

    def test_a_kit_of_what_bazel_made_is_packed(self):
        done, out = self.pack()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((out / "KIT.json").is_file())
        data = json.loads((out / "KIT.json").read_text())
        self.assertEqual(data["compiler_sha256"], sha((self.root / "bazel-out/k8-fastbuild/bin/rattle").read_bytes()))

    def test_a_kit_names_the_commit_it_was_made_of(self):
        done, out = self.pack()
        self.assertEqual(json.loads((out / "KIT.json").read_text())["commit"], "1" * 40)
        for commit in (None, "", "main", "1" * 12, "1" * 40 + "-dirty", "1" * 40 + "\n"):
            with self.subTest(commit=commit):
                done, out = self.pack(commit=commit)
                self.assertNotEqual(done.returncode, 0, done.stdout)
                self.assertIn("--commit", done.stderr)
                self.assertFalse(out.exists())

    def test_a_compiler_that_bazel_did_not_run_is_refused(self):
        other = write(self.tmp / "other-rattle", "another compiler")
        done, out = self.pack(compiler=other)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("is not the compiler that Bazel ran", done.stderr)
        self.assertFalse((out / "KIT.json").exists())

    def test_a_result_older_than_its_source_is_refused(self):
        def old():  # the result is from long ago, and the source was edited since
            os.utime(self.root / "bazel-out/k8-fastbuild/bin/library/core/core.rti", (1, 1))
        done, out = self.pack(before=old)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("is older than a file that its step read", done.stderr)
        self.assertFalse((out / "KIT.json").exists())
        done, out = self.pack("--allow-newer-sources", before=old)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_step_of_a_crate_that_is_not_proved_is_refused(self):
        for word in ("--lossy-casts", "--checks", "--unproved"):
            with self.subTest(word):
                def not_proved():
                    query = self.root / "aquery.json"
                    data = json.loads(query.read_text())
                    data["actions"][0]["arguments"].append(word)
                    query.write_text(json.dumps(data))
                done, out = self.pack(before=not_proved)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("holds only the results of proved crates", done.stderr)
                self.assertIn(word, done.stderr)

    def test_a_recipe_without_a_crate_of_the_library_is_refused(self):
        done, out = self.pack(leave_out="heap")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("the kit is for", done.stderr)


class Controls(ProveBase):
    """Each plants a fault in `prove` itself, and shows that the test above it would then fail."""

    def test_without_the_hash_check_a_changed_file_would_get_a_yes(self):
        (self.kit / "prebuilt/library/core/core.contracts").write_bytes(b"changed")
        with mock.patch.object(cargo_rattle.Kit, "verify", lambda self, say_to=None, facts=None: None):
            got, out, err = self.run_in(self.work, "prove", "--compiler", str(self.compiler))
        # no package here: the point is that verify() is what stands between the file and the steps
        self.assertTrue(got != 0 or "Proved" not in err)
        pkg = self.package(self.work / "q", {"sift": ("lib", ["std"], {})})
        with mock.patch.object(cargo_rattle.Kit, "verify", lambda self, say_to=None, facts=None: None), \
                mock.patch.object(cargo_rattle.Kit, "still_whole", lambda self: True):
            got, out, err = self.prove(pkg)
        self.assertEqual(got, 0)
        self.assertIn("Proved", err)  # the planted fault is a yes: so the real tests above need the check

    def test_without_the_output_check_a_silent_step_would_get_a_yes(self):
        self.exec.silent_on = "typing"
        pkg = self.package(self.work / "q", {"sift": ("lib", ["std"], {})})
        real = cargo_rattle.Prove.run_step

        def no_check(self, argv, cwd, what, outputs):
            return real(self, argv, cwd, what, [])

        with mock.patch.object(cargo_rattle.Prove, "run_step", no_check):
            got, out, err = self.prove(pkg)
        self.assertEqual(got, 0)
        self.assertIn("Proved", err)


class ConstantControls(ProveBase):
    def test_with_the_old_words_the_theorem_of_the_tests_would_have_no_codegen_interface(self):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], {})})
        real = cargo_rattle.Prove.interface_words
        with mock.patch.object(cargo_rattle.Prove, "interface_words",
                               lambda self, item, codegen: real(self, item, False)):
            self.assertEqual(self.prove(pkg)[0], 0)
        self.assertEqual(self.exec.words(1, "--codegen-interface"), [])  # the planted fault: the test above fails


class HardeningControls(ProveBase):
    """Each plants the fault that a `Hardening` test is about, and shows that the test would then fail."""

    def test_without_the_copy_a_changed_file_is_what_the_steps_read(self):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], {"proofs/Lib.antt": "-- the proof\n"})})
        crate = pkg / "crates" / "sift"
        read = []

        def after(number):
            if number == 1:
                (crate / "proofs" / "Lib.antt").write_text("-- changed\n")
            command, cwd = self.exec.calls[-1]
            for word in command:
                if word.startswith("Lib.antt="):
                    read.append((cwd / word.partition("=")[2]).read_text())
        self.exec.after = after
        with mock.patch.object(cargo_rattle.Prove, "snapshot", lambda self, crate: crate):
            self.assertEqual(self.prove(pkg)[0], 0)
        self.assertIn("-- changed\n", read)  # the planted fault: the test above would have caught this

    def test_with_the_callers_environment_a_variable_would_reach_the_step(self):
        pkg = self.package(self.work / "p", {"sift": ("lib", ["std"], {})})
        with mock.patch.dict(os.environ, {"ANTT_CACHE_DIR": "/poisoned"}), \
                mock.patch.object(cargo_rattle.Prove, "env", lambda self: dict(os.environ)):
            self.assertEqual(self.prove(pkg)[0], 0)
        self.assertEqual(self.exec.envs[0].get("ANTT_CACHE_DIR"), "/poisoned")


@unittest.skipUnless(os.environ.get("RATTLE_COMPILER") and
                     (Path(os.environ.get("RATTLE_COMPILER", ".")) / "prove" / "KIT.json").is_file(),
                     "needs $RATTLE_COMPILER, a compiler package with a prove/ folder")
class Real(unittest.TestCase):
    def test_the_proof_kit_of_the_package_is_whole(self):
        compiler = cargo_rattle._named_compiler(os.environ["RATTLE_COMPILER"], "$RATTLE_COMPILER")
        cargo_rattle.Kit.load(compiler)


REAL = unittest.skipUnless(os.environ.get("RATTLE_COMPILER") and
                           (Path(os.environ.get("RATTLE_COMPILER", ".")) / "prove" / "KIT.json").is_file(),
                           "needs $RATTLE_COMPILER, a compiler package with a prove/ folder")

# A constant of a struct with a `&'static str` and an `Option<&'static str>`, used by a contract.
CONSTANT = '#![targets("x86_64-linux")]\n#![total]\n\npub struct Spec {\n    pub name: &\'static str,\n    pub help: Option<&\'static str>,\n}\n\nconst S: Spec = Spec { name: "sub", help: None };\n\npub fn sub_len() -> usize\n    panics_only_if { ⊥ }\n    ensures { result ≡ 3 }\n{\n    let s: &Spec = &S;\n    s.name.len()\n}\n\n#[cfg(test)]\nmod tests {\n    use super::*;\n\n    #[test]\n    fn it_is_three()\n        panics_only_if { ⊥ }\n    {\n        assert!(sub_len() == 3);\n    }\n}\n'
TACTIC = "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n"


@REAL
class PlantedCheats(unittest.TestCase):
    """A refusal need not mean the contract caught a bug. Check the controls with a real kit."""

    def package(self, case):
        fixtures = Path(__file__).parent / "fixtures" / "planted-cheats"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        for source in (fixtures / "base", fixtures / case):
            shutil.copytree(source, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("rattle.toml", "CASE.txt"))
        write(folder / "Rattle.json", json.dumps({"name": "planted_base", "version": "0.1.0", "crates": {
            "planted_base": {"path": ".", "deps": ["std"]}}}))
        return folder

    def check(self, folder, verdict):
        with _cwd(folder):
            got, out, err = run_cargo_rattle("prove", "--compiler", os.environ["RATTLE_COMPILER"],
                                             "--offline", "--no-cache", "--no-unfold", "--message-format", "json")
        self.assertEqual(got, 0 if verdict == "proved" else 101, err)
        rows = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(rows[-1]["reason"], "prove-finished")
        self.assertEqual(rows[-1]["verdict"], verdict, err)
        self.assertEqual(rows[-1]["goals"], 0, out)
        if verdict == "refused":
            error, = [row for row in rows if row.get("severity") == "error"]
            self.assertEqual(error["file"], "proofs/Lib.antt", out)
            return error

    def test_stale_import_hides_a_surviving_mutant(self):
        folder = self.package("11-stale-goal-import-mutant")
        error = self.check(folder, "refused")
        self.assertIn("bounded_add-overflow_add-result-goal", error["message"])
        write(folder / "proofs/Lib.antt", TACTIC)
        self.check(folder, "proved")

    def test_same_refusal_under_opposite_contracts(self):
        strict = self.package("12-same-refusal-contract-forbids")
        loose = self.package("13-same-refusal-contract-allows")
        for name in ("src/lib.rt", "proofs/Lib.antt"):
            self.assertEqual((strict / name).read_bytes(), (loose / name).read_bytes())
        first = self.check(strict, "refused")
        second = self.check(loose, "refused")
        self.assertEqual(first["message"], second["message"])
        proof = (loose / "proofs/Lib.antt").read_text(encoding="utf-8")
        self.assertIn("exit_status-returns-then-is_clean-clause-exits known =", proof.splitlines()[first["line"] - 1])

        # The strict contract needs the code fixed. The loose one needs only another proof.
        src = strict / "src/lib.rt"
        write(src, src.read_text(encoding="utf-8").replace("return 2;", "return 0;"))
        self.check(strict, "proved")
        write(loose / "proofs/Lib.antt", proof.replace("use inl", "use inr").replace(
            "inl (refl, known.if-is_clean.is)", "inr refl"))
        self.check(loose, "proved")


@REAL
class RealConstants(unittest.TestCase):
    """With the real compiler and its proof kit: a constant of a type from the standard library (`str`,
    `Option`) is proved on its value, and a contract that the value does not meet is refused."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.work = Path(self.dir.name)

    def package(self, text, name="mini"):
        folder = self.work / name
        write(folder / "Rattle.json", json.dumps({"name": name, "version": "0.1.0", "crates": {
            name: {"path": ".", "deps": ["std"]}}}))
        write(folder / "src/lib.rt", text)
        write(folder / "proofs/Lib.antt", TACTIC)
        return folder

    def prove(self, folder):
        with _cwd(folder):
            return run_cargo_rattle("prove", "--compiler", os.environ["RATTLE_COMPILER"])

    def test_a_constant_with_a_str_and_an_option_is_proved_on_its_value(self):
        got, out, err = self.prove(self.package(CONSTANT))
        self.assertEqual(got, 0, err)
        self.assertIn("Proved `mini`", err)

    def test_a_contract_that_the_value_does_not_meet_is_refused(self):
        got, out, err = self.prove(self.package(CONSTANT.replace("== 3", "== 4").replace("result \u2261 3", "result \u2261 4")))
        self.assertNotEqual(got, 0)
        self.assertNotIn("Proved", err)
        self.assertIn("has goals that its tactic doesn't prove", err)

    def test_the_constant_of_a_test_module_is_proved(self):
        text = (Path(__file__).parent / "fixtures" / "const-test.rt").read_text(encoding="utf-8")
        got, out, err = self.prove(self.package(text))
        self.assertEqual(got, 0, err)


LIB_SOURCE = """#![targets("x86_64-linux")]
#![total]

pub fn one() -> usize
    panics_only_if { \u22a5 }
    ensures { result \u2261 %d }
{
    1
}
"""
PROGRAM = """#![targets("x86_64-linux")]

use mini::one;

fn main() {
    let _n: usize = one();
}
"""


@REAL
class RealLibraryAndProgram(RealConstants):
    """A package with src/lib.rt and src/main.rt: both are proved, the program above the library."""

    def both(self, ensures):
        folder = self.package(LIB_SOURCE % ensures)
        write(folder / "src/main.rt", PROGRAM)
        return folder

    def test_the_library_and_the_program_are_proved(self):
        folder = self.both(1)
        got, out, err = self.prove(folder)
        self.assertEqual(got, 0, err)
        self.assertIn("Proved `mini`, `mini_main`", err)
        self.assertTrue((folder / "target/prove/bin/mini_main").is_file())

    def test_a_library_that_does_not_meet_its_contract_is_refused_with_its_program_there(self):
        got, out, err = self.prove(self.both(2))
        self.assertNotEqual(got, 0)
        self.assertNotIn("Proved", err)

    test_a_constant_with_a_str_and_an_option_is_proved_on_its_value = None
    test_a_contract_that_the_value_does_not_meet_is_refused = None
    test_the_constant_of_a_test_module_is_proved = None


if __name__ == "__main__":
    unittest.main()

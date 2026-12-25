# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""`prove` gives a crate the crates that `build` gives it, not only its `deps`: else a method call can find another impl
in the one than in the other, and a crate that is `Proved` is built as another program.

Run: python3 -m unittest test_prove_neighbors -v
"""

import unittest
from pathlib import Path
from types import SimpleNamespace

from test_cargo_rattle import cargo_rattle
from test_prove import LIBRARY, ProveBase


class Neighbors(ProveBase):
    def neighbors(self, crate, step):
        """The crates whose interface each run of the step `step` of CRATE is given, in order: one list for each run."""
        found = []
        for command, _ in self.exec.calls:
            if command[1] == step and command[command.index("--crate-name") + 1] == crate:
                found.append([Path(command[i + 1]).stem for i, word in enumerate(command) if word == "--interface"])
        return found

    def same(self, crate, step, want):
        """Every run of the step has WANT, and there is one."""
        runs = self.neighbors(crate, step)
        self.assertNotEqual(runs, [], "no %s step of %s" % (step, crate))
        for seen in runs:
            self.assertEqual(seen, want)

    def proved(self, deps_of_lib, deps_of_app):
        pkg = self.package(self.work / "p", {"sift": ("lib", deps_of_lib, {}), "app": ("bin", deps_of_app, {})})
        status, _, err = self.prove(pkg)
        self.assertEqual(status, 0, err)

    def test_a_library_that_names_only_core_sees_core_std_and_alloc_as_in_a_build(self):
        self.proved(["core"], ["sift"])
        for step in ("interface", "theorem"):
            with self.subTest(step=step):
                self.same("sift", step, ["core", "std", "alloc"])

    def test_a_program_sees_core_and_std_and_what_it_names(self):
        self.proved(["core"], ["sift"])
        self.same("app", "interface", ["core", "std", "sift"])

    def test_a_crate_that_names_them_sees_each_once_and_in_the_same_order(self):
        self.proved(["alloc", "std", "core"], ["sift", "std"])
        self.same("sift", "interface", ["core", "std", "alloc"])
        self.same("app", "interface", ["core", "std", "sift"])

    def test_a_crate_that_names_a_crate_of_the_kit_beyond_them_sees_it_after_them(self):
        self.proved(["heap"], ["sift"])
        self.same("sift", "interface", ["core", "std", "alloc", "heap"])


class OneList(unittest.TestCase):
    """`prove` and `build` take the neighbors of a crate from one list, and a crate that is added to one side only shows here.
    The order is not compared: it does not change what the compiler finds (the same interface, codegen interface and MIR)."""

    def prove_sees(self, crate):
        job = SimpleNamespace(kit=SimpleNamespace(library=LIBRARY), project=SimpleNamespace(crates={}))
        return cargo_rattle.Prove.direct(job, crate)

    def build_sees(self, crate):
        job = SimpleNamespace(libraries=lambda: LIBRARY, compiler=SimpleNamespace(windows=False))
        return cargo_rattle.Build.visible(job, crate)

    def test_the_two_give_the_same_crates_for_every_kind_and_for_deps_that_name_none_some_or_all_of_them(self):
        for kind in ("lib", "bin"):
            for deps in ([], ["core"], ["alloc"], ["std"], ["std", "alloc"], ["alloc", "std", "core"],
                         ["heap"], ["std", "heap"], ["heap", "os", "access", "global"]):
                with self.subTest(kind=kind, deps=deps):
                    crate = SimpleNamespace(name="x", kind=kind, deps=deps)
                    prove, build = self.prove_sees(crate), self.build_sees(crate)
                    self.assertEqual(len(prove), len(set(prove)))
                    self.assertEqual(sorted(prove), sorted(build))

    def test_a_library_sees_alloc_and_a_program_does_not_name_it(self):
        self.assertEqual(sorted(self.prove_sees(SimpleNamespace(name="x", kind="lib", deps=[]))), ["alloc", "core", "std"])
        self.assertEqual(sorted(self.prove_sees(SimpleNamespace(name="x", kind="bin", deps=[]))), ["core", "std"])


if __name__ == "__main__":
    unittest.main()

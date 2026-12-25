# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A library that no proved program uses is proved alone, and some checks run only on a whole program. `prove` says so,
by name, also when the package has a program that was proved beside it.

Run: python3 -m unittest discover -s tests -v
"""

import json
import unittest
from unittest import mock

import test_prove
from test_cargo_rattle import cargo_rattle

NOTE = "Some checks run only on a whole program"


class Alone(test_prove.ProveBase):
    def crates(self, deps):
        return self.package(self.work / "p", {"used": ("lib", ["std"], {}), "low": ("lib", ["std"], {}),
                                              "spare": ("lib", ["std", "low"], {}), "app": ("bin", deps, {})})

    def said(self, *argv, deps):
        status, out, err = self.prove(self.crates(deps), *argv)
        self.assertEqual(status, 0, err)
        return out, " ".join(err.split())

    def test_a_library_beside_a_proved_program_that_does_not_use_it_is_named(self):
        _, err = self.said("-q", deps=["std", "used", "low"])
        self.assertIn("no program that was proved here uses the library `spare`, which was proved alone. " + NOTE, err)
        _, err = self.said(deps=["std", "used"])
        self.assertIn("uses the libraries `low`, `spare`, which were proved alone. " + NOTE, err)

    def test_nothing_is_said_when_the_program_uses_each_library_itself_or_through_another(self):
        self.assertNotIn(NOTE, self.said(deps=["std", "used", "spare"])[1])

    def test_a_library_with_no_program_says_what_it_always_said(self):
        self.assertIn("note: this proved a library alone. " + NOTE, self.prove(self.package(self.work / "l", {
            "sift": ("lib", ["std"], {})}))[2])

    def test_the_last_line_of_the_json_names_them(self):
        out, _ = self.said("--message-format", "json", deps=["std", "used", "low"])
        self.assertEqual(json.loads(out.strip().splitlines()[-1])["alone"], ["spare"])
        out, _ = self.said("--message-format", "json", deps=["std", "used", "spare"])
        self.assertNotIn("alone", json.loads(out.strip().splitlines()[-1]))

    def test_the_last_line_keeps_the_three_kinds_of_less_apart(self):
        with mock.patch.object(cargo_rattle, "_foreign_assumed", lambda project, args: (["getpid"], 1)):
            out, err = self.said("--message-format", "json", deps=["std", "used", "low"])
        end = json.loads(out.strip().splitlines()[-1])
        self.assertEqual((end["assumed"], end["assumed_may_lack"], end["alone"]), (["getpid"], True, ["spare"]))
        self.assertIn("may be too short", err)
        self.assertIn(NOTE, err)


if __name__ == "__main__":
    unittest.main()

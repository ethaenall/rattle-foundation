# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A file name in specs/, lemmas/ or proofs/ that the compiler can't take is refused: a step gets each of these files as
the word NAME=PATH. One rule holds for `prove`, `check`, `watch` and `status`, for a
package that is packed, and for an archive that is read.

Run: python3 -m unittest discover -s tests -v
"""

import argparse
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

import test_prove
from test_build import make_compiler, write
from test_cargo_rattle import _cwd, cargo_rattle
from test_vendor import make_archive

BAD = ("specs/Lib.antt=x.antt", "specs/Lib.antt=b/specs/Lib.antt", "lemmas/W.antt=x.antt", "proofs/Lib.antt=x.antt",
       "specs/a=b/Lib.antt", "proofs/=.antt", "lemmas/-O.antt", "proofs/@all.antt", "specs/deep/-x/Lib.antt")
GOOD = ("specs/Lib.antt", "proofs/Impls/A-b.antt", "lemmas/a@b.antt", "specs/Größe.antt", "src/a=b.antt", "docs/a=b.antt",
        "specs/a=b.txt", "specs.antt")


class Names(test_prove.ProveBase):
    def app(self, *files, program=("src/other.rt",)):
        """The project of a program that needs the library `low`, which has FILES."""
        return self.package(self.work / str(len(list(self.work.iterdir()))), {
            "low": ("lib", ["std"], {rel: "-- shown\n" for rel in files}),
            "app": ("bin", ["std", "low"], {rel: "\n" for rel in program})})

    def test_the_rule(self):
        for rel in BAD + ("crates/low/" + BAD[0], "specs/a\nb.antt", "specs/a\u202eb.antt"):
            self.assertIsNotNone(cargo_rattle.proof_file_problem(rel), rel)
        for rel in GOOD:
            self.assertIsNone(cargo_rattle.proof_file_problem(rel), rel)

    def test_prove_refuses_it_in_a_library_below_the_program_before_any_step(self):
        for rel in BAD:
            status, _, err = self.prove(self.app(rel))
            self.assertEqual(status, 1, rel)
            self.assertIn("of the crate `low`", err)
            self.assertIn("the compiler cannot take such a file", err)
            self.assertNotIn("Proved", err)
        self.assertEqual(self.exec.steps(), [])

    def test_check_and_watch_refuse_it_and_build_does_not_read_it(self):
        folder = self.app(BAD[0])
        status, _, err = self.run_in(folder, "check", "--compiler", str(self.compiler))
        self.assertEqual(status, 1, err)
        self.assertIn("the compiler cannot take such a file", err)
        with mock.patch.object(cargo_rattle.Path, "cwd", return_value=folder):
            found = cargo_rattle.check_once(argparse.Namespace(compiler=str(self.compiler)), "watch")
        self.assertIn("the compiler cannot take such a file", found.problem)
        self.assertEqual(self.run_in(folder, "build", "--compiler", str(self.compiler))[0], 0)

    def test_names_that_the_compiler_can_take_are_proved_and_checked(self):
        folder = self.app("specs/Lib.antt", "proofs/Impls/A-b.antt", "lemmas/a@b.antt", "src/a=b.rt")
        self.assertEqual(self.prove(folder)[0], 0)
        self.assertEqual(self.run_in(folder, "check", "--compiler", str(self.compiler))[0], 0)

    def test_status_counts_no_proof_with_such_a_file(self):
        folder = self.app(BAD[0])
        said = lambda: self.run_in(folder, "status", "--compiler", str(self.compiler))[1]
        with mock.patch.object(cargo_rattle, "proof_file_problem", return_value=None), \
                mock.patch.object(cargo_rattle, "compiler_word", lambda name, path, base, needs=None: "%s=%s" % (name, path)):
            self.assertEqual(self.prove(folder)[0], 0)
            self.assertIn("covered by the verdict", said())
        self.assertNotIn("covered by the verdict", said())
        self.assertIn("no proof with such a file counts", said())

    def test_pack_and_the_reading_of_an_archive_refuse_it(self):
        folder = self.app(BAD[0])
        status, _, err = self.run_in(self.work, "pack", str(folder))
        self.assertEqual(status, 1, err)
        self.assertIn("the compiler cannot take such a file", err)
        self.assertEqual(list(self.work.glob("*.zip")), [])
        for rel in BAD:
            path, _ = make_archive(self.tmp, "low", "0.1.0", files={"src/lib.rt": "", rel: ""})
            with self.assertRaises(cargo_rattle.Refusal) as refused:
                cargo_rattle.read_archive_manifest(path.read_bytes())
            self.assertEqual(refused.exception.code, "zip-name-proof")
        path, _ = make_archive(self.tmp, "low", "0.1.0", files={rel: "" for rel in GOOD if rel.isascii()})
        self.assertEqual(cargo_rattle.read_archive_manifest(path.read_bytes())["name"], "low")

    def test_the_index_has_the_same_rule(self):
        import importlib.util
        file = Path(__file__).resolve().parents[3] / ".github/scripts/crate_index.py"
        spec = importlib.util.spec_from_file_location("crate_index", file)
        index = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(index)
        for rel in BAD + GOOD + ("a/b/" + BAD[0], "specs/x=/a.txt", "src/specs/a=b.antt"):
            if not rel.isascii():
                continue  # the index takes no such name at all
            entry = index.Entry(("low-0.1.0/" + rel).encode(), 20, 0, 0, 0, 0, 0, 0, 0, 0, 0)
            try:
                index._name_parts(entry, "low-0.1.0")
                code = None
            except index.Stop as problem:
                code = problem.code
            self.assertEqual(code, "zip-name-proof" if cargo_rattle.proof_file_problem(rel) else None, rel)

    @unittest.skipIf(os.name == "nt", "Windows has no such name")
    def test_a_line_end_in_a_name_is_refused_and_shown_in_quotes(self):
        status, _, err = self.prove(self.app("specs/a\nb.antt"))
        self.assertEqual(status, 1)
        self.assertIn('"specs/a\\nb.antt"', err)


class Words(test_prove.ProveBase):
    """Every word NAME=PATH has one equals sign, whatever the folders are called."""

    def words(self):
        """The words of all steps so far that name something."""
        found = []
        for command, _ in self.fake.calls + self.exec.calls:
            for at, word in enumerate(command):
                if command[at - 1] in ("--antt", "--spec", "--logic") or "=" in word:
                    found.append(word)
        return found

    def test_a_project_below_a_folder_with_the_sign_is_built_and_proved(self):
        for above in ("a=b", "a,b=c"):
            folder = self.package(self.work / above / "p", {
                "low": ("lib", ["std"], {"specs/Lib.antt": "", "lemmas/W.antt": "", "proofs/Lib.antt": ""}),
                "app": ("bin", ["std", "low"], {})})
            for argv in (("build",), ("prove",)):
                status, _, err = self.run_in(folder, *argv, "--compiler", str(self.compiler))
                self.assertEqual(status, 0, err)
            with _cwd(folder):  # as `test --doc`, `bench` and `fuzz` do
                self.exec.calls.append((cargo_rattle.app_command(
                    self.compiler, {"low": (folder / "crates/low/src/lib.rt", ["std"])}, ["low"], folder / "x.rt",
                    folder / "x.bin"), folder))
        words = self.words()
        self.assertTrue(any(w.startswith("low=crates/low/src/lib.rt,") for w in words), words[:9])
        for start in ("Lib.antt=", "Lemmas/W.antt=", "native="):
            self.assertTrue(any(w.startswith(start) for w in words), start)
        self.assertEqual([w for w in words if w.count("=") != 1], [])

    def test_a_path_that_the_compiler_cannot_take_is_told_before_the_first_step(self):
        folder = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        moved = make_compiler(self.tmp / "x=y" / "compiler")
        test_prove.make_kit(moved)
        for argv in (("build",), ("prove",)):
            status, _, err = self.run_in(folder, *argv, "--compiler", str(moved))
            self.assertEqual(status, 1, err)
            self.assertIn("has an equals sign in it, and the compiler cannot take such a path: rename the folder", err)
        shutil.copytree(folder / "crates/app", folder / "crates/a=b")
        manifest = (folder / "Rattle.json").read_text(encoding="utf-8")
        write(folder / "Rattle.json", manifest.replace("crates/app", "crates/a=b"))
        status, _, err = self.run_in(folder, "build", "--compiler", str(self.compiler))
        self.assertIn("has an equals sign in it", err)
        write(folder / "Rattle.json", manifest)
        status, _, err = self.prove(folder, "--target-dir", str(self.tmp / "t=1"))
        self.assertIn("has an equals sign in it", err)
        self.assertEqual(self.fake.calls + self.exec.calls, [])

    def test_the_word_itself(self):
        word, base = cargo_rattle.compiler_word, self.work / "p=q"
        self.assertEqual(word("a", "src/lib.rt", base, ["core", "std"]), "a=src/lib.rt,core,std")
        self.assertEqual(word("a", str(base / "src/lib.rt"), base, []), "a=src/lib.rt")
        self.assertEqual(word("a", str(base.parent / "low=1/../low/lib.rt"), base, []), "a=../low/lib.rt")
        self.assertEqual(word("L.antt", "a,b/L.antt", base), "L.antt=a,b/L.antt")
        for path, needs in (("a=b/L.antt", None), ("a=b/lib.rt", []), ("a,core/lib.rt", [])):
            with self.assertRaises(SystemExit):
                word("a", path, base, needs)


@test_prove.REAL
class RealNames(unittest.TestCase):
    """With the real compiler: a file of specs/, lemmas/ or proofs/ in whose place another one lies is refused."""

    setUp, prove = test_prove.RealConstants.setUp, test_prove.RealConstants.prove

    def test_no_file_can_stand_in_the_place_of_another(self):
        code = "#[total]\npub fn double(x: u8) -> u32\n    ensures { result \u2261 specs.wanted x }\n{\n    0\n}\n"
        contract = "from RattleGenerated.Prelude use \u2115, \u25cc+\u25cc\n\nabbrev pub wanted : \u2115 \u2192 \u2115\nwanted x = %s\n"
        met, not_met = contract % "0", contract % "x + x"
        plain = {"src/lib.rt": code, "specs/Lib.antt": met, "proofs/Lib.antt": test_prove.TACTIC}
        lemma = {**plain, "specs/Lib.antt": "pub mod Lemmas\n\npub from Rattle.mini.specs.Lemmas.W use wanted\n",
                 "specs/Lemmas.antt": "pub mod W\n", "lemmas/W.antt": met}
        manifest = {"Rattle.json": '{"name": "mini", "version": "0.1.0", "crates": {"mini": {"path": ".", "deps": ["std"]}}}'}
        for number, (files, rel, shown) in enumerate(((plain, "specs/Lib.antt", not_met), (lemma, "lemmas/W.antt", not_met),
                                                      (plain, "proofs/Lib.antt", "-- no tactic\n"))):
            def prove(name, files):
                for path, text in {**manifest, **files}.items():
                    write(self.work / name / path, text)
                status, _, err = self.prove(self.work / name)
                self.assertEqual("Proved `mini`" in err, status == 0, err)
                return status, err
            status, err = prove("%d-met" % number, files)
            self.assertEqual(status, 0, rel + ": " + err)
            self.assertEqual(prove("%d-shown" % number, {**files, rel: shown})[0], 101, rel)
            for sign in ("=x.antt", "=b/" + rel):  # the file that is shown, and the one that the word would name
                there = {**files, rel + sign: shown, "%s=target/prove/in/mini/%s" % (sign[1:], rel + sign): files[rel]}
                del there[rel]
                status, err = prove("%d-%d" % (number, len(sign)), there)
                self.assertEqual(status, 1, err)
                self.assertIn("the compiler cannot take such a file", err)


if __name__ == "__main__":
    unittest.main()

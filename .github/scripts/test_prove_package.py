# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of prove_package.py: which answers of `prove` it takes, that it fails when any of the three packages behaves
differently, and what it takes from a release. A stand-in `cargo-rattle` plays the package; the real one is the job's."""
import contextlib
import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prove_package as pp  # noqa: E402

LIB = "pub fn double(x: u8) -> u8\n    requires { x < 128 }\n    " + pp.CONTRACT + "\n{\n    x + x\n}\n"
TACTIC = "-- Turns on the default tactic.\npub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n"

# What the compiler printed for each of the three packages (a package of preview 2, shortened).
PROVED = "    Checking the proof kit of /x\n     Proving hello v0.1.0 (.)\n      Proved `hello` (5 steps, 2.5s)\nnote: this rests on\n"
FALSE = ("     Proving hello v0.1.0 (.)\nerror: the goal fails\n    goal returns, line 8 : result \u2261 x + x + 1\n"
         "    if a goal is false, fix the code, its contract or an invariant\nfound 1 error\n"
         "error: the theorem of `hello` failed, so nothing is proved\n")
HOLE = ("     Proving hello v0.1.0 (.)\nerror: this hole needs `double-ensures-as-written {\U0001d4c1} record {}`\n"
        " --> proofs/Lib.antt:8:24\nfound 1 error\nerror: the theorem of `hello` failed, so nothing is proved\n")

STAND_IN = r'''#!/usr/bin/env python3
import sys
from pathlib import Path
mode = (Path(__file__).with_name("mode.txt")).read_text().strip()
PROVED, FALSE, HOLE = %(proved)r, %(false)r, %(hole)r
args = sys.argv[1:]
if args[0] == "new":
    folder = Path(args[1])
    (folder / "src").mkdir(parents=True)
    (folder / "proofs").mkdir()
    (folder / "src/lib.rt").write_text(%(lib)r, encoding="utf-8")
    (folder / "proofs/Lib.antt").write_text(%(tactic)r, encoding="utf-8")
    sys.exit(0)
lib = Path("src/lib.rt").read_text(encoding="utf-8")
proofs = Path("proofs/Lib.antt").read_text(encoding="utf-8")
false = "x + x + 1" in lib
hole = "= ?" in proofs
if mode == "accepts-false" and false:
    print(PROVED, file=sys.stderr); sys.exit(0)
if mode == "accepts-hole" and hole:
    print(PROVED, file=sys.stderr); sys.exit(0)
if mode == "refuses-true" and not false and not hole:
    print(FALSE, file=sys.stderr); sys.exit(101)
if mode == "wrong-status" and false:
    print(FALSE, file=sys.stderr); sys.exit(1)
if mode == "says-proved-and-fails" and false:
    print(PROVED + FALSE, file=sys.stderr); sys.exit(101)
if mode == "false-answers-as-hole" and false:
    print(HOLE, file=sys.stderr); sys.exit(101)
if mode == "silent-refusal" and false:
    print("error: the theorem of `hello` failed\n", file=sys.stderr); sys.exit(101)
if false:
    print(FALSE, file=sys.stderr); sys.exit(101)
if hole:
    print(HOLE, file=sys.stderr); sys.exit(101)
print(PROVED, file=sys.stderr); sys.exit(0)
''' % {"proved": PROVED, "false": FALSE, "hole": HOLE, "lib": LIB, "tactic": TACTIC}


def package(folder, mode):
    folder = Path(tempfile.mkdtemp(dir=folder)) / "rattle-x86_64-linux"
    (folder / "prove").mkdir(parents=True)
    (folder / "prove/KIT.json").write_text("{}")
    (folder / "rattle").write_bytes(b"\x7fELF")
    (folder / "cargo-rattle").write_text(STAND_IN, encoding="utf-8")
    (folder / "mode.txt").write_text(mode)
    return folder


def run(folder, *argv):
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["prove_package.py", "run", str(folder), *argv]), contextlib.redirect_stdout(out):
        code = pp.main()
    return code, out.getvalue()


class Judge(unittest.TestCase):
    def test_the_three_answers_of_a_package_of_preview_2_are_taken(self):
        self.assertEqual(pp.judge("proved", 0, PROVED), [])
        self.assertEqual(pp.judge("false", 101, FALSE), [])
        self.assertEqual(pp.judge("hole", 101, HOLE), [])

    def test_a_true_package_that_is_refused_is_a_problem(self):
        self.assertTrue(pp.judge("proved", 101, FALSE))

    def test_a_true_package_with_status_0_and_no_proved_is_a_problem(self):
        self.assertIn("the output has no `Proved`", pp.judge("proved", 0, "     Proving hello v0.1.0 (.)\n"))

    def test_a_false_package_that_is_accepted_is_a_problem(self):
        self.assertTrue(pp.judge("false", 0, PROVED))

    def test_a_refusal_with_another_status_is_a_problem(self):
        self.assertIn("the exit status is 1, not 101", pp.judge("false", 1, FALSE))
        self.assertIn("the exit status is 2, not 101", pp.judge("hole", 2, HOLE))

    def test_a_refusal_that_also_says_proved_is_a_problem(self):
        self.assertIn("the output says `Proved`", pp.judge("false", 101, PROVED + FALSE))

    def test_a_refusal_that_does_not_name_the_goal_is_a_problem(self):
        text = "error: the theorem of `hello` failed, so nothing is proved\n"
        self.assertTrue(any("does not name" in p for p in pp.judge("false", 101, text)))
        self.assertTrue(any("does not name" in p for p in pp.judge("hole", 101, text)))

    def test_one_refusal_taken_for_the_other_is_a_problem(self):
        self.assertTrue(any("the other refusal" in p for p in pp.judge("false", 101, FALSE + HOLE)))
        self.assertTrue(pp.judge("hole", 101, FALSE))
        self.assertTrue(pp.judge("false", 101, HOLE))

    def test_a_refusal_that_does_not_say_nothing_is_proved_is_a_problem(self):
        self.assertTrue(any("nothing is proved" in p for p in pp.judge("false", 101, FALSE.replace("nothing is proved", "ok"))))


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def go(self, mode, *argv):
        return run(package(self.tmp.name, mode), *argv)

    def test_a_package_that_does_what_it_should_passes(self):
        code, out = self.go("honest")
        self.assertEqual(code, 0, out)
        for case in ("proved", "false", "hole"):
            self.assertIn(f"ok      {case}", out)

    def test_each_planted_fault_fails_the_check_and_names_its_package(self):
        for plant, case in (("true-refused", "proved"), ("false-accepted", "false"), ("hole-closed", "hole")):
            with self.subTest(plant=plant):
                code, out = self.go("honest", "--plant", plant)
                self.assertEqual(code, 1, out)
                self.assertIn(f"FAILED  {case}", out)
                self.assertEqual(out.count("FAILED"), 1, out)

    def test_a_compiler_that_accepts_a_false_contract_fails_the_check(self):
        code, out = self.go("accepts-false")
        self.assertEqual(code, 1)
        self.assertIn("FAILED  false", out)

    def test_a_compiler_that_accepts_an_open_hole_fails_the_check(self):
        code, out = self.go("accepts-hole")
        self.assertEqual(code, 1)
        self.assertIn("FAILED  hole", out)

    def test_a_compiler_that_refuses_a_true_package_fails_the_check(self):
        code, out = self.go("refuses-true")
        self.assertEqual(code, 1)
        self.assertIn("FAILED  proved", out)

    def test_a_refusal_with_the_wrong_status_fails_the_check(self):
        code, out = self.go("wrong-status")
        self.assertEqual(code, 1)
        self.assertIn("exit status is 1, not 101", out)

    def test_a_refusal_that_says_proved_fails_the_check(self):
        code, out = self.go("says-proved-and-fails")
        self.assertEqual(code, 1)

    def test_a_false_contract_that_is_reported_as_a_hole_fails_the_check(self):
        code, out = self.go("false-answers-as-hole")
        self.assertEqual(code, 1)

    def test_a_refusal_with_no_goal_and_no_reason_fails_the_check(self):
        code, out = self.go("silent-refusal")
        self.assertEqual(code, 1)

    def test_a_folder_that_is_not_a_package_is_refused(self):
        with self.assertRaises(SystemExit):
            run(Path(self.tmp.name), )

    def test_the_package_runs_with_no_checkout_on_the_path_and_an_empty_home(self):
        env = pp.clean_env(Path(self.tmp.name) / "home")
        self.assertEqual(env["PATH"], "/usr/bin:/bin")
        self.assertEqual(set(env), {"PATH", "HOME", "LANG", "TMPDIR"})

    def test_the_template_edit_stops_when_the_template_has_changed(self):
        path = Path(self.tmp.name) / "lib.rt"
        path.write_text("fn f() {}\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            pp.edit(path, pp.CONTRACT, pp.FALSE_CONTRACT)


def release(tag, published, assets, draft=False):
    return {"tag_name": tag, "published_at": published, "draft": draft, "assets": [{"name": n} for n in assets]}


class Newest(unittest.TestCase):
    def test_the_newest_published_release_with_a_linux_package_is_taken(self):
        releases = [release("v1", "2026-12-22T00:00:00Z", ["rattle-x86_64-linux.tar.gz"]),
                    release("v2", "2026-12-23T00:00:00Z", ["rattle-x86_64-linux.tar.xz"]),
                    release("v3", "2026-12-24T00:00:00Z", ["rattle-x86_64-linux.tar.xz"], draft=True),
                    release("v4", "2026-12-25T00:00:00Z", ["antt-x86_64-linux.tar.gz"])]
        self.assertEqual(pp.newest_release(releases)["tag_name"], "v2")

    def test_a_tag_picks_that_release(self):
        releases = [release("v1", "2026-12-22T00:00:00Z", ["rattle-x86_64-linux.tar.gz"]),
                    release("v2", "2026-12-23T00:00:00Z", ["rattle-x86_64-linux.tar.xz"])]
        self.assertEqual(pp.newest_release(releases, "v1")["tag_name"], "v1")

    def test_no_package_at_all_is_an_error(self):
        with self.assertRaises(SystemExit):
            pp.newest_release([release("v1", "2026-12-22T00:00:00Z", ["antt-x86_64-linux.tar.gz"])])

    def test_sums_are_read_in_both_spellings(self):
        a, b = "a" * 64, "b" * 64
        self.assertEqual(pp.sums_of(f"{a} *one.tar.xz\n{b}  two.zip\nnot a line\n"), {"one.tar.xz": a, "two.zip": b})


class Fetch(unittest.TestCase):
    def archive(self, top="rattle-x86_64-linux"):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:xz") as tar:
            data = b"version 0.1.0-preview.9\n"
            info = tarfile.TarInfo(f"{top}/VERSION")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        return buffer.getvalue()

    def fetch(self, data, digest, listed):
        assets = [{"name": "rattle-x86_64-linux.tar.xz", "browser_download_url": "https://example.test/a"}]
        if digest:
            assets[0]["digest"] = digest
        if listed:
            assets.append({"name": "SHA256SUMS", "browser_download_url": "https://example.test/s"})
        releases = [{"tag_name": "v9", "published_at": "2026-12-23T00:00:00Z", "draft": False, "assets": assets}]
        sums = f"{listed} *rattle-x86_64-linux.tar.xz\n".encode()

        def get(url, token=None):
            return json.dumps(releases).encode() if "api.github.com" in url else sums

        class Answer(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        dest = Path(self.tmp.name) / "dest"
        args = mock.Mock(repo="x/y", tag=None, dest=str(dest))
        with mock.patch.object(pp, "get", get), mock.patch.object(pp.urllib.request, "urlopen", lambda *a, **k: Answer(data)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            pp.fetch(args)
        return dest, out.getvalue()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_a_download_that_agrees_with_both_sums_is_unpacked(self):
        data = self.archive()
        good = hashlib.sha256(data).hexdigest()
        dest, out = self.fetch(data, "sha256:" + good, good)
        self.assertTrue((dest / "rattle-x86_64-linux/VERSION").is_file())
        self.assertIn("tag=v9", out)

    def test_a_download_that_differs_from_SHA256SUMS_is_refused(self):
        data = self.archive()
        good = hashlib.sha256(data).hexdigest()
        with self.assertRaises(SystemExit) as stop:
            self.fetch(data, "sha256:" + good, "0" * 64)
        self.assertIn("SHA256SUMS of the release", str(stop.exception))

    def test_a_download_that_differs_from_the_digest_of_the_asset_is_refused(self):
        data = self.archive()
        good = hashlib.sha256(data).hexdigest()
        with self.assertRaises(SystemExit) as stop:
            self.fetch(data, "sha256:" + "1" * 64, good)
        self.assertIn("digest that GitHub holds", str(stop.exception))

    def test_a_release_that_names_no_sum_is_refused(self):
        data = self.archive()
        with self.assertRaises(SystemExit) as stop:
            self.fetch(data, None, None)
        self.assertIn("names no sha256", str(stop.exception))

    def test_one_sum_is_enough_when_the_other_is_not_there(self):
        data = self.archive()
        good = hashlib.sha256(data).hexdigest()
        self.assertIn("tag=v9", self.fetch(data, None, good)[1])
        self.assertIn("tag=v9", self.fetch(data, "sha256:" + good, None)[1])

    def test_an_archive_with_another_folder_at_the_top_is_refused(self):
        data = self.archive("elsewhere")
        good = hashlib.sha256(data).hexdigest()
        with self.assertRaises(SystemExit):
            self.fetch(data, "sha256:" + good, good)


if __name__ == "__main__":
    unittest.main()

# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for commands that write in a project's folder: a link in it, or a name in its manifest that is
a path, does not lead a write out of the folder, and `pack` takes nothing from outside of it.

Run: python3 -m unittest discover -s tests -v
"""

import contextlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import _cwd, cargo_rattle, interface_package, run_cargo_rattle
from test_vendor import make_archive


@unittest.skipIf(os.name == "nt", "making a link needs a privilege on Windows")
class ProjectLinkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.prog, self.away = self.dir / "prog", self.dir / "away"
        (self.prog / "src").mkdir(parents=True)
        self.away.mkdir()
        self.victim = self.away / "victim"
        self.victim.write_text('{"packages": {}}')
        (self.prog / "src/lib.rt").write_text("pub fn f() {}\n")
        self.archive, self.digest = make_archive(self.dir, "tiny", "0.1.0")
        self.manifest({"name": "app", "version": "0.1.0", "crates": {"app": {"path": "."}}})

    def manifest(self, data):
        (self.prog / "Rattle.json").write_text(json.dumps(data))

    def entry(self, url=None):
        return {"version": "0.1.0", "url": url or self.archive.as_uri(), "sha256": self.digest}

    @contextlib.contextmanager
    def compiler(self):
        """A compiler package that is only a name, and the list of what it was started with."""
        calls, folder = [], self.dir / "compiler"
        (folder / "std").mkdir(parents=True, exist_ok=True)
        (folder / "rattle").write_text("#!/bin/sh\n")
        (folder / "rattle").chmod(0o755)
        for lib in ("core", "os", "access", "heap", "global", "alloc", "std"):
            (folder / "std" / (lib + ".rti")).write_text("")

        def run(command, cwd):
            calls.append(command)
            return 1, "", ""
        with interface_package(), mock.patch.object(cargo_rattle, "run_compiler", run), \
                mock.patch.dict(os.environ, {"RATTLE_COMPILER": str(folder), "RATTLE_STD": ""}):
            yield calls

    def refused(self, *argv, says="link"):
        with _cwd(self.prog):
            code, out, err = run_cargo_rattle(*argv)
        self.assertEqual(self.victim.read_text(), '{"packages": {}}', argv)
        self.assertEqual([p.name for p in self.away.iterdir()], ["victim"], argv)
        self.assertNotEqual(code, 0, argv)
        self.assertIn(says, err + str(code))

    def accepted(self, *argv):
        with _cwd(self.prog):
            code, _, err = run_cargo_rattle(*argv)
        self.assertEqual(code, 0, err)

    def digest_of_sources(self):
        project = cargo_rattle.load_project(mock.Mock(
            manifest_path=str(self.prog / "Rattle.json"), locked=False,
            features=[], all_features=False, no_default_features=False))
        return cargo_rattle.source_digest(project, ["app"])

    def test_a_source_that_leads_out_of_the_package_stops_a_build(self):
        for name, target in (("s.txt", self.victim), ("dir", self.away), ("m.rt", self.victim)):
            link = self.prog / "src" / name
            link.symlink_to(target)
            with self.subTest(name), self.compiler() as calls:
                for command in ("build", "check"):
                    self.refused(command, says="leads out of the package")
                self.assertEqual(calls, [])
            link.unlink()
        for folder, command in (("benches", "bench"), ("fuzz/fuzz_targets", "fuzz")):
            (self.prog / folder).mkdir(parents=True)
            (self.prog / folder / "one.rt").symlink_to(self.victim)
            argv = (command, "run", "one") if command == "fuzz" else (command,)
            with self.subTest(command):
                self.refused(*argv, says="leads out of the package")

    def test_a_pipe_among_the_sources_stops_a_build(self):
        os.mkfifo(self.prog / "src/pipe")
        with self.compiler() as calls:
            self.refused("check", says="not a plain file")
            self.assertEqual(calls, [])

    def test_links_inside_the_package_are_followed_and_counted(self):
        (self.prog / "shared").mkdir()
        (self.prog / "shared/t.txt").write_text("one")
        (self.prog / "src/dir").symlink_to(self.prog / "shared")
        (self.prog / "shared/again").symlink_to(self.prog / "shared")
        (self.prog / "src/gone").symlink_to(self.prog / "nothing")
        found = [rel for rel, _ in cargo_rattle.plain_sources(self.prog, self.prog / "src")]
        self.assertEqual(found, ["dir/again", "dir/t.txt", "lib.rt"])  # `dir` is entered once
        before = self.digest_of_sources()
        (self.prog / "shared/t.txt").write_text("two")  # a build after this must not pass as fresh
        self.assertNotEqual(self.digest_of_sources(), before)

    def test_folders_that_link_to_each_other_are_walked_once(self):
        # The paths through eight folders that each link to the seven others number 109,601.
        names = "abcdefgh"
        for name in names:
            (self.prog / "src" / name).mkdir()
            (self.prog / "src" / name / "m.rt").write_text("// %s\n" % name)
            for other in names.replace(name, ""):
                (self.prog / "src" / name / other).symlink_to("../" + other)
        digest = self.digest_of_sources()
        self.assertEqual(self.digest_of_sources(), digest)
        found = cargo_rattle.plain_sources(self.prog, self.prog / "src")
        self.assertEqual(len(found), 1 + 8 + 56)
        (self.prog / "src/h/m.rt").write_text("// changed\n")
        changed = self.digest_of_sources()
        self.assertNotEqual(changed, digest)
        (self.prog / "src/a/b").unlink()
        (self.prog / "src/a/b").symlink_to("../c")
        self.assertNotEqual(self.digest_of_sources(), changed)

    def test_a_link_into_git_gives_nothing_to_a_build_or_an_archive(self):
        (self.prog / ".git").mkdir()
        (self.prog / ".git/config").write_text("marker\n")
        for link, to in ((self.prog / "src/s.txt", "../.git/config"), (self.prog / "src/g", "../.git"),
                         (self.prog / "src/.GIT", "../.git")):
            link.symlink_to(to)
            with self.compiler() as calls:
                self.refused("build", says=".git")
            self.assertEqual(calls, [])
            if link.name != ".GIT":  # which `pack` leaves out
                self.refused("pack", str(self.prog), says=".git")
                self.assertFalse((self.prog / "app-0.1.0.zip").exists())
            link.unlink()
        (self.prog / "src/up").symlink_to("..")  # and `up/.git/config` is a path that the compiler takes
        with self.compiler() as calls:
            self.refused("build", says=".git")
        self.assertEqual(calls, [])

    def test_links_that_change_places_give_another_hash(self):
        def links(x, y, one, two):
            for name, to in (("x", x), ("y", y), ("z", "s1")):
                (self.prog / "src" / name).unlink(missing_ok=True)
                (self.prog / "src" / name).symlink_to("../" + to)
            for name, text in (("s1", one), ("s2", two)):
                (self.prog / name).mkdir(exist_ok=True)
                (self.prog / name / "m.rt").write_text(text)
            return self.digest_of_sources()
        self.assertNotEqual(links("s1", "s2", "A", "B"), links("s2", "s1", "B", "A"))  # z/m.rt is A, then B

    def test_folders_of_links_that_change_places_give_another_hash(self):
        for name, text in (("A.rt", "A"), ("B.rt", "B")):
            (self.prog / name).write_text(text)
        (self.prog / "src/z").symlink_to("../d")
        digests = set()
        for p, q, d, e in (("d", "e", "A", "B"), ("e", "d", "B", "A")):
            for name, to in (("src/p", "../" + p), ("src/q", "../" + q), ("d/m.rt", f"../{d}.rt"), ("e/m.rt", f"../{e}.rt")):
                (self.prog / name).parent.mkdir(exist_ok=True)
                (self.prog / name).unlink(missing_ok=True)
                (self.prog / name).symlink_to(to)
            digests.add(self.digest_of_sources())
        self.assertEqual(len(digests), 2)  # src/z/m.rt is A, then B

    def test_a_deep_folder_is_looked_at_once(self):
        # Asking for every folder on the path of each file took the square of the depth: 28 s for 100 folders of 3 files.
        at = self.prog / "src"
        for _ in range(100):
            at = at / "d"
            at.mkdir()
            (at / "m.rt").write_text("// m\n")
        with mock.patch.object(Path, "resolve", autospec=True, side_effect=Path.resolve) as asked:
            self.digest_of_sources()
        self.assertLess(asked.call_count, 1000)

    def test_a_list_of_records_is_not_read_as_another_list(self):
        """A file may be named like the line that begins the next crate in the hash."""
        (self.prog / "a.rt").write_text("A")
        (self.prog / "b.rt").write_text("B")
        pairs = {"a": [("aa.rt", self.prog / "a.rt")], "b": [("rel", self.prog / "b.rt")]}
        crate = lambda name: mock.Mock(kind="lib", package=mock.Mock(folder=self.prog), folder=self.prog / name)
        project = mock.Mock(crates={"a": crate("a"), "b": crate("b")})
        with mock.patch.object(cargo_rattle, "plain_sources", lambda package, folder: pairs[folder.parent.name]):
            two = cargo_rattle.source_digest(project, ["a", "b"])
        pairs["a"] = [("aa.rt", self.prog / "a.rt"), ("crate b lib\nrel", self.prog / "b.rt")]
        with mock.patch.object(cargo_rattle, "plain_sources", lambda package, folder: pairs[folder.parent.name]):
            one = cargo_rattle.source_digest(project, ["a"])
        self.assertNotEqual(one, two)

    def test_init_writes_nothing_through_a_link_that_is_the_source_folder(self):
        new = self.dir / "new"
        new.mkdir()
        (new / "src").symlink_to(self.away)
        with _cwd(new):
            code, _, err = run_cargo_rattle("init", "--name", "app")
        self.assertIn("is a link", err + str(code))
        self.assertEqual([p.name for p in self.away.iterdir()], ["victim"])
        self.assertFalse((new / "Rattle.json").exists())

    def test_a_link_to_the_package_root_does_not_walk_into_git(self):
        (self.prog / ".git").mkdir()
        (self.prog / ".git/config").write_text("[remote]\n")
        (self.prog / "src/up").symlink_to("..", target_is_directory=True)
        with self.assertRaises(SystemExit) as caught:
            cargo_rattle.plain_sources(self.prog, self.prog / "src")
        self.assertIn(".git", str(caught.exception))

    def test_links_that_lead_to_each_other_are_refused_in_words(self):
        (self.prog / "src/a").symlink_to("b")
        (self.prog / "src/b").symlink_to("a")
        # Python 3.11 and 3.12 raise for the loop and the command says so; later ones see a link to nothing.
        try:
            cargo_rattle.plain_sources(self.prog, self.prog / "src")
        except SystemExit as stop:
            self.assertIn("cannot be followed", str(stop))

    def test_a_path_on_another_computer_is_refused(self):
        for text in ("file:////host/share/a.zip", "file://///host/share/a.zip"):
            with self.assertRaises(SystemExit):
                cargo_rattle.file_url_path(text)
        for text in ("//host/share", "\\\\host\\share"):
            with self.assertRaises(SystemExit):
                cargo_rattle.refuse_network_path(text)
        self.assertEqual(cargo_rattle.file_url_path("file:///tmp/a.zip"), "/tmp/a.zip" if os.name != "nt" else "\\tmp\\a.zip")

    def test_pack_does_not_wait_for_a_pipe_in_place_of_a_manifest(self):
        import signal

        def give_up(*_):
            raise AssertionError("pack waits for a pipe")
        signal.signal(signal.SIGALRM, give_up)
        signal.alarm(30)
        self.addCleanup(signal.alarm, 0)
        (self.prog / "Rattle.json").unlink()
        for name in ("Rattle.json", "rattle.toml"):
            os.mkfifo(self.prog / name)
            self.refused("pack", str(self.prog), says="plain file")
            (self.prog / name).unlink()

    def test_the_manifest_and_the_lock_are_not_written_through_a_link(self):
        (self.prog / "Rattle.lock.json").symlink_to(self.victim)
        self.refused("lock")
        (self.prog / "Rattle.lock.json").unlink()
        self.accepted("lock")
        (self.prog / "Rattle.json").unlink()
        (self.prog / "Rattle.json").symlink_to(self.victim)
        other = self.dir / "other"
        other.mkdir()
        (other / "Rattle.json").write_text(json.dumps(
            {"name": "other", "version": "0.1.0", "crates": {"other": {"path": "."}}}))
        self.refused("add", self.archive.as_uri())
        self.refused("add", "--path", str(other))

    def test_the_archive_that_pack_writes_is_not_a_link(self):
        (self.prog / "app-0.1.0.zip").symlink_to(self.victim)
        self.refused("pack")

    def test_a_link_with_the_archives_name_in_another_folder_is_refused(self):
        here = self.dir / "here"
        here.mkdir()
        (here / "app-0.1.0.zip").symlink_to(self.victim)
        with _cwd(here):
            code, _, err = run_cargo_rattle("pack", str(self.prog))
        self.assertNotEqual(code, 0)
        self.assertEqual(self.victim.read_text(), '{"packages": {}}')

    def test_pack_takes_nothing_from_outside_and_a_link_inside_is_read(self):
        (self.prog / "notes.txt").symlink_to(self.victim)
        self.refused("pack")
        (self.prog / "notes.txt").unlink()
        (self.prog / "more").symlink_to(self.away, target_is_directory=True)
        self.refused("pack")
        (self.prog / "more").unlink()
        (self.prog / "same.rt").symlink_to(self.prog / "src/lib.rt")
        self.accepted("pack")

    def test_the_vendor_folder_is_not_a_link(self):
        self.manifest({"packages": {"tiny": self.entry()}})
        (self.prog / "vendor").symlink_to(self.away, target_is_directory=True)
        self.refused("vendor")
        self.refused("vendor", "vendor/deeper")
        (self.prog / "vendor").unlink()
        self.accepted("vendor")

    def test_a_name_that_is_a_path_makes_no_file(self):
        data = self.archive.read_bytes()
        for name, version in ((str(self.away / "x"), "0.1.0"), ("../../away/x", "0.1.0"),
                              ("tiny", "0/../../../" + str(self.away / "x"))):
            self.manifest({"packages": {name: {"version": version, "sha256": self.digest,
                                               "url": "https://example.org/x.zip"}}})
            with mock.patch.object(cargo_rattle, "fetch", lambda *a, **k: data):
                self.refused("lock", says="lowercase letters and digits")

    def test_what_bench_and_fuzz_write_is_no_link(self):
        folder = self.prog / "target/rattle-fuzz/t"
        folder.mkdir(parents=True)
        (folder / "input").symlink_to(self.victim)
        os.mkfifo(folder / "pipe")
        cargo_rattle.drop_links_in(folder)
        self.assertEqual(list(folder.iterdir()), [])
        self.assertTrue(self.victim.exists())
        saved = folder / "name.json"
        saved.symlink_to(self.victim)
        with self.assertRaises(SystemExit):
            cargo_rattle.write_saved_samples(saved, "name", [1.0, 2.0])
        with self.assertRaises(SystemExit):
            cargo_rattle.write_plain(saved, b"x")
        self.assertEqual(self.victim.read_text(), '{"packages": {}}')

    def test_gh_is_not_taken_from_the_current_folder_on_windows(self):
        (self.prog / "gh.exe").write_text("")
        with _cwd(self.prog), mock.patch.object(cargo_rattle, "IS_WINDOWS", True), \
                mock.patch.dict(os.environ, {"PATH": "." + os.pathsep}), \
                mock.patch.object(cargo_rattle.subprocess, "run") as run:
            with self.assertRaises(cargo_rattle.Refusal) as caught:
                cargo_rattle.run_gh(["api", "user"])
        self.assertEqual(caught.exception.code, "gh-missing")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

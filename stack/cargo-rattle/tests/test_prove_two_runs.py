# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Two runs of `prove` in one target folder. The lock file in it keeps them apart until somebody removes it, with
`rm target/prove.lock` or `rm -r target`. A second lock lies in the user's own folder, and `clean` waits for both.

Where two runs have no such folder in common (two containers), a run still says `Proved` only over files that it made
itself: one that has lost its lock ends with a refusal, and so does one whose files another run has written over.

Run: python3 -m unittest test_prove_two_runs -v
"""

import contextlib
import errno
import fcntl
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

from test_build import write
from test_cargo_rattle import cargo_rattle
from test_prove import Exec, ProveBase

MAIN = "crates/app/src/main.rt"
OURS, THEIRS = "fn f() {} // ours\n", "fn f() {} // theirs\n"
EDITED = cargo_rattle._EXIT_EDITED


class Texts(Exec):
    """Its theorem is the text of the crate, and its program is that theorem: so a program shows what it was made of."""

    def __init__(self):
        super().__init__()
        self.once = {}  # {(a step, "before" or "after"): what happens then, one time}

    def happen(self, command, when):
        name = "tests" if "--tests" in command else command[1]
        self.once.pop((name, when), lambda: None)()

    def __call__(self, command, cwd, env, what):
        self.happen(command, "before")
        given = Path(cwd, command[-1]).read_bytes() if command[1] in ("theorem", "verdict") else None
        done = super().__call__(command, cwd, env, what)
        if given is not None:
            out = Path(command[command.index("--output") + 1])
            out.write_bytes(given)
            exports = cargo_rattle._exports_of(out)
            if command[1] == "theorem":
                exports.parent.mkdir(parents=True, exist_ok=True)  # antt's cache folder beside the output
                exports.write_bytes(b"--@ interface {}\n")
        self.happen(command, "after")
        return done


class Two(ProveBase):
    def setUp(self):
        super().setUp()
        self.exec = Texts()
        patcher = mock.patch.object(cargo_rattle, "_prove_exec", self.exec)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        write(self.pkg / MAIN, OURS)
        self.lock, self.out = self.pkg / "target/prove.lock", self.pkg / "target/prove"
        self.program = self.out / "bin/app"

    def files(self):
        return {str(path): path.read_bytes() for path in self.out.rglob("*") if path.is_file()}

    def ways(self):
        """How a lock file goes away while a proof runs."""
        return {"the lock file": self.lock.unlink, "the target folder": lambda: shutil.rmtree(self.pkg / "target")}

    def refused(self, why):
        status, _, err = self.prove(self.pkg)
        self.assertEqual((status, self.exec.once), (EDITED, {}), err)
        self.assertIn(why, err)
        self.assertNotIn("Proved", err)


class OneHome(Two):
    """Both runs have the same folder of the user's."""

    def second_is_refused(self):
        status, _, err = self.prove(self.pkg)
        self.assertEqual(status, 1, err)
        self.assertIn("another `cargo rattle prove` is running", err)

    def test_a_second_run_is_refused_also_once_the_lock_file_is_gone(self):
        for step in ("interface", "bodies", "tests", "theorem", "verdict"):
            for way, remove in self.ways().items():
                with self.subTest(step=step, way=way):
                    self.exec.once[step, "before"] = lambda: (remove(), self.second_is_refused())
                    self.refused("target/prove.lock was removed or replaced")
        self.assertEqual(self.prove(self.pkg)[0], 0)  # no lock is left behind

    def test_control_without_the_second_lock_it_would_run(self):
        self.exec.once["theorem", "before"] = lambda: (self.lock.unlink(), self.second_is_refused())
        with mock.patch.object(cargo_rattle, "_outer_lock", lambda *_, **__: None), self.assertRaises(AssertionError):
            self.prove(self.pkg)

    def clean_is_refused(self):
        before = self.files()
        status, _, err = self.run_in(self.pkg, "clean")
        self.assertEqual(status, 1, err)
        self.assertIn("a `cargo rattle prove` is running with", err)
        self.assertEqual(self.files(), before)

    def test_clean_takes_no_folder_from_a_proof(self):
        for step in ("interface", "bodies", "tests", "theorem", "verdict"):
            with self.subTest(step):
                self.exec.once[step, "before"] = self.clean_is_refused
                self.assertEqual(self.prove(self.pkg)[0], 0)
                self.assertEqual((self.exec.once, self.program.read_text()), ({}, OURS))
        for removed in (False, True):  # with the folder gone, only the lock in the user's folder can tell
            self.exec.once["theorem", "before"] = lambda: (removed and shutil.rmtree(self.pkg / "target"), self.clean_is_refused())
            self.assertEqual(self.prove(self.pkg)[0], EDITED if removed else 0)
        self.assertEqual(self.run_in(self.pkg, "clean")[0], 0)
        self.assertFalse((self.pkg / "target").exists())

    def test_clean_forgets_what_prove_kept_also_where_target_is_gone(self):
        self.assertEqual(self.prove(self.pkg)[0], 0)
        kept = self.tmp / "home/.cache/cargo-rattle" / cargo_rattle.PROVE_CACHE_LEAF
        self.assertEqual(len(list(kept.iterdir())), 1)
        shutil.rmtree(self.pkg / "target")
        self.assertEqual(self.run_in(self.pkg, "clean")[0], 0)
        self.assertEqual(list(kept.iterdir()), [])

    def test_clean_makes_no_lock_for_a_project_that_was_never_proved(self):
        (self.pkg / "target/debug/.fingerprint").mkdir(parents=True)
        self.assertEqual(self.run_in(self.pkg, "clean")[0], 0)
        self.assertFalse((self.tmp / "home/.cache/cargo-rattle" / cargo_rattle.PROVE_LOCK_LEAF).exists())

    def test_another_project_at_the_same_path_is_not_kept_out(self):
        """As in two containers that share a home folder and call their projects the same."""
        away = self.work / "away"

        def exchange():
            self.pkg.rename(away)
            self.package(self.pkg, {"app": ("bin", ["std"], {})})
            status, _, err = self.prove(self.pkg)
            self.assertEqual(status, 0, err)
        self.exec.once["theorem", "after"] = exchange
        self.refused("target/prove.lock was removed or replaced")

    def test_a_home_whose_file_system_has_no_locks_keeps_nobody_from_proving(self):
        real, asked = fcntl.flock, []
        locks = self.tmp / "home/.cache/cargo-rattle/proof-locks"

        def flock(file, how):
            if any(os.path.samefile(file.fileno(), path) for path in locks.iterdir()):
                asked.append(how)
                raise OSError(errno.ENOLCK, os.strerror(errno.ENOLCK))
            return real(file, how)
        with mock.patch.object(fcntl, "flock", flock):
            status, _, err = self.prove(self.pkg)
        self.assertEqual((status, len(asked)), (0, 1), err)


class TwoHomes(Two):
    """The second run has a folder of the user's of its own, so only the lock in the target folder is common to both."""

    def another_run(self, text=THEIRS):
        """What a second `prove` does over TEXT, from its start to its end. The file is as before afterwards."""
        before = (self.pkg / MAIN).read_text()
        write(self.pkg / MAIN, text)
        with mock.patch.dict(os.environ, {cargo_rattle.RECORD_HOME_ENV: str(self.tmp / "home-of-the-other")}):
            status, _, err = self.prove(self.pkg)
        self.assertEqual((status, self.program.read_text()), (0, text), err)
        self.left = self.files()
        write(self.pkg / MAIN, before)

    def test_a_run_that_lost_its_folder_to_another_says_no(self):
        for step in ("interface", "bodies", "tests", "theorem", "verdict"):
            for when in ("before", "after"):
                for way, remove in self.ways().items():
                    with self.subTest(step=step, when=when, way=way):
                        self.exec.once[step, when] = lambda: (remove(), self.another_run())
                        self.refused("target/prove.lock was removed or replaced")
                        if when == "after":  # else the step still ran, and wrote over a file of the other run
                            self.assertEqual(self.files(), self.left)
                        self.assertEqual(self.program.read_text(), THEIRS)  # it was proved, so it stays

    def test_a_run_whose_lock_was_removed_says_no_even_if_it_is_alone(self):
        real = cargo_rattle.Prove.check_own
        for way, remove in self.ways().items():
            for step in ("interface", "bodies", "tests", "theorem", "verdict"):
                with self.subTest(step=step, way=way):
                    self.exec.once[step, "after"] = remove
                    self.refused("target/prove.lock was removed or replaced")
                    self.assertFalse(self.program.exists())
            with self.subTest("once the program is copied", way=way), \
                    mock.patch.object(cargo_rattle.Prove, "check_own", lambda job: (real(job), remove())):
                self.refused("target/prove.lock was removed or replaced")
                self.assertFalse(self.program.exists())
                self.assertFalse((self.out / "record.json").exists())
        self.assertEqual(self.prove(self.pkg)[0], 0)
        self.assertEqual(self.program.read_text(), OURS)

    def writes_its_theorem(self):
        """What an older run, which has lost its lock, may still do: its step ends."""
        (self.out / "crates/app/app.theorem").write_text(THEIRS)

    def test_a_run_whose_theorem_an_older_one_has_written_over_says_no(self):
        self.exec.once["verdict", "before"] = self.writes_its_theorem
        self.refused("target/prove/crates/app/app.theorem is not as this proof left it")
        self.assertFalse(self.program.exists())

    def test_a_run_with_a_file_of_an_older_one_in_its_folder_says_no(self):
        self.assertEqual(self.prove(self.pkg)[0], 0)
        made = [path.relative_to(self.pkg) for path in map(Path, self.files()) if path.name not in ("record.json", "kept")]
        self.assertEqual(sorted({path.suffix for path in made} - {""}), [".oantt", ".rt", ".rtb", ".rtc", ".rtg", ".rti", ".theorem", ".verdict"])
        real = cargo_rattle.Prove.check_unedited
        for path in made:
            with self.subTest(path), mock.patch.object(cargo_rattle.Prove, "check_unedited", lambda job: (
                    real(job), (self.pkg / path).write_text(THEIRS))):
                self.refused("%s is not as this proof left it" % path)
                self.assertFalse(self.program.exists())

    # --- the same with a check taken out: the wrong yes that it is there for

    def test_control_without_the_look_at_the_lock(self):
        self.exec.once["theorem", "before"] = lambda: (self.lock.unlink(), self.another_run())
        with mock.patch.object(cargo_rattle.Prove, "holds_lock", lambda job: True), \
                mock.patch.object(cargo_rattle.Prove, "check_own", lambda job: None):
            status, _, err = self.prove(self.pkg)
        self.assertEqual((status, self.program.read_text()), (0, THEIRS), err)

    def test_control_without_the_look_at_the_files(self):
        self.exec.once["verdict", "before"] = self.writes_its_theorem
        with mock.patch.object(cargo_rattle.Prove, "check_own", lambda job: None):
            status, _, err = self.prove(self.pkg)
        self.assertEqual((status, self.program.read_text()), (0, THEIRS), err)


class Whatever(Two):
    """Whatever the order of events, a run that says `Proved` made its program from the text that it read."""

    def clean(self):
        self.run_in(self.pkg, "clean")  # a proof that holds the lock refuses it, and nothing is removed then

    def second_proof_of_another_text(self, own_home):
        write(self.pkg / MAIN, THEIRS)
        env = {cargo_rattle.RECORD_HOME_ENV: str(self.tmp / "home-of-the-other")} if own_home else {}
        with mock.patch.dict(os.environ, env):
            self.prove(self.pkg)
        write(self.pkg / MAIN, OURS)  # the edit is undone (a checkout, an undo in the editor), so the sources look as they did

    def test_the_first_run_never_says_proved_over_the_program_of_another_text(self):
        ways = {"rm -r target": lambda: shutil.rmtree(self.pkg / "target"), "rm prove.lock": self.lock.unlink,
                "cargo rattle clean": self.clean}
        for own_home in (False, True):
            for step in ("interface", "bodies", "tests", "theorem", "verdict"):
                for when in ("before", "after"):
                    for way, remove in ways.items():
                        with self.subTest(own_home=own_home, step=step, when=when, way=way):
                            shutil.rmtree(self.pkg / "target", ignore_errors=True)
                            write(self.pkg / MAIN, OURS)
                            self.exec.once[step, when] = lambda: (remove(), self.second_proof_of_another_text(own_home))
                            status, _, err = self.prove(self.pkg)
                            self.exec.once.clear()
                            if status == 0:
                                self.assertEqual(self.program.read_text(), OURS, err)
                            else:
                                self.assertEqual(status, EDITED, err)


class Taking(Two):
    """The lock is taken on the file that has the name, also if the name was taken from the file just before."""

    @contextlib.contextmanager
    def unlinks_when_locked(self, times):
        real, removed = fcntl.flock, 0

        def flock(file, how):
            nonlocal removed
            if removed < times and self.lock.exists() and os.path.samefile(file.fileno(), self.lock):
                os.unlink(self.lock)
                removed += 1
            return real(file, how)
        with mock.patch.object(fcntl, "flock", flock):
            yield
        self.assertEqual(removed, times)

    def test_a_file_that_loses_its_name_before_it_is_locked_is_replaced_by_one_that_is_locked(self):
        seen = []
        self.exec.once["interface", "before"] = lambda: seen.append(self.prove(self.pkg)[:1] + (self.lock.exists(),))
        with self.unlinks_when_locked(1):
            status, _, err = self.prove(self.pkg)
        self.assertEqual(status, 0, err)
        self.assertEqual(seen, [(1, True)])  # a second `prove` meets the first, and the name is a file again

    def other_numbers(self):
        """A file system whose name has another inode than the open file, every time."""
        real = os.lstat

        def lstat(path, *args, **kwargs):
            st = real(path, *args, **kwargs)
            if str(path).endswith("prove.lock"):
                return os.stat_result((st.st_mode, st.st_ino + 1, st.st_dev) + tuple(st)[3:])
            return st
        return mock.patch.object(os, "lstat", lstat)

    def test_a_file_system_with_other_numbers_for_the_name_rests_on_the_second_lock(self):
        with self.other_numbers():
            status, _, err = self.prove(self.pkg)
            self.assertEqual((status, self.program.read_text()), (0, OURS), err)
            self.assertEqual(self.prove(self.pkg)[0], 0)  # and again, the lock of the first run is gone

    def test_a_run_that_rests_on_the_second_lock_keeps_another_run_out(self):
        seen = []
        self.exec.once["theorem", "before"] = lambda: seen.append(self.run_in(self.pkg, "clean")[0])
        with self.other_numbers():
            self.assertEqual(self.prove(self.pkg)[0], 0)
        self.assertNotEqual(seen, [0])  # `clean` was refused while the proof ran

    def test_without_a_second_lock_other_numbers_end_the_run_with_a_sentence_that_names_the_way_out(self):
        with self.other_numbers(), mock.patch.object(cargo_rattle, "_outer_lock", lambda *_, **__: None):
            status, _, err = self.prove(self.pkg)
        self.assertEqual(status, 1, err)
        self.assertIn("--target-dir", err)
        self.assertEqual(self.exec.calls, [])

    def test_a_name_that_is_taken_every_time_ends_the_run_with_a_sentence(self):
        with self.unlinks_when_locked(cargo_rattle._LOCK_TRIES), \
                mock.patch.object(cargo_rattle, "_outer_lock", lambda *_, **__: None):
            status, _, err = self.prove(self.pkg)
        self.assertEqual(status, 1, err)
        self.assertIn("was removed and made again every time it was locked", err)
        self.assertIn("--target-dir", err)
        self.assertEqual(self.exec.calls, [])


if __name__ == "__main__":
    unittest.main()

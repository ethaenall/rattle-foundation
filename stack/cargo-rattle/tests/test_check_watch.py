# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `cargo rattle check --message-format json`, the last line of `check`, and `cargo rattle watch`.

The compiler is the stand-in of test_build: it fails a step when a source file holds the word BAD, and says
where. `watch` is driven by a `sleep` that edits files and ends the session by raising KeyboardInterrupt,
so nothing here waits for a clock. Nothing needs the real compiler.

Run: python3 -m unittest discover -s tests -v
"""

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_build import Base, Fake, write
from test_cargo_rattle import SCRIPT, _cwd, cargo_rattle

ERROR = ("error: expected `u32`, found `bool`\n  --> src/main.rt:3:5\n   |\n3  |     BAD\n   |     ^^^\n\n"
         "found 1 error\n")


class Typo(Fake):
    """Fails `bodies` when a source file of the project says BAD (as many errors as it says BADs, at most 9)."""

    def __call__(self, command, cwd):
        if command[1] == "bodies":
            found = sum(p.read_text(encoding="utf-8").count("BAD") for p in Path(cwd).glob("src/**/*.rt"))
            if found:
                self.calls.append((list(command), Path(cwd)))
                text = "".join(ERROR.replace("found 1 error\n", "") for _ in range(found)) + "found %d errors\n" % found
                return 1, "", text
        return super().__call__(command, cwd)


def warning(line, name="x", what="warning"):
    return ("%s: unused variable: `%s` [unused_variables]\n --> src/main.rt:%d:9\n  |\n%d |     let %s = 1;\n"
            "  |         ^\n\n" % (what, name, line, line, name))


class Lints(Typo):
    """Its `lint` finds a warning on each line that says UNUSED, and an error on each that says DENIED. Like the real
    step, it writes to its output what it prints, and nothing when it fails."""

    refuses = None  # what `lint` says when it cannot run

    def __call__(self, command, cwd):
        if command[1] != "lint":
            return super().__call__(command, cwd)
        self.calls.append((list(command), Path(cwd)))
        if self.refuses:
            return 1, "", self.refuses
        lines = (Path(cwd) / command[-1]).read_text(encoding="utf-8").splitlines()
        said = "".join(warning(n, what="error" if "DENIED" in l else "warning")
                       for n, l in enumerate(lines, 1) if "UNUSED" in l or "DENIED" in l)
        if "DENIED" in "".join(lines):
            return 1, "", said + "found 1 error\n"
        said += "found %d warnings\n" % said.count("warning: ") if said else ""
        (Path(cwd) / command[command.index("--output") + 1]).write_bytes(said.encode("utf-8"))
        return 0, "", said


class Case(Base):
    def setUp(self):
        super().setUp()
        self.fake = Typo()
        mock.patch.object(cargo_rattle, "run_compiler", self.fake).start()
        self.folder = self.project()
        self.main = self.folder / "src/main.rt"

    def ns(self, **more):
        args = dict(manifest_path=None, compiler=str(self.compiler), features=[], all_features=False,
                    no_default_features=False, offline=False, locked=False, release=False, jobs=None, bin=None,
                    lib=False, target_dir=None, quiet=False, verbose=False, message_format="human", run=False,
                    test=False, prove=False, errors=3, color="auto", poll=50, prove_after=None)
        args.update(more)
        return argparse.Namespace(**args)

    def edit(self, text, path=None):
        (path or self.main).write_bytes(text.encode("utf-8"))

    def watch(self, script, **more):
        """Run a session. `script` is a list of actions, one for each look at the files; the session ends after the
        last. Returns (Watch, text shown, the exit code)."""
        out = io.StringIO()
        actions = list(script)
        w = cargo_rattle.Watch(self.ns(**more), out)

        def sleep(seconds):
            if seconds == cargo_rattle._WATCH_SETTLE:
                return
            if not actions:
                raise KeyboardInterrupt
            action = actions.pop(0)
            if action:
                action()

        w.sleep = sleep
        with _cwd(self.folder):
            code = w.run()
        return w, out.getvalue(), code


class CheckTests(Case):
    def test_the_last_line_says_nothing_was_proved_and_which_command_proves(self):
        code, _, err = self.run_in(self.folder, "check", "--compiler", str(self.compiler))
        self.assertEqual(code, 0, err)
        last = err.strip().splitlines()[-1]
        self.assertIn("nothing was proved", last)
        self.assertIn("checked its types, not its contracts", last)
        self.assertIn("`cargo rattle prove`", last)

    def test_a_failed_check_ends_with_that_line_too_and_exits_101(self):
        self.edit("fn main() {\n    BAD\n}\n")
        code, _, err = self.run_in(self.folder, "check", "--compiler", str(self.compiler))
        self.assertEqual(code, 101)
        self.assertIn("expected `u32`", err)
        self.assertIn("`cargo rattle prove`", err.strip().splitlines()[-1])

    def test_a_check_does_not_scan_the_package_for_its_functions(self):
        _, _, err = self.run_in(self.folder, "check", "--compiler", str(self.compiler))
        self.assertNotIn("of 2 functions", err)

    def test_json_has_one_line_for_an_error_and_a_last_line_that_says_nothing_was_proved(self):
        self.edit("fn main() {\n    BAD\n}\n")
        code, out, _ = self.run_in(self.folder, "check", "--compiler", str(self.compiler), "--message-format", "json")
        self.assertEqual(code, 101)
        lines = [json.loads(l) for l in out.splitlines()]
        self.assertEqual([l["reason"] for l in lines], ["error", "check-finished"])
        error, end = lines
        self.assertEqual((error["file"], error["line"], error["column"], error["severity"]), ("src/main.rt", 3, 5, "error"))
        self.assertEqual(error["version"], 1)
        self.assertIn("expected `u32`", error["message"])
        self.assertEqual((end["verdict"], end["proved"], end["errors"], end["exit_status"]), ("refused", False, 1, 101))

    def test_json_of_a_good_package_is_only_the_end(self):
        code, out, err = self.run_in(self.folder, "check", "--compiler", str(self.compiler), "--message-format", "json")
        self.assertEqual(code, 0, err)
        (end,) = [json.loads(l) for l in out.splitlines()]
        self.assertEqual((end["verdict"], end["proved"], end["errors"]), ("checks", False, 0))
        self.assertIn("nothing was proved", err.strip().splitlines()[-1])

    def test_json_of_a_check_that_could_not_run_says_failed(self):
        (self.folder / "Rattle.json").write_text("{", encoding="utf-8")
        code, out, err = self.run_in(self.folder, "check", "--compiler", str(self.compiler), "--message-format", "json")
        self.assertNotEqual(code, 0)
        self.assertIn("not readable", err)


class WarningTests(Case):
    def setUp(self):
        super().setUp()
        self.fake = Lints()
        mock.patch.object(cargo_rattle, "run_compiler", self.fake).start()
        self.edit("fn main() {\n    UNUSED\n    UNUSED\n}\n")

    def check(self, *more):
        return self.run_in(self.folder, "check", "--compiler", str(self.compiler), *more)

    def test_a_check_shows_the_warnings_of_lint_and_still_succeeds(self):
        code, _, err = self.check()
        self.assertEqual(code, 0, err)
        self.assertEqual(err.count("warning: unused variable: `x` [unused_variables]"), 2)
        self.assertIn(" --> src/main.rt:3:9", err)
        self.assertIn("found 2 warnings", err)
        self.assertLess(err.index("found 2 warnings"), err.index("Finished"))
        command, = self.fake.commands("lint")
        self.assertEqual(command[-1], "src/main.rt")
        self.assertEqual(command[command.index("--crate-name") + 1], "hello")

    def test_a_second_check_shows_them_again_and_runs_nothing(self):
        _, _, first = self.check()
        calls = len(self.fake.calls)
        code, _, err = self.check()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.fake.calls), calls)
        self.assertEqual(err.count("unused variable"), 2)
        self.edit("fn main() {\n    UNUSED\n}\n")
        self.assertEqual(self.check()[2].count("unused variable"), 1)
        self.edit("fn main() {\n}\n")
        self.assertNotIn("warning", self.check()[2])

    def test_a_file_that_somebody_else_wrote_is_not_shown_as_the_warnings(self):
        self.check()
        (self.folder / "target/check/hello.lints").write_text("warning: not from here\n", encoding="utf-8")
        _, _, err = self.check()
        self.assertNotIn("not from here", err)
        self.assertEqual(err.count("unused variable"), 2)

    def test_allow_leaves_them_out_and_does_not_run_lint(self):
        code, _, err = self.check("--warnings", "allow")
        self.assertEqual(code, 0)
        self.assertNotIn("unused", err)
        self.assertEqual(self.fake.commands("lint"), [])

    def test_deny_fails_and_shows_them_the_second_time_too(self):
        for more in ([], ["-q"]):
            code, _, err = self.check("--warnings", "deny", *more)
            self.assertEqual(code, 101)
            self.assertEqual(err.count("unused variable"), 2)
            self.assertIn("error: there are 2 warnings, and `--warnings deny`", err)
        self.edit("fn main() {\n}\n")
        self.assertEqual(self.check("--warnings", "deny")[0], 0)

    def test_quiet_hides_a_warning_and_not_one_that_is_denied(self):
        code, _, err = self.check("-q")
        self.assertEqual(code, 0)
        self.assertNotIn("unused", err)
        self.edit("fn main() {\n    DENIED\n}\n")
        code, _, err = self.check("-q")
        self.assertEqual(code, 101)
        self.assertIn("error: unused variable", err)

    def test_a_denied_lint_fails_the_check_each_time(self):
        self.edit("fn main() {\n    UNUSED\n    DENIED\n}\n")
        for _ in range(2):
            code, _, err = self.check()
            self.assertEqual(code, 101)
            self.assertIn("warning: unused variable", err)
            self.assertIn("error: unused variable", err)
            self.assertIn("could not compile `hello`", err)

    def test_a_crate_with_an_error_gets_no_warnings(self):
        self.edit("fn main() {\n    UNUSED\n    BAD\n}\n")
        code, _, err = self.check()
        self.assertEqual(code, 101)
        self.assertNotIn("unused", err)

    def test_a_lint_step_that_cannot_run_is_a_note_and_the_check_succeeds(self):
        self.fake.refuses = "error: unknown step `lint`\n"
        code, _, err = self.check()
        self.assertEqual(code, 0, err)
        self.assertIn("note: `rattle lint` could not run on `hello`", err)
        self.assertIn("unknown step", err)
        self.fake.refuses = None  # and nothing was kept of it
        self.assertEqual(self.check()[2].count("unused variable"), 2)

    def test_a_package_in_a_folder_of_yours_is_looked_at_and_a_downloaded_one_is_not(self):
        source = self.work / "extra"
        write(source / "Rattle.json", json.dumps({"name": "extra", "version": "1.2.3", "crates": {
            "extra": {"path": ".", "deps": ["std"]}}}))
        write(source / "src/lib.rt", "UNUSED\n")
        with _cwd(self.tmp):
            archive = self.tmp / cargo_rattle.pack_folder(source)[0]
        near = {"version": "1.2.3", "path": "../extra"}
        far = {"version": "1.2.3", "url": "file:///" + archive.resolve().as_posix().lstrip("/"),
               "sha256": cargo_rattle.sha256_file(archive)}
        for entry, looked_at in ((near, ["extra", "hello"]), (far, ["hello"])):
            manifest = json.loads((self.folder / "Rattle.json").read_text(encoding="utf-8"))
            manifest["packages"] = {"extra": entry}
            manifest["crates"]["hello"]["deps"] = ["std", "extra"]
            write(self.folder / "Rattle.json", json.dumps(manifest))
            shutil.rmtree(self.folder / "target", ignore_errors=True)
            self.fake.calls.clear()
            code, _, err = self.check()
            self.assertEqual(code, 0, err)
            self.assertEqual([c[c.index("--crate-name") + 1] for c in self.fake.commands("lint")], looked_at)

    def test_json_has_a_line_for_each_with_the_name_of_the_lint(self):
        code, out, _ = self.check("--message-format", "json")
        self.assertEqual(code, 0)
        first, second, end = [json.loads(l) for l in out.splitlines()]
        self.assertEqual((first["reason"], first["severity"], first["code"], first["line"]),
                         ("error", "warning", "unused_variables", 2))
        self.assertEqual(second["line"], 3)
        self.assertEqual((end["verdict"], end["errors"], end["warnings"], end["exit_status"]), ("checks", 0, 2, 0))
        code, out, _ = self.check("--message-format", "json", "--warnings", "deny")
        end = json.loads(out.splitlines()[-1])
        self.assertEqual((code, end["verdict"], end["errors"], end["warnings"]), (101, "refused", 1, 2))

    def test_watch_shows_them_below_a_check_that_is_ok_and_counts_them(self):
        w, shown, _ = self.watch([lambda: self.edit("fn main() {\n}\n")])
        first, last = shown.split("cargo rattle watch")[1:3]
        self.assertIn("check  ok", first)
        self.assertIn("not a proof  2 warnings", first)
        self.assertIn(" --> src/main.rt:2:9", first)
        self.assertNotIn("warning", last)
        self.edit("fn main() {\n    UNUSED\n}\n")
        self.assertNotIn("warning", self.watch([], warnings="allow")[1])


class WatchTests(Case):
    def test_the_first_screen_says_check_and_never_says_proved(self):
        w, shown, code = self.watch([])
        self.assertEqual(code, 0)
        self.assertIn("check  ok", shown)
        self.assertIn("not a proof", shown)
        self.assertIn("proof  ", shown)
        # The state of the proofs is read in a thread: on a busy machine it is on the first screen, else on the next one.
        deadline = time.time() + 10
        while w.proof["state"] == "looking" and time.time() < deadline:
            time.sleep(0.02)
        self.assertNotIn("PROVED", "\n".join([shown] + w.screen()).replace("NOT PROVED", ""))
        self.assertIn("stopped", shown)

    def test_an_error_shows_where_and_then_a_fix_shows_ok(self):
        bad = lambda: self.edit("fn main() {\n    BAD\n}\n")
        good = lambda: self.edit("fn main() {\n}\n")
        w, shown, _ = self.watch([bad, None, good])
        self.assertEqual(w.cycles, 3)
        self.assertIn("check  1 error", shown)
        self.assertIn("--> src/main.rt:3:5", shown)
        last = shown.rsplit("cargo rattle watch", 1)[1]
        self.assertIn("check  ok", last)
        self.assertNotIn("error", last.replace("check  ok", ""))

    def test_only_the_first_errors_are_shown_and_the_rest_is_counted(self):
        w, shown, _ = self.watch([lambda: self.edit("BAD\nBAD\nBAD\nBAD\nBAD\n")], errors=2)
        last = shown.rsplit("cargo rattle watch", 1)[1]
        self.assertIn("check  5 errors", last)
        self.assertEqual(last.count("--> src/main.rt"), 2)
        self.assertIn("3 more not shown", last)

    def test_two_saves_between_two_looks_are_one_cycle_with_the_last_text(self):
        def twice():
            self.edit("fn main() {\n    BAD\n}\n")
            self.edit("fn main() {\n    // fine\n}\n")
        w, shown, _ = self.watch([twice])
        self.assertEqual(w.cycles, 2)
        self.assertNotIn("1 error", shown)

    def test_a_save_by_rename_is_seen(self):
        def renamed():
            tmp = self.main.with_name("main.rt.tmp")
            tmp.write_bytes(b"fn main() {\n    BAD\n}\n")
            os.replace(tmp, self.main)
        w, shown, _ = self.watch([renamed])
        self.assertIn("check  1 error", shown)

    def test_a_save_with_the_same_size_in_the_same_second_is_seen(self):
        self.edit("fn main() {\n    AAA\n}\n")
        self.watch([])  # a first session, so that the file is the one that is watched
        times = os.stat(self.main).st_mtime_ns

        def same():
            self.edit("fn main() {\n    BAD\n}\n")
            os.utime(self.main, ns=(times, times))
        w, shown, _ = self.watch([same])
        self.assertIn("check  1 error", shown)

    def test_a_new_file_and_a_deleted_file_each_start_a_check(self):
        extra = self.folder / "src/extra.rt"
        w, _, _ = self.watch([lambda: self.edit("BAD\n", extra), lambda: extra.unlink()])
        self.assertEqual(w.cycles, 3)
        self.assertTrue(w.result.ok)

    def test_a_broken_manifest_is_shown_and_the_session_goes_on(self):
        manifest = self.folder / "Rattle.json"
        good = manifest.read_text(encoding="utf-8")
        w, shown, _ = self.watch([lambda: manifest.write_text("{", encoding="utf-8"), None,
                                  lambda: manifest.write_text(good, encoding="utf-8")])
        middle = " ".join(shown.split("cargo rattle watch")[2].split())
        self.assertIn("could not run", middle)
        self.assertIn("not readable", middle)
        self.assertTrue(w.result.ok)

    def test_a_second_watch_in_the_same_package_is_refused_and_a_first_that_ended_leaves_no_lock(self):
        with _cwd(self.folder):
            first = cargo_rattle.watch_lock(self.ns())
            with self.assertRaises(SystemExit) as caught:
                cargo_rattle.watch_lock(self.ns())
            self.assertIn("another `cargo rattle watch` is running in this package", str(caught.exception))
            first.close()
            cargo_rattle.watch_lock(self.ns()).close()  # the lock went with the file; nothing was removed by hand

    def test_a_link_or_a_pipe_in_the_place_of_the_lock_is_told(self):
        lock, elsewhere = self.folder / "target/watch.lock", self.tmp / "elsewhere"
        lock.parent.mkdir(exist_ok=True)
        makers = [lambda: os.symlink(elsewhere, lock)] + ([lambda: os.mkfifo(lock)] if hasattr(os, "mkfifo") else [])
        for make in makers:
            try:
                make()
            except OSError:
                self.skipTest("this system does not allow a link here")
            with _cwd(self.folder), self.assertRaises(SystemExit) as caught:
                cargo_rattle.watch_lock(self.ns())
            self.assertIn("watch.lock is ", str(caught.exception))
            lock.unlink()
        self.assertFalse(elsewhere.exists())

    def test_a_watch_in_another_target_folder_runs_beside_it(self):
        with _cwd(self.folder):
            first = cargo_rattle.watch_lock(self.ns())
            second = cargo_rattle.watch_lock(self.ns(target_dir=str(self.tmp / "other")))
            first.close()
            second.close()

    def test_a_save_while_the_check_runs_is_checked_at_once_and_only_the_last_state_is_shown(self):
        first = []

        def saving(command, cwd):
            done = self.fake(command, cwd)
            if command[1] == "bodies" and not first:
                first.append(1)
                self.edit("fn main() {\n    BAD\n}\n")  # saved by you while the compiler was running
            return done
        out = io.StringIO()
        w = cargo_rattle.Watch(self.ns(), out)
        w.sleep = lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt)
        with mock.patch.object(cargo_rattle, "run_compiler", saving), _cwd(self.folder):
            w.run()
        self.assertEqual(len(self.fake.commands("bodies")), 2)
        self.assertIn("check  1 error", out.getvalue())
        self.assertEqual(out.getvalue().count("cargo rattle watch"), 1)

    def test_a_new_dependency_in_rattle_json_is_checked_and_then_watched(self):
        extra = self.work / "extra"
        write(extra / "Rattle.json", json_text({"name": "extra", "version": "1.2.3", "crates": {
            "extra": {"path": ".", "deps": ["std"]}}}))
        write(extra / "src/lib.rt", "pub fn e() {}\n")
        manifest = self.folder / "Rattle.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["packages"] = {"extra": {"version": "1.2.3", "path": "../extra"}}
        data["crates"]["hello"]["deps"] = ["std", "extra"]
        before = len(self.fake.calls)
        w, shown, _ = self.watch([lambda: manifest.write_text(json_text(data), encoding="utf-8"), None,
                                  lambda: write(extra / "src/lib.rt", "BAD\n")])
        self.assertIn("extra", " ".join(c[0][c[0].index("--crate-name") + 1] for c in self.fake.calls[before:]))
        self.assertEqual(w.cycles, 3)
        ran = [c[0][c[0].index("--crate-name") + 1] for c in self.fake.calls[before:] if c[0][1] == "interface"]
        self.assertEqual(ran.count("extra"), 2)  # once for the new dependency, once for the edit that was saved in it

    def test_ctrl_c_in_the_middle_of_a_check_ends_cleanly_and_leaves_no_thread(self):
        before = threading.active_count()
        self.fake.fail_on = None
        original = self.fake.__call__

        def interrupt(command, cwd):
            raise KeyboardInterrupt
        out = io.StringIO()
        w = cargo_rattle.Watch(self.ns(), out)
        with mock.patch.object(cargo_rattle, "run_compiler", interrupt), _cwd(self.folder):
            code = w.run()
        self.assertEqual(code, 0)
        self.assertIn("stopped", out.getvalue())
        self.assertEqual(threading.active_count(), before)

    def test_without_a_terminal_there_are_no_colors_and_no_clearing(self):
        _, shown, _ = self.watch([lambda: self.edit("BAD\n")])
        self.assertNotIn("\x1b", shown)
        self.edit("fn main() {\n}\n")
        _, colored, _ = self.watch([], color="always")
        self.assertIn("\x1b[1;32m", colored)

    def test_a_dumb_terminal_gets_no_escape_sequences_even_if_it_is_a_terminal(self):
        out = mock.Mock(wraps=io.StringIO())
        out.isatty.return_value = True
        with mock.patch.dict(os.environ, {"TERM": "dumb"}):
            w = cargo_rattle.Watch(self.ns(), out)
        self.assertFalse(w.clear)
        self.assertFalse(w.color)

    def test_json_has_the_lines_of_a_check_for_each_cycle_and_a_last_line(self):
        out = io.StringIO()
        w, _, _ = self.watch([lambda: self.edit("BAD\n")], message_format="json")
        # the session wrote to its own stream; run again to read it
        out = io.StringIO()
        actions = [lambda: self.edit("BAD\n")]
        w = cargo_rattle.Watch(self.ns(message_format="json"), out)

        def sleep(seconds):
            if seconds == cargo_rattle._WATCH_SETTLE:
                return
            if not actions:
                raise KeyboardInterrupt
            actions.pop(0)()
        w.sleep = sleep
        self.edit("fn main() {\n}\n")
        with _cwd(self.folder):
            w.run()
        lines = [json.loads(l) for l in out.getvalue().splitlines()]
        finished = [l for l in lines if l["reason"] == "check-finished"]
        self.assertEqual([(l["cycle"], l["verdict"]) for l in finished], [(1, "checks"), (2, "refused")])
        self.assertTrue(all(l["proved"] is False for l in finished))
        self.assertEqual(lines[-1]["reason"], "watch-stopped")
        self.assertIn("error", [l["reason"] for l in lines])

    def test_the_proof_line_says_not_proved_for_a_package_that_was_never_proved(self):
        w, shown, _ = self.watch([])
        deadline = time.time() + 10
        while w.proof["state"] == "looking" and time.time() < deadline:
            time.sleep(0.02)
        w.show()
        self.assertEqual(w.proof["state"], "never")
        text = " ".join(w.screen()[-3:])
        self.assertIn("NOT PROVED", text)
        self.assertIn("`cargo rattle prove`", text)

    def test_a_function_that_changed_since_the_proof_is_named_and_one_without_a_contract_is_not(self):
        w, _, _ = self.watch([])
        deadline = time.time() + 10
        while w.proof["state"] == "looking" and time.time() < deadline:
            time.sleep(0.02)
        project = w.result.project
        report = cargo_rattle.status_report(project, cargo_rattle.target_dir(project, w.args))
        w.proved_hashes = cargo_rattle._function_hashes(project, report)
        text = self.main.read_text(encoding="utf-8")
        self.edit(text.replace("x + x\n}", "x + x + 0\n}").replace('println!("Hello', 'println!("Hi'))
        w._scan(w.scan_id, project)
        self.assertEqual(w.proof["state"], "stale")
        self.assertEqual(w.proof["changed"], ["hello::double"])
        self.assertIn("changed since the proof: hello::double", w._proof_line())

    def test_a_proof_line_never_calls_a_check_a_proof(self):
        w, _, _ = self.watch([])
        w.proof = {"state": "stale", "why": "x", "changed": [], "unproved": 1}
        self.assertNotIn("PROVED", w._proof_line().replace("NOT PROVED", ""))
        w.result.ok = False
        self.assertIn("not looked at", w._proof_line())

    def test_looking_at_300_files_is_quick(self):
        for i in range(300):
            write(self.folder / ("src/m%d.rt" % i), "fn f() {}\n")
        roots = cargo_rattle.watch_roots(cargo_rattle.load_project(self.ns()) if False else self._project())
        start = time.perf_counter()
        for _ in range(10):
            cargo_rattle.watch_snapshot(roots)
        # A wall that only a real fault breaks: a busy runner takes about 0.1 s here, so the limit is ten times that
        self.assertLess((time.perf_counter() - start) / 10, 1.0)

    def _project(self):
        with _cwd(self.folder):
            return cargo_rattle.load_project(self.ns())


class ScreenTests(Case):
    """What the screen is made of, for a window of any size."""

    def session(self, text, width, height):
        self.edit(text)
        w, _, _ = self.watch([])
        w.width, w.height = (lambda: width), (lambda: height)
        return w

    def test_the_screen_is_never_higher_than_the_terminal(self):
        w = self.session("BAD\nBAD\nBAD\nBAD\nBAD\n", 80, 12)
        lines = w.screen()
        self.assertLessEqual(len(lines), 11)
        self.assertIn("check  5 errors", lines[1])
        self.assertTrue(lines[-1].startswith("proof"))
        self.assertIn("more not shown", "\n".join(lines))

    def test_the_first_error_is_always_there_even_in_a_very_small_window(self):
        lines = self.session("BAD\n", 80, 6).screen()
        self.assertIn("expected `u32`", "\n".join(lines))

    def test_a_narrow_window_keeps_the_words_and_the_mark_that_points_at_the_error(self):
        code = "pub fn a_function_with_a_name_that_goes_on_and_on_and_on(first: u32, second: u32) -> u32 { true }"
        at = code.index("true")
        block = ["error: expected `u32`, found `bool`", "  --> src/main.rt:17:%d" % (at + 1), "   |",
                 "17 | " + code, "   | " + " " * at + "^^^^"]
        for width in (40, 60, 80):
            lines = cargo_rattle._fit_block(block, width)
            for line in lines:
                self.assertLessEqual(cargo_rattle._cells(line), width, line)
            code_line, mark_line = lines[3], lines[4]
            self.assertEqual(code_line[mark_line.index("^"):][:4], "true", (code_line, mark_line))  # the mark is under the word

    def test_a_good_check_says_not_a_proof_in_a_window_of_40_columns(self):
        w = self.session("fn main() {\n}\n", 40, 20)
        self.assertIn("not a proof", w.screen()[1])
        self.assertLessEqual(max(cargo_rattle._cells(l) for l in w.screen()), 40)

    def test_wide_and_combining_characters_count_as_the_cells_they_take(self):
        self.assertEqual(cargo_rattle._cells("\u65e5\u672c"), 4)
        self.assertEqual(cargo_rattle._cells("gr\u00f6\u00dfe"), 5)
        self.assertEqual(cargo_rattle._cells("o\u0308"), 1)
        self.assertLessEqual(cargo_rattle._cells(cargo_rattle._fit("\u65e5" * 30, 21)), 21)

    def test_each_draw_goes_over_the_old_screen_and_never_blanks_it(self):
        out = mock.Mock(wraps=io.StringIO())
        out.isatty.return_value = True
        with mock.patch.dict(os.environ, {"TERM": "xterm"}), mock.patch.object(cargo_rattle, "_enable_vt", return_value=True):
            w = cargo_rattle.Watch(self.ns(), out)
        text = io.StringIO()
        w.out = text
        w.result = cargo_rattle.CheckResult()
        w.result.ok = True
        w.proof = {"state": "unknown"}
        w.show()
        drawn = text.getvalue()
        self.assertTrue(drawn.startswith("\x1b[H"))
        self.assertNotIn("\x1b[2J", drawn)
        self.assertTrue(drawn.endswith("\x1b[J"))


class PhaseTests(Case):
    def test_a_command_beside_the_watch_is_ended_by_cancel_with_its_children(self):
        code = "import subprocess,sys,time;subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);time.sleep(60)"
        phase = cargo_rattle._Phase("run", [sys.executable, "-c", code], self.folder).start()
        time.sleep(0.5)
        start = time.perf_counter()
        phase.cancel()
        self.assertLess(time.perf_counter() - start, 8)
        self.assertIsNotNone(phase.proc.poll())

    def test_a_command_that_runs_too_long_is_stopped_and_says_so(self):
        phase = cargo_rattle._Phase("run", [sys.executable, "-c", "import time;time.sleep(60)"], self.folder, 0.3).start()
        self.assertTrue(phase.done.wait(10))
        self.assertTrue(phase.timed_out)

    def test_run_shows_the_output_and_status_of_the_program_and_a_save_stops_it(self):
        out = io.StringIO()
        w = cargo_rattle.Watch(self.ns(run=True), out)
        script = "print('hello from the program');import time;time.sleep(0.2)"
        w._command = lambda *words, flags=True: [sys.executable, "-c", script]
        steps = [None]

        def sleep(seconds):
            if seconds == cargo_rattle._WATCH_SETTLE:
                return
            time.sleep(0.4)
            w.tick()
            if not steps:
                raise KeyboardInterrupt
            steps.pop()
        w.sleep = sleep
        with _cwd(self.folder):
            w.run()
        shown = out.getvalue()
        self.assertIn("run    ended with status 0", shown)
        self.assertIn("hello from the program", shown)

    def test_nothing_is_left_running_after_ctrl_c(self):
        out = io.StringIO()
        w = cargo_rattle.Watch(self.ns(run=True), out)
        w._command = lambda *words, flags=True: [sys.executable, "-c", "import time;time.sleep(60)"]

        def sleep(seconds):
            if seconds == cargo_rattle._WATCH_SETTLE:
                return
            raise KeyboardInterrupt
        w.sleep = sleep
        with _cwd(self.folder):
            w.run()
        self.assertEqual(w.phases, {})
        self.assertEqual([t for t in threading.enumerate() if t.name.startswith("Thread") and not t.daemon
                          and t is not threading.main_thread()], [])


class ForeignTextTests(Case):
    """What others wrote (a program's output, a compiler message, a file name) never reaches the terminal as a
    control sequence, and a cut never leaves a color open."""

    ESC = "\x1b"

    def shown(self, result=None, lines=None, color="never", width=60):
        w = cargo_rattle.Watch(self.ns(color=color), io.StringIO())
        res = result or cargo_rattle.CheckResult()
        if result is None:
            res.ok = True
        w.result, w.title = res, "hello v0.1.0"
        if lines is not None:
            phase = cargo_rattle._Phase("run", [], self.folder)
            phase.lines, phase.status, phase.seconds = lines, 0, 0.1
            phase.done.set()
            w.phases = {"run": phase}
        with mock.patch.object(cargo_rattle.shutil, "get_terminal_size", lambda *_: os.terminal_size((width + 1, 24))):
            return w.screen()

    def test_an_escape_sequence_in_the_output_of_the_program_is_dropped(self):
        lines = self.shown(lines=["ok \x1b]0;a title\x07\x1b[2J\x1b[31mred\r", "tab\there \x9b31m \x00"])
        text = "\n".join(lines)
        self.assertNotIn(self.ESC, text)
        for bad in ("\x07", "\r", "\x00", "\x9b"):
            self.assertNotIn(bad, text)
        self.assertIn("tab\there", text)  # a tab stays
        self.assertIn("red", text)

    def test_an_escape_sequence_in_a_file_name_or_a_message_is_dropped(self):
        res = cargo_rattle.CheckResult()
        res.problem = "no such file: x" + self.ESC + "[2Jy.rt"
        res.blocks = [{"severity": "error", "rendered": "error: in " + self.ESC + "]0;pwned\x07z.rt\n  | bad\x1b[H\n",
                       "message": "m", "file": "z.rt", "line": 1, "column": 1}]
        self.assertNotIn(self.ESC, "\n".join(self.shown(res)))
        self.assertIn("x[2Jy.rt", "\n".join(self.shown(res)))

    def test_a_package_name_with_an_escape_is_dropped_from_the_title(self):
        w = cargo_rattle.Watch(self.ns(color="never"), io.StringIO())
        w.result, w.title = cargo_rattle.CheckResult(), "evil" + self.ESC + "[2J v1"
        w.result.ok = True
        self.assertNotIn(self.ESC, "\n".join(w.screen()))

    def test_a_cut_never_falls_inside_a_color_and_leaves_none_open(self):
        long_line = "error: " + "w" * 200
        res = cargo_rattle.CheckResult()
        res.blocks = [{"severity": "error", "rendered": long_line + "\n", "message": "m", "file": "a.rt", "line": 1,
                       "column": 1}]
        for width in range(40, 70):
            lines = self.shown(res, color="always", width=width)
            for line in lines:
                bare = cargo_rattle._OUR_SGR.sub("", line)
                self.assertNotIn(self.ESC, bare, line)  # no sequence is cut, none is foreign
                self.assertLessEqual(len(bare), width, line)
                opens = len(cargo_rattle._OUR_SGR.findall(line)) - 2 * line.count(self.ESC + "[0m")
                self.assertLessEqual(opens, 0, line)  # every color that was opened is closed


class ProofWordsTests(Case):
    """`watch` says what `status` says: a function that is proved up to assumptions is not called proved."""

    SUMMARY = {"proved": 3, "proved-up-to": 2, "unproved": 0, "no-contract": 1, "foreign": 2, "not-compiled": 0,
               "tests": 0}

    def scanned(self, summary):
        w = cargo_rattle.Watch(self.ns(color="never"), io.StringIO())
        w.result = cargo_rattle.CheckResult()
        w.result.ok, w.title = True, "hello v0.1.0"
        report = {"summary": summary, "crates": [], "assumptions": []}
        with mock.patch.object(cargo_rattle, "status_report", lambda *a, **k: report), \
                mock.patch.object(cargo_rattle, "target_dir", lambda *a: self.folder / "target"), \
                mock.patch.object(cargo_rattle, "_function_hashes", lambda *a: {}):
            w._scan(w.scan_id, None)
        return w

    def test_a_count_that_has_functions_up_to_assumptions_says_so(self):
        w = self.scanned(self.SUMMARY)
        self.assertEqual((w.proof["functions"], w.proof["up_to"]), (5, 2))
        line = [l for l in w.screen() if l.startswith("proof")][0]
        self.assertIn("5 functions, 2 of them proved up to assumptions", line)

    def test_a_count_with_none_up_to_assumptions_says_nothing_of_them(self):
        w = self.scanned(dict(self.SUMMARY, **{"proved-up-to": 0}))
        line = [l for l in w.screen() if l.startswith("proof")][0]
        self.assertIn("3 functions", line)
        self.assertNotIn("assumptions", line)

    def test_after_the_proof_of_the_watch_itself_the_counts_come_from_the_files(self):
        w = self.scanned(self.SUMMARY)
        w.proof = {"state": "proved", "functions": None, "up_to": 0, "seconds": 1.0}
        report = {"summary": self.SUMMARY, "crates": [], "assumptions": []}
        with mock.patch.object(cargo_rattle, "status_report", lambda *a, **k: report), \
                mock.patch.object(cargo_rattle, "target_dir", lambda *a: self.folder / "target"):
            w._count_proved(w.scan_id, None)
        self.assertEqual((w.proof["functions"], w.proof["up_to"]), (5, 2))


class ClockTests(Case):
    def test_files_with_a_time_ahead_of_our_clock_do_not_make_twenty_checks(self):
        future = time.time() + 86400
        for path in self.folder.rglob("*.rt"):
            os.utime(path, (future, future))
        w, shown, _ = self.watch([None])
        self.assertEqual(len(self.fake.commands("bodies")), 1)

    def test_a_save_during_the_check_is_still_checked_again(self):
        first = []

        def saving(command, cwd):
            done = self.fake(command, cwd)
            if command[1] == "bodies" and not first:
                first.append(1)
                self.edit("fn main() {\n    BAD\n}\n")
                future = time.time() + 86400
                os.utime(self.main, (future, future))
            return done
        out = io.StringIO()
        w = cargo_rattle.Watch(self.ns(), out)
        w.sleep = lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt)
        with mock.patch.object(cargo_rattle, "run_compiler", saving), _cwd(self.folder):
            w.run()
        self.assertEqual(len(self.fake.commands("bodies")), 2)


class DocsTests(unittest.TestCase):
    def test_the_readme_names_each_line_of_the_json_and_each_word_of_the_screen(self):
        readme = (Path(SCRIPT).parent / "README.md").read_text(encoding="utf-8")
        for word in ("check-finished", "proof-state", "run-finished", "test-finished", "watch-stopped", '"proved": false',
                     "cargo rattle watch", "NOT PROVED"):
            self.assertIn(word, readme)


def json_text(data):
    return json.dumps(data)


if __name__ == "__main__":
    unittest.main()

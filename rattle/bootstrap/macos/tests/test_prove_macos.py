#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""When prove_macos.py and prove_packages.py may reuse checked files, with a stub in place of the compiler: no build,
any Unix.

    python3 -B -m unittest discover -s rattle/bootstrap/macos/tests -p "test_*.py"
"""
import concurrent.futures
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prove_macos  # noqa: E402
import prove_packages  # noqa: E402

# Each step notes what it finds in its folder of checked files, and leaves a file there and its output. The first step whose
# name is in the file `pause` waits there until there is a file `go`.
STUB = r"""#!{python}
import json, sys, time
from pathlib import Path
step, output, here = sys.argv[1], Path(sys.argv[sys.argv.index("--output") + 1]), Path(__file__).parent
folder = output if step == "logic" else Path(f"{{output}}.cache")
found = sorted(it.name for it in folder.iterdir()) if folder.is_dir() else []
with (here / "calls").open("a") as calls:
    print(json.dumps([step, found]), file=calls)
pause = here / "pause"
if pause.exists() and pause.read_text() == step:
    pause.rename(here / "paused")
    while here.exists() and not (here / "go").exists():
        time.sleep(0.01)
folder.mkdir(exist_ok=True)
(folder / "Lib.oantt").write_text("checked")
if step != "logic":
    output.write_text(step)
elif (here / "rebuild").exists():
    (here / {library!r}).write_text("rebuilt meanwhile")
sys.exit((here / "fail").exists())
"""
EMPTY, LEFT = [], ["Lib.oantt"]


@unittest.skipUnless(os.name == "posix", "the stub is a script with a #! line")
class Reuse(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.compiler, self.library = self.folder / "rattle", self.folder / prove_macos.LIBRARY
        self.compiler.write_text(STUB.format(python=sys.executable, library=prove_macos.LIBRARY))
        self.compiler.chmod(0o755)
        self.library.write_text("library one")
        self.logic = self.folder / "logic"
        self.logic.mkdir()
        (self.logic / "Lib.antt").write_text("module one")
        libs = mock.patch.object(prove_macos, "collect_logic_libraries", lambda: [("std", self.logic)])
        libs.start()
        self.addCleanup(libs.stop)

    def run_script(self, work="work", output=None):
        prove_macos.prove_standalone(self.compiler, self.folder / "demo.rt", "demo", self.folder / "out" / (output or work),
                                     self.folder / work, self.folder / "cache", 1, "arm64-macos")

    def calls(self):
        return [json.loads(it) for it in (self.folder / "calls").read_text().splitlines()]

    def prove(self):
        """One run, and the steps that it took, each with what it found in its folder of checked files."""
        (self.folder / "calls").unlink(missing_ok=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.run_script()
        return self.calls()

    def until(self, done, what):
        end = time.monotonic() + 30
        while not done():
            self.assertLess(time.monotonic(), end, what)
            time.sleep(0.01)

    def prove_two(self, step, works=("one", "two"), between=lambda: None, output=None):
        """Two runs at once, and the steps that they took. The first stands still in `step`, `between` is called, and the
        second starts. The first goes on when the second says that it waits."""
        (self.folder / "calls").unlink(missing_ok=True)
        (self.folder / "pause").write_text(step)

        with contextlib.redirect_stdout(io.StringIO()) as said, concurrent.futures.ThreadPoolExecutor(2) as pool:
            try:
                first = pool.submit(self.run_script, works[0], output)
                self.until((self.folder / "paused").exists, f"the first run did not come to {step}")
                between()
                second = pool.submit(self.run_script, works[1], output)
                self.until(lambda: second.done() or "waiting for another run" in said.getvalue(),
                           "the second run did not wait")
                self.assertFalse(second.done(), "the second run did not wait")
            finally:
                (self.folder / "go").touch()
            first.result()
            second.result()
        return self.calls()

    def replace(self, file, old, new):
        """Another build of the same size and with the same times."""
        before, text = file.stat(), file.read_text()
        self.assertEqual((len(old), text.count(old)), (len(new), 1))
        file.write_text(text.replace(old, new))
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual((file.stat().st_size, file.stat().st_mtime_ns), (before.st_size, before.st_mtime_ns))

    ALL = [["logic", EMPTY], ["theorem", EMPTY], ["verdict", EMPTY]]

    def test_a_second_run_reuses_the_logic_and_no_steps_cache(self):
        self.assertEqual(self.prove(), self.ALL)
        self.assertEqual(self.prove(), self.ALL[1:])

    def test_another_library_has_the_logic_checked_from_nothing(self):
        self.prove()
        self.replace(self.library, "library one", "library two")
        self.assertEqual(self.prove(), self.ALL)
        self.assertEqual(self.prove(), self.ALL[1:])

    def test_another_program_has_the_logic_checked_from_nothing(self):
        self.prove()
        self.replace(self.compiler, "import json, sys, time", "import sys, json, time")
        self.assertEqual(self.prove(), self.ALL)

    def test_an_edit_of_the_logic_has_it_checked_from_nothing(self):
        self.prove()
        (self.logic / "Lib.antt").write_text("module two")
        self.assertEqual(self.prove(), self.ALL)

    def test_a_marker_of_an_earlier_version_counts_for_nothing(self):
        self.prove()
        st = self.compiler.stat()
        (self.folder / "cache" / ".logic_checked_ok").write_text(f"{st.st_size}:{st.st_mtime_ns}\n")
        self.assertEqual(self.prove(), self.ALL)

    def test_a_refused_logic_is_checked_again(self):
        fail = self.folder / "fail"
        fail.touch()
        with self.assertRaisesRegex(RuntimeError, "logic failed"):
            self.prove()
        fail.unlink()
        self.assertEqual(self.prove(), self.ALL)

    def test_a_refusal_by_another_library_leaves_the_first_one_nothing(self):
        self.prove()
        fail = self.folder / "fail"
        fail.touch()
        self.replace(self.library, "library one", "library two")
        with self.assertRaisesRegex(RuntimeError, "logic failed"):
            self.prove()
        fail.unlink()
        self.replace(self.library, "library two", "library one")
        self.assertEqual(self.prove(), self.ALL)

    def test_a_folder_that_is_gone_is_made_again(self):
        self.prove()
        shutil.rmtree(self.folder / "cache" / "checked_linux_logic")
        self.assertEqual(self.prove(), self.ALL)

    def test_the_list_of_the_logics_sources_counts_as_it_stands(self):
        self.prove()
        hashes = self.folder / "cache" / "linux_logic.hashes"
        before = hashes.read_text()
        hashes.write_text("std another list\n")
        self.assertEqual(self.prove(), self.ALL)
        self.assertEqual(hashes.read_text(), before)
        # and a list that is right again says nothing about what the folder was checked from
        (self.logic / "Lib.antt").write_text("module two")
        hashes.write_text(prove_macos.gs.hash_library("std", self.logic))
        self.assertEqual(self.prove(), self.ALL)

    def test_a_second_run_waits_for_the_logic_and_reuses_it(self):
        self.assertEqual(self.prove_two("logic"), [*self.ALL, *self.ALL[1:]])

    def test_the_logic_is_not_taken_from_a_run_that_uses_it(self):
        for step in ("theorem", "verdict"):
            with self.subTest(step=step):
                self.prove()
                for file in ("go", "paused"):
                    (self.folder / file).unlink(missing_ok=True)
                old, new = ("one", "two") if "one" in self.library.read_text() else ("two", "one")
                rebuild = lambda: self.replace(self.library, f"library {old}", f"library {new}")  # noqa: E731
                self.assertEqual(self.prove_two(step, between=rebuild), [*self.ALL[1:], *self.ALL])

    def test_two_runs_that_reuse_the_logic_go_side_by_side(self):
        self.prove()
        (self.folder / "pause").write_text("theorem")
        timer = threading.Timer(30, (self.folder / "go").touch)
        with contextlib.redirect_stdout(io.StringIO()) as said, concurrent.futures.ThreadPoolExecutor(1) as pool:
            try:
                first = pool.submit(self.run_script, "one")
                self.until((self.folder / "paused").exists, "the first run did not come to theorem")
                timer.start()  # (or a second run that does wait would never end)
                self.run_script("two")
                self.assertFalse((self.folder / "go").exists() or first.done(), "the second run waited")
            finally:
                timer.cancel()
                (self.folder / "go").touch()
            first.result()
        self.assertNotIn("waiting", said.getvalue())

    def test_two_runs_that_both_want_the_logic_alone_get_it_in_turn(self):
        with contextlib.ExitStack() as stack, contextlib.redirect_stdout(io.StringIO()):
            files = [stack.enter_context((self.folder / ".lock").open("a")) for _ in range(2)]
            for file in files:
                prove_macos.take_lock(file, shared=True)
            turns = []

            def alone(number):
                prove_macos.take_lock(files[number], shared=False)
                turns.append(number)
                files[number].close()

            runs = [threading.Thread(target=alone, args=(number,), daemon=True) for number in range(2)]
            for run in runs:
                run.start()
            for run in runs:
                run.join(30)
            self.assertEqual(sorted(turns), [0, 1], "two runs wait for each other")

    def test_two_runs_with_one_theorem_file_take_turns(self):
        self.prove()
        self.assertEqual(self.prove_two("theorem", ("one", "one")), [*self.ALL[1:], *self.ALL[1:]])

    def test_two_runs_with_one_output_take_turns(self):
        self.prove()
        self.assertEqual(self.prove_two("verdict", output="program"), [*self.ALL[1:], *self.ALL[1:]])

    def test_the_output_is_not_the_theorem_file(self):
        with self.assertRaisesRegex(RuntimeError, "path of its theorem file"):
            self.run_script(output=self.folder / "work" / "demo.theorem")

    def test_a_step_that_outlives_its_run_keeps_the_logic(self):
        code = f"""if True:
            import sys
            from pathlib import Path
            sys.path.insert(0, {str(Path(prove_macos.__file__).parent)!r})
            import prove_macos
            at = Path({str(self.folder)!r})
            prove_macos.collect_logic_libraries = lambda: [("std", at / "logic")]
            prove_macos.prove_standalone(at / "rattle", at / "demo.rt", "demo", at / "out/one", at / "one", at / "cache", 1, "arm64-macos")
        """
        old, new = "one", "two"
        for step in ("logic", "theorem", "verdict"):
            with self.subTest(step=step):
                for file in ("go", "paused"):
                    (self.folder / file).unlink(missing_ok=True)
                (self.folder / "pause").write_text(step)
                killed = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.DEVNULL)
                with contextlib.redirect_stdout(io.StringIO()) as said, concurrent.futures.ThreadPoolExecutor(1) as pool:
                    try:
                        self.until((self.folder / "paused").exists, f"the first run did not come to {step}")
                        killed.kill()
                        killed.wait()
                        self.replace(self.library, f"library {old}", f"library {new}")
                        second = pool.submit(self.run_script, "two")
                        self.until(lambda: second.done() or "waiting for another run" in said.getvalue(),
                                   "the second run did not wait")
                        self.assertFalse(second.done(), "the second run did not wait for the step")
                    finally:
                        killed.kill()
                        killed.wait()
                        (self.folder / "go").touch()
                    second.result()
                self.assertEqual(self.calls()[-3:], self.ALL)
                old, new = new, old

    def test_a_library_that_is_rebuilt_during_the_check_leaves_no_marker(self):
        rebuild = self.folder / "rebuild"
        rebuild.touch()
        with self.assertRaisesRegex(RuntimeError, "changed while"):
            self.prove()
        rebuild.unlink()
        self.assertEqual(self.prove(), self.ALL)

    def test_without_the_library_nothing_runs(self):
        self.prove()
        self.library.unlink()
        with mock.patch.object(sys, "platform", "darwin"), self.assertRaises(FileNotFoundError):
            self.prove()
        self.assertFalse((self.folder / "calls").exists())

    def test_on_linux_the_library_may_be_part_of_the_program(self):
        with mock.patch.object(sys, "platform", "linux"):
            both = prove_macos.compiler_identity(self.compiler)
            self.library.unlink()
            alone = prove_macos.compiler_identity(self.compiler)
        self.assertEqual((len(both.splitlines()), len(alone.splitlines())), (2, 1))
        self.assertTrue(both.startswith(alone))

    def package_words(self):
        return ["prove_packages.py", "library/core", "--rattle", str(self.compiler), "--work", str(self.folder / "packages"),
                "--logic-cache", str(self.folder / "cache")]

    def prove_package(self):
        with self.assertRaises(SystemExit) as end:
            prove_packages.main()
        self.assertEqual(end.exception.code, 0)

    def test_a_package_reuses_the_logic(self):
        self.prove()
        (self.folder / "calls").unlink()
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(sys, "argv", self.package_words()):
            self.prove_package()
        calls = self.calls()
        self.assertIn(["theorem", EMPTY], calls)
        self.assertNotIn("logic", [step for step, _ in calls])

    def test_the_logic_is_not_taken_from_a_package_that_uses_it(self):
        self.prove()
        program = self.run_script
        self.run_script = lambda work, output: self.prove_package() if work == "package" else program(work, output)
        rebuild = lambda: self.replace(self.library, "library one", "library two")  # noqa: E731
        with mock.patch.object(sys, "argv", self.package_words()):
            calls = self.prove_two("theorem", ("package", "two"), between=rebuild)
        self.assertEqual(calls[-3:], self.ALL)
        self.assertNotIn("logic", [step for step, _ in calls[:-3]])

    def test_two_runs_with_one_work_folder_take_turns(self):
        self.prove()
        self.run_script = lambda work, output: self.prove_package()
        with mock.patch.object(sys, "argv", self.package_words()):
            calls = self.prove_two("theorem")
        self.assertEqual(calls[:len(calls) // 2], calls[len(calls) // 2:])
        self.assertEqual([found for _, found in calls], [EMPTY] * len(calls))

    def test_a_packages_step_that_outlives_its_run_keeps_the_logic(self):
        self.prove()
        (self.folder / "pause").write_text("theorem")
        code = f"""if True:
            import sys
            from pathlib import Path
            sys.path.insert(0, {str(Path(prove_macos.__file__).parent)!r})
            import prove_macos, prove_packages
            prove_macos.collect_logic_libraries = lambda: [("std", Path({str(self.logic)!r}))]
            sys.argv = {self.package_words()!r}
            prove_packages.main()
        """
        killed = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.DEVNULL)
        with contextlib.redirect_stdout(io.StringIO()) as said, concurrent.futures.ThreadPoolExecutor(1) as pool:
            try:
                self.until((self.folder / "paused").exists, "the run did not come to theorem")
                killed.kill()
                killed.wait()
                self.replace(self.library, "library one", "library two")
                second = pool.submit(self.run_script, "two")
                self.until(lambda: second.done() or "waiting for another run" in said.getvalue(), "the second run did not wait")
                self.assertFalse(second.done(), "the second run did not wait for the step")
            finally:
                killed.kill()
                killed.wait()
                (self.folder / "go").touch()
            second.result()
        self.assertEqual(self.calls()[-3:], self.ALL)


if __name__ == "__main__":
    unittest.main()

"""The shortcuts of stack/controls.py: what stack/test.sh rebuilds for one control.

A control plants one bug, and the test run that must catch it rebuilds only the
crates the bug can reach. These tests pin that choice down with a stand-in for
rustc that only writes down what it was asked to build.
"""
import contextlib
import importlib.util
import io
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

STACK = Path(__file__).resolve().parents[2] / "stack"
FAKE_RUSTC = """#!/bin/sh
# Writes down "KIND crate_name" and an output file that does nothing. A library that it is given has to be there,
# and "KIND crate_name" in FAIL does not build. With "run crate_name" in FAIL the tests build and fail. "KIND crate_name"
# in SLOW (a list with | between) takes a second, and so do its tests with "run crate_name". STEPS notes what starts and ends. Tests pass only with the library of their crate beside them. A test program lists two tests and
# says that one passed and one is ignored; "FAULT crate_name" in LEFT_OUT makes it or the list of its files wrong.
kind=bin; name=; out=; src=; files=/dev/null
while [ $# -gt 0 ]; do
  case $1 in
    --test) kind=test ;;
    --crate-type) shift; [ "$1" = rlib ] && kind=rlib ;;
    --crate-name) shift; name=$1 ;;
    --extern) shift; [ -e "${1#*=}" ] || { echo "no ${1#*=}" >&2; exit 1; } ;;
    -o) shift; out=$1 ;;
    --emit) shift; files=${1#*dep-info=} ;;
    */src/*.rs) src=$1 ;;
  esac
  shift
done
echo "$kind $name" >> "$BUILT"
echo "start $kind $name" >> "$STEPS"
trap 'echo "end $kind $name" >> "$STEPS"' EXIT
case "|$SLOW|" in *"|$kind $name|"*) sleep 1 ;; esac
if [ "$kind $name" = "$FAIL" ]; then echo "error: $FAIL" >&2; exit 1; fi
needs=; [ "$SLOW" ] && [ $kind = test ] && needs="[ -e '$(dirname "$out")/lib$name.rlib' ] || exit 9"
status=0; [ "run $name" = "$FAIL" ] && status=101
if [ $kind = test ]; then
  for file in "${src%/*}"/*.rs; do
    [ "${file##*/} $name" = "$LEFT_OUT" ] || echo "$file:"
  done > "$files"
fi
result="1 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.00s"
case $LEFT_OUT in
  "a test $name") result="1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s" ;;
  "a filter $name") result="1 passed; 0 failed; 0 ignored; 0 measured; 1 filtered out; finished in 0.00s" ;;
esac
result="test result: ok. $result"
[ "the result $name" = "$LEFT_OUT" ] && result=
cat > "$out" <<EOF
#!/bin/sh
if [ "\\$1" = --list ]; then
  printf 'one: test\\ntwo: test\\n\\n2 tests, 0 benchmarks\\n'
  exit
fi
echo "start run $name" >> "$STEPS"
$needs
if [ "run $name" = "$HANG" ]; then
  echo "test hangs_for_good has been running for over 60 seconds"
  echo \\$\\$ > "$STEPS.pid"
  exec sleep 300
fi
case "|$SLOW|" in *"|run $name|"*) sleep 1 ;; esac
echo "end run $name" >> "$STEPS"
if [ $status -eq 0 ]; then echo "$result"; fi
exit $status
EOF
chmod +x "$out"
"""


def load_controls():
    spec = importlib.util.spec_from_file_location("stack_controls", STACK / "controls.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def crate_graph():
    """{folder: (crate name, [dependency crate names])}, as test.sh lists them."""
    text = (STACK / "test.sh").read_text()
    return {folder: (name, [d for d in deps.split(",") if d])
            for folder, name, deps in re.findall(r'^  "([^:"]+):([^:"]+):([^"]*)"$', text, re.M)}


def reach(graph, folder):
    """The folders whose code a crate is built from: itself and its dependencies."""
    by_name = {name: f for f, (name, _) in graph.items()}
    seen, todo = set(), [folder]
    while todo:
        f = todo.pop()
        if f not in seen:
            seen.add(f)
            todo += [by_name[d] for d in graph[f][1]]
    return seen


CONTROLS_PER_PART = 300


class EveryControlIsReachable(unittest.TestCase):
    def test_each_control_changes_a_crate_that_its_test_is_built_from(self):
        graph = crate_graph()
        for crate, path, *_ in load_controls().CONTROLS:
            self.assertIn(crate, graph, f"{path}: {crate} is not a crate of test.sh")
            self.assertIn(path.split("/")[0], reach(graph, crate),
                          f"{path} changes code that the tests of {crate} are not built from")


@unittest.skipIf(sys.platform == "win32", "test.sh runs in bash with symbolic links")
class WhatTestShBuilds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "bin").mkdir()
        rustc = root / "bin" / "rustc"
        rustc.write_text(FAKE_RUSTC)
        rustc.chmod(rustc.stat().st_mode | stat.S_IEXEC)
        # The script and an empty source file for each crate: nothing looks at more of the sources.
        for folder in crate_graph():
            (root / "stack" / folder / "src").mkdir(parents=True)
            (root / "stack" / folder / "src" / "lib.rs").touch()
        (root / "stack" / "test.sh").write_bytes((STACK / "test.sh").read_bytes())
        self.root = root
        self.log = root / "built"

    def run_test_sh(self, *args, out="out", **env):
        # One at a time, so that what is built comes in the order of the list.
        env = {"STACK_JOBS": "1", "FAIL": "", "SLOW": "", "LEFT_OUT": "", "HANG": "", **env}
        self.log.write_text("")
        (self.root / "steps").write_text("")
        result = subprocess.run(
            ["bash", str(self.root / "stack" / "test.sh"), *args], capture_output=True, text=True,
            env=dict(os.environ, PATH=f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                     BUILT=str(self.log), STEPS=str(self.root / "steps"), STACK_OUT=str(self.root / out), **env))
        built = [tuple(line.split()) for line in self.log.read_text().splitlines()]
        return result, built

    def shown(self, result):
        return re.findall(r"^== (.*)$", result.stdout, re.M)

    def plant(self, old, new):
        """Changes the copy of test.sh that this test runs."""
        script = self.root / "stack" / "test.sh"
        text = script.read_text()
        self.assertEqual(text.count(old), 1, old)
        script.write_text(text.replace(old, new))

    def clean_build(self):
        result, built = self.run_test_sh(out="clean", STACK_BUILD_ONLY="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({kind for kind, _ in built}, {"rlib"}, "a clean build runs no tests")
        return {name for _, name in built}

    def test_only_the_named_crates_and_what_they_use_are_built(self):
        result, built = self.run_test_sh("ui-state", "http")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(built, [("rlib", "ui"), ("rlib", "ui_state"), ("test", "ui_state"),
                                 ("rlib", "http"), ("test", "http")])

    def test_all_crates_are_built_and_tested_without_names(self):
        result, built = self.run_test_sh()
        self.assertEqual(result.returncode, 0, result.stderr)
        graph = crate_graph()
        self.assertEqual({n for k, n in built if k == "rlib"}, {name for name, _ in graph.values()})
        self.assertEqual({n for k, n in built if k == "test"}, {name for name, _ in graph.values()})

    def test_builds_side_by_side_do_the_same_and_wait_for_the_libraries_they_use(self):
        one, built = self.run_test_sh(out="one")
        many, side = self.run_test_sh(out="many", STACK_JOBS="8")
        self.assertEqual((many.returncode, many.stdout, many.stderr), (0, one.stdout, one.stderr))
        self.assertEqual(sorted(side), sorted(built))
        self.assertEqual(self.shown(many), list(crate_graph()))

    def test_what_fails_ends_the_run_after_all_that_comes_before_it(self):
        folders = list(crate_graph())
        for fail, jobs, shown in (("rlib json", "8", "ws"), ("test json", "1", "ws"), ("run json", "8", "json"), ("rlib no_panic", "8", None)):
            result, _ = self.run_test_sh(STACK_JOBS=jobs, FAIL=fail)
            wanted = (101, "") if fail.startswith("run") else (1, f"error: {fail}\n")
            self.assertEqual((result.returncode, result.stderr), wanted, fail)
            before = folders[:folders.index(shown) + 1] if shown else []
            self.assertEqual(self.shown(result), before, fail)

    def test_tests_wait_for_the_library_of_their_own_crate(self):
        # some of ui's tests read libui.rlib
        result, _ = self.run_test_sh("ui", STACK_JOBS="8", SLOW="rlib ui")
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_nothing_runs_beside_the_tests_of_a_crate_that_needs_the_machine(self):
        crates = re.search('^ALONE="(.*)"$', (self.root / "stack" / "test.sh").read_text(), re.M)[1].split()
        self.assertIn("bindgen", crates)
        runs = [([], f"run {crate}", crate) for crate in crates]
        # json's tests can start when foreign is built, and so can crypto, which uuid needs
        runs.append((["json", "uuid"], "rlib foreign|run json", "json"))
        for named, slow, crate in runs:
            result, _ = self.run_test_sh(*named, STACK_JOBS="8", SLOW=slow)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            steps, running = (self.root / "steps").read_text().splitlines(), set()
            for step in steps:
                what, _, step = step.partition(" ")
                if what == "start":
                    self.assertFalse(running and f"run {crate}" in running | {step}, f"{step} beside {running}")
                    running.add(step)
                else:
                    running.remove(step)

    def alive(self, pid):
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(state) and not state.startswith("Z")

    def stop_a_hung_run(self, send, number, read=True):
        """Starts test.sh on tests that hang, stops it with `send`, and checks that they ended with it. With `read`
        false, nobody reads what the script says. -> its exit status and its output."""
        pid_file = self.root / "steps.pid"
        pid_file.unlink(missing_ok=True)
        env = dict(os.environ, PATH=f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                   BUILT=str(self.log), STEPS=str(self.root / "steps"), STACK_OUT=str(self.root / "out"),
                   STACK_JOBS="2", FAIL="", SLOW="", LEFT_OUT="", HANG="run ui")
        with open(self.root / "said", "w+") as said:
            out = said if read else subprocess.PIPE
            script = subprocess.Popen(
                ["bash", str(self.root / "stack" / "test.sh"), "ui"], env=env, stdout=out, stderr=out,
                start_new_session=True, preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
            if not read:
                script.stdout.close()
                script.stderr.close()
            pid = None
            try:
                until = time.monotonic() + 60
                while not (pid_file.exists() and pid_file.read_text().strip()):
                    self.assertLess(time.monotonic(), until, "the tests never started")
                    time.sleep(0.05)
                pid = int(pid_file.read_text())
                send(script.pid, number)
                status = script.wait(timeout=30)
                until = time.monotonic() + 10
                while self.alive(pid) and time.monotonic() < until:
                    time.sleep(0.05)
                self.assertFalse(self.alive(pid), "the test program outlived the script")
            finally:
                if pid and self.alive(pid):
                    os.kill(pid, signal.SIGKILL)
                if script.poll() is None:
                    script.kill()
                    script.wait()
            said.seek(0)
            return status, said.read()

    def test_a_stopped_run_names_what_had_not_ended_and_ends_it(self):
        # Ctrl+C in a terminal reaches the whole process group; a time limit sends SIGTERM to the script.
        for send, number, wanted in ((os.killpg, signal.SIGINT, 130), (os.kill, signal.SIGTERM, 143)):
            status, output = self.stop_a_hung_run(send, number)
            self.assertEqual(status, wanted)
            self.assertIn("test.sh: unfinished: run ui,", output)
            self.assertIn("hangs_for_good", output)

    def test_a_stopped_run_ends_its_tests_when_nobody_reads_its_report(self):
        # `test.sh | tee log`: Ctrl+C ends tee too, and the report then goes to a closed pipe.
        status, _ = self.stop_a_hung_run(os.kill, signal.SIGTERM, read=False)
        self.assertEqual(status, 143)

    def test_a_run_that_fails_by_itself_reports_no_unfinished_step(self):
        # ui's tests end a second after they start and are one short, while http's still hang
        result, _ = self.run_test_sh("ui", "http", STACK_JOBS="4", SLOW="run ui", LEFT_OUT="a test ui", HANG="run http")
        pid = int((self.root / "steps.pid").read_text())
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertNotIn("unfinished", result.stderr)
        self.assertFalse(self.alive(pid), "the test program outlived the script")

    def test_a_crate_that_uses_a_later_one_is_an_error(self):
        self.plant('"json:json:"', '"json:json:csv"')
        result, built = self.run_test_sh(STACK_JOBS="8")
        self.assertEqual((result.returncode, built), (1, []))
        self.assertIn("json uses csv, which is not listed before it", result.stderr)

    def test_a_number_of_jobs_that_is_none_is_an_error(self):
        for jobs in ("0", "-1", "x", "08"):
            result, built = self.run_test_sh("http", STACK_JOBS=jobs)
            self.assertEqual((result.returncode, built), (2, []), jobs)

    def left_out(self, message, *args, **env):
        result, _ = self.run_test_sh(*args, STACK_JOBS="4", **env)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(message, result.stderr)

    def test_a_test_program_that_runs_fewer_tests_than_it_lists_is_an_error(self):
        self.left_out("csv has 2 tests, and its run ended with 1", LEFT_OUT="a test csv")
        self.left_out("csv has 2 tests, and its run ended with too few", LEFT_OUT="a filter csv")
        # as when a test calls exit(0)
        self.left_out("csv has 2 tests, and its run ended with no result", "csv", LEFT_OUT="the result csv")

    def test_a_test_program_that_never_starts_is_an_error(self):
        self.plant('      "$out/$name-tests" -q\n', '      [ "$name" = csv ] || "$out/$name-tests" -q\n')
        self.left_out("csv has 2 tests, and its run ended with no result")

    def test_a_lost_log_is_an_error(self):
        step = 'do_step "${steps[n]}" > "$logs/$n.out" 2> "$logs/$n.err" 3>&- || status=$?\n'
        self.plant(step, step + '      [ "$kind $name" != "run csv" ] || : > "$logs/$n.out"\n')
        self.left_out("csv has 2 tests, and its run ended with no result")
        self.plant('|| : > "$logs/$n.out"\n', '|| rm "$logs/$n.out"\n')
        self.left_out("No such file or directory")

    def test_a_crate_that_is_forgotten_is_an_error(self):
        # by the script where it makes the steps, where it runs them, and by the list itself
        steps = '    steps+=("test:$folder:$name:$deps" "run:$folder:$name:$name")\n'
        self.plant(steps, '    [ "$folder" = csv ] ||' + steps)
        self.left_out("the tests of csv did not run")
        self.left_out("the tests of csv did not run", "json", "csv")
        self.plant('[ "$folder" = csv ] ||', "")
        self.plant("n < last && running", "n < last - 2 && running")
        self.left_out("not run: test:stablehlo:stablehlo: run:stablehlo:stablehlo:stablehlo")
        self.plant("n < last - 2 && running", "n < last && running")
        self.plant('  "csv:csv:"\n', "")
        self.left_out("the tests of csv did not run")

    def test_a_file_of_tests_that_is_not_compiled_is_an_error(self):
        self.folder("csv", {"src/more.rs": "#[test]\nfn a_test() {}\n"})
        self.assertEqual(self.run_test_sh("csv")[0].returncode, 0)
        self.left_out("the tests of csv/src/more.rs are not compiled", LEFT_OUT="more.rs csv")
        # a file without tests may be left out, as those for another system are
        self.folder("csv", {"src/more.rs": ""})
        self.assertEqual(self.run_test_sh("csv", LEFT_OUT="more.rs csv")[0].returncode, 0)
        # Cargo runs what is in tests/, this script does not
        self.folder("csv", {"tests/more.rs": "#[test]\nfn a_test() {}\n"})
        self.left_out("the tests of csv/tests/more.rs are not compiled", "csv")

    def test_only_the_changed_crate_and_what_uses_it_are_rebuilt(self):
        self.clean_build()
        # session uses crypto and server, and server uses http: a change in http
        # reaches session through server, and crypto is taken from the clean build.
        # (session's own library is not built: no crate that this run builds uses it, and nothing reads it.)
        result, built = self.run_test_sh("session", STACK_REUSE=str(self.root / "clean"), STACK_DIRTY="http")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(built, [("rlib", "http"), ("rlib", "server"), ("test", "session")])
        self.assertTrue((self.root / "out" / "libcrypto.rlib").is_symlink())
        self.assertFalse((self.root / "out" / "libhttp.rlib").is_symlink())

    def folder(self, name, files):
        """A crate folder with the given files, as {'src/main.rs': text}."""
        for path, text in files.items():
            target = self.root / "stack" / name / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)

    def test_the_library_of_the_crate_under_test_is_built_only_for_what_reads_it(self):
        self.clean_build()
        reuse = {"STACK_REUSE": str(self.root / "clean"), "STACK_DIRTY": "http"}
        # Nothing reads it: a control builds the tests and not the library.
        result, built = self.run_test_sh("http", **reuse)
        self.assertEqual((result.returncode, built), (0, [("test", "http")]), result.stderr)
        # A test that opens the .rlib (ui and rpc do) needs it.
        self.folder("http", {"src/tests.rs": 'let lib = out.join("libhttp.rlib");'})
        result, built = self.run_test_sh("http", **reuse)
        self.assertEqual((result.returncode, built), (0, [("rlib", "http"), ("test", "http")]), result.stderr)
        (self.root / "stack" / "http" / "src" / "tests.rs").unlink()
        # A crate that is also a program builds it against its library.
        self.folder("http", {"src/main.rs": "fn main() {}"})
        result, built = self.run_test_sh("http", **reuse)
        self.assertEqual((result.returncode, built), (0, [("rlib", "http"), ("test", "http"), ("bin", "http")]), result.stderr)

    def test_the_library_of_a_crate_that_another_crate_builds_on_is_always_built(self):
        self.clean_build()
        # server is a dependency of session, so session's run builds server's library whatever reads it.
        result, built = self.run_test_sh("session", STACK_REUSE=str(self.root / "clean"), STACK_DIRTY="server")
        self.assertIn(("rlib", "server"), built)
        self.assertIn(("test", "session"), built)
        # two named crates: the first one's library is built, the second may use it
        result, built = self.run_test_sh("server", "session", STACK_REUSE=str(self.root / "clean"), STACK_DIRTY="server")
        self.assertEqual(built.count(("rlib", "server")), 1, built)

    def test_a_full_run_builds_every_library_of_the_crates_it_tests(self):
        result, built = self.run_test_sh("http")
        self.assertEqual(built, [("rlib", "http"), ("test", "http")])

    def test_a_named_crate_that_the_change_cannot_reach_is_an_error_not_a_pass(self):
        self.clean_build()
        result, built = self.run_test_sh("server", STACK_REUSE=str(self.root / "clean"), STACK_DIRTY="json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("does not reach server", result.stderr)
        self.assertNotIn(("test", "server"), built)

    def test_a_reuse_without_a_changed_folder_is_an_error_for_the_named_crate(self):
        self.clean_build()
        result, built = self.run_test_sh("http", STACK_REUSE=str(self.root / "clean"))
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(("test", "http"), built)


class Parts(unittest.TestCase):
    def test_the_parts_of_a_run_are_all_of_it_and_no_control_is_in_two(self):
        module = load_controls()
        controls = module.CONTROLS
        for parts in range(1, 8):
            seen = [c for part in range(1, parts + 1) for c in module.shard(controls, part, parts)]
            self.assertEqual(sorted(map(id, seen)), sorted(map(id, controls)), f"{parts} parts")

    def test_each_control_is_in_one_batch_and_a_batch_is_of_one_crate(self):
        module = load_controls()
        controls = module.CONTROLS
        batches = module.batches(controls)
        self.assertEqual(sorted(number for batch in batches for number in batch), list(range(len(controls))))
        for batch in batches:
            self.assertEqual(len({controls[number][0] for number in batch}), 1)
            self.assertLessEqual(len(batch), 25)

    def test_a_smaller_batch_is_still_of_one_crate_and_holds_each_control_once(self):
        module = load_controls()
        controls = module.CONTROLS
        for most in (1, 7, 25):
            batches = module.batches(controls, most)
            self.assertEqual(sorted(number for batch in batches for number in batch), list(range(len(controls))))
            self.assertTrue(all(len(batch) <= most and len({controls[n][0] for n in batch}) == 1 for batch in batches))

    def test_a_part_that_cannot_be_run_is_an_error_not_an_empty_run(self):
        for value in ("0/2", "3/2", "1/0", "x", "2", "1/2/3", ""):
            result = subprocess.run([sys.executable, "-B", str(STACK / "controls.py"), "--shard", value],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, f"--shard {value!r}: {result.stdout}{result.stderr}")
        result = subprocess.run([sys.executable, "-B", str(STACK / "controls.py"), "--shard"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)

    def test_the_workflow_runs_every_part_through_one_key_of_a_matrix(self):
        workflow = (STACK.parent / ".github" / "workflows" / "ci.yml").read_text()
        job = re.search(r"^  stack-controls:\n(.*?)^  \w", workflow, re.M | re.S).group(1)
        # job-total counts every job of the matrix, so a second key would make parts of it.
        keys = re.search(r"^      matrix:\n((?:        .*\n)+)", job, re.M).group(1)
        self.assertEqual(re.findall(r"^        (\w+):", keys, re.M), ["part"], keys)
        self.assertIn('--shard "$PART/$PARTS"', job)
        self.assertIn("PARTS: ${{ strategy.job-total }}", job)
        self.assertIn("fail-fast: false", job)

    def test_the_matrix_has_a_part_for_the_controls_in_scope(self):
        # The matrix comes from tools/ci/plan.py through stack_scope.py: one part for every
        # PART_SECONDS of measured control time, so it grows with the list by itself.
        workflow = (STACK.parent / ".github" / "workflows" / "ci.yml").read_text()
        job = re.search(r"^  stack-controls:\n(.*?)^  \w", workflow, re.M | re.S).group(1)
        self.assertIn("part: ${{ fromJSON(needs.plan.outputs.stack_parts) }}", job)
        sys.path.insert(0, str(STACK.parent / "tools" / "ci"))
        import stack_scope
        count = len(load_controls().CONTROLS)
        per_part = stack_scope.PER_PART
        for n in (1, count, 2 * count + 7):
            self.assertGreaterEqual(len(stack_scope.parts(n, per_part)), -(-n // per_part), n)
        # a part of controls must fit the job's time limit with room to spare
        self.assertLessEqual(per_part * stack_scope.SECONDS_PER_CONTROL, 25 * 60 * 0.6)


@unittest.skipIf(sys.platform == "win32", "controls.py copies the stack with symbolic links")
class TheCleanBuildOfARun(unittest.TestCase):
    def test_builds_the_crates_of_the_controls_it_runs_and_not_the_whole_stack(self):
        module = load_controls()
        calls = []

        def fake_run(command, **kwargs):
            calls.append((command, kwargs.get("env", {})))
            return subprocess.CompletedProcess(command, 0, "", "")

        real, argv = module.subprocess.run, sys.argv
        module.subprocess.run = fake_run
        sys.argv = ["controls.py", "http", "json"]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                module.main()
        finally:
            module.subprocess.run, sys.argv = real, argv
        clean = [command for command, env in calls if env.get("STACK_BUILD_ONLY")]
        self.assertEqual(len(clean), 1)
        self.assertEqual(clean[0][1:], ["http", "json"])
        # with no names, every crate that has a control
        calls.clear()
        sys.argv = ["controls.py", "--shard", "1/40"]
        module.subprocess.run = fake_run
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                module.main()
        finally:
            module.subprocess.run, sys.argv = real, argv
        clean = [command for command, env in calls if env.get("STACK_BUILD_ONLY")]
        ignored = module.IGNORED.get(sys.platform, set())
        mine = module.shard([c for c in module.CONTROLS if not ignored.intersection(module.tests_of(c))], 1, 40)
        self.assertEqual(clean[0][1:], sorted({c[0] for c in mine}))
        self.assertLess(len(clean[0][1:]), len({c[0] for c in module.CONTROLS}))



class RunPassesTheChangedFolder(unittest.TestCase):
    def test_a_control_rebuilds_from_its_changed_folder_and_the_clean_build(self):
        module = load_controls()
        seen = {}

        def fake_run(command, env, **kwargs):
            seen.update(command=command, env=env)
            return subprocess.CompletedProcess(command, 0, "", "")

        with tempfile.TemporaryDirectory() as work:
            (Path(work) / "ui" / "src").mkdir(parents=True)
            (Path(work) / "ui" / "src" / "diff.rs").write_text("let a = 1;")
            real = module.subprocess.run
            module.subprocess.run = fake_run
            try:
                module.run(("ui-server", "ui/src/diff.rs", "a = 1", "a = 2", "a_test"), work, "/clean")
            finally:
                module.subprocess.run = real
            self.assertEqual(Path(work, "ui", "src", "diff.rs").read_text(), "let a = 1;")
        self.assertEqual(seen["command"][1:], ["ui-server"])
        self.assertEqual(seen["env"]["STACK_DIRTY"], "ui")
        self.assertEqual(seen["env"]["STACK_REUSE"], "/clean")

    def test_an_interrupted_run_starts_no_further_control(self):
        module = load_controls()
        started = []

        def fake_control(control, work, clean):
            started.append(control)
            if len(started) == 1:
                raise KeyboardInterrupt
            time.sleep(0.2)

        real_run, real_control, real_argv = module.subprocess.run, module.run, sys.argv
        module.subprocess.run = lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "", "")
        module.run, sys.argv = fake_control, ["controls.py", "postgres"]
        try:
            with mock.patch.dict(os.environ, STACK_JOBS="1"), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(KeyboardInterrupt):
                    module.main()
        finally:
            module.subprocess.run, module.run, sys.argv = real_run, real_control, real_argv
        # (the one that was interrupted, and at most one that the worker had already taken up)
        self.assertLessEqual(len(started), 2)

if __name__ == "__main__":
    unittest.main()

# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""free_night.py, and the two workflows that use it (nightly-fuzz.yml, nightly-packages.yml). No network, no compiler."""
import datetime
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import free_night as F  # noqa: E402
import workflow_rules as W  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FUZZ = (ROOT / ".github/workflows/nightly-fuzz.yml").read_text(encoding="utf-8")


def done(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, stdout=out, stderr=err)


def table(same=8, differs=0, o3=2):
    text = f"\nseeds 0..7; 1 of the programs panic under rustc\n  baseline {'same':9} {same}\n"
    if differs:
        text += f"  baseline {'differs':9} {differs}\n"
    return text + f"  -O3      {'same':9} {o3}\n"


class Seeds(unittest.TestCase):
    def test_each_date_and_shard_has_a_range_of_its_own(self):
        starts = {F.seed_start(datetime.date(2026, 12, 23) + datetime.timedelta(days=d), s) for d in range(40) for s in range(F.SHARDS)}
        self.assertEqual(len(starts), 40 * F.SHARDS)
        ordered = sorted(starts)
        self.assertTrue(all(b - a >= F.STRIDE for a, b in zip(ordered, ordered[1:])))

    def test_the_same_date_gives_the_same_seeds(self):
        day = datetime.date(2027, 1, 5)
        self.assertEqual(F.seed_start(day, 3), F.seed_start(day, 3))
        self.assertNotEqual(F.seed_start(day, 3), F.seed_start(day + datetime.timedelta(days=1), 3))

    def test_a_shard_that_does_not_exist_is_refused(self):
        for shard in (-1, F.SHARDS):
            with self.assertRaises(ValueError):
                F.seed_start(datetime.date(2026, 12, 23), shard)

    def test_a_chunk_keeps_the_rhythm_of_the_o3_builds(self):
        self.assertEqual(F.CHUNK % F.O3_EVERY, 0)
        self.assertEqual(F.O3_EVERY, 4)
        self.assertEqual(F.CHUNK % F.WHOLE_EVERY, 0)


class Queue(unittest.TestCase):
    def runs(self, paths, code=0):
        return lambda cmd, **kw: done(code, json.dumps(paths))

    def test_the_nights_own_runs_do_not_count(self):
        own = ("nightly-fuzz.yml", "nightly-packages.yml")
        paths = [".github/workflows/nightly-fuzz.yml", ".github/workflows/ci.yml", ".github/workflows/nightly-packages.yml", ".github/workflows/ci.yml"]
        self.assertEqual(F.waiting_runs("o/r", own, self.runs(paths)), 2)
        self.assertEqual(F.waiting_runs("o/r", ("nightly-fuzz.yml",), self.runs([".github/workflows/xnightly-fuzz.yml"])), 1)

    def test_the_night_gives_way_at_the_limit_and_not_below(self):
        self.assertFalse(F.give_way(3, 4))
        self.assertTrue(F.give_way(4, 4))
        go, said = F.say_queue("o/r", ("a.yml",), 2, self.runs(["x/ci.yml", "x/ci.yml"]))
        self.assertFalse(go)
        self.assertIn("gives way", said)

    def test_a_question_that_github_does_not_answer_is_said_and_the_night_goes_on(self):
        go, said = F.say_queue("o/r", ("a.yml",), 1, lambda cmd, **kw: done(1))
        self.assertTrue(go)
        self.assertIn("did not say", said)
        self.assertIsNone(F.waiting_runs("o/r", ("a.yml",), lambda cmd, **kw: done(0, "not json")))


class Release(unittest.TestCase):
    def test_the_newest_published_release_wins_and_a_draft_is_never_taken(self):
        releases = [{"tag_name": "draft", "draft": True, "published_at": "2027-01-01T00:00:00Z"},
                    {"tag_name": "old", "draft": False, "published_at": "2026-12-22T00:00:00Z"},
                    {"tag_name": "new", "draft": False, "published_at": "2026-12-26T00:00:00Z"},
                    {"tag_name": "unpublished", "draft": False, "published_at": None}]
        self.assertEqual(F.pick_release(releases)["tag_name"], "new")
        self.assertIsNone(F.pick_release([releases[0]]))

    def test_the_sums_come_from_the_published_list(self):
        a, b = "a" * 64, "b" * 64
        text = f"{a}  rattle-x86_64-linux.tar.xz\n{b} *rattle-x86_64-windows.zip\nnot a line\n"
        self.assertEqual(F.parse_sums(text), {"rattle-x86_64-linux.tar.xz": a, "rattle-x86_64-windows.zip": b})

    def test_the_facts_name_both_packages_and_a_missing_sum_is_an_error(self):
        gh = lambda cmd, **kw: done(0, json.dumps([{"tag_name": "v1", "draft": False, "published_at": "2026-12-26T00:00:00Z"}]))  # noqa: E731
        sums = ("c" * 64 + "  rattle-x86_64-linux.tar.xz\n" + "d" * 64 + "  rattle-x86_64-windows.zip\n").encode()
        facts = F.release_facts("o/r", gh, lambda url: sums)
        self.assertEqual((facts["tag"], facts["linux_sha256"], facts["windows_sha256"]), ("v1", "c" * 64, "d" * 64))
        self.assertTrue(facts["linux_url"].endswith("/v1/rattle-x86_64-linux.tar.xz"))
        with self.assertRaises(RuntimeError):
            F.release_facts("o/r", gh, lambda url: b"")

    def test_only_github_addresses_are_fetched(self):
        with self.assertRaises(ValueError):
            F.fetch("http://github.com/x")
        with self.assertRaises(ValueError):
            F.fetch("https://evil.example/x")


class Install(unittest.TestCase):
    def tarball(self, members):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:xz") as t:
            for name, data in members:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
        return buf.getvalue()

    def test_a_package_is_checked_against_its_sum_and_unpacked(self):
        blob = self.tarball([("rattle-x86_64-linux/build.sh", b"#!/bin/sh\n")])
        with tempfile.TemporaryDirectory() as t:
            build = F.install("https://github.com/o/r/releases/download/v1/rattle-x86_64-linux.tar.xz", hashlib.sha256(blob).hexdigest(), t, lambda url: blob)
            self.assertEqual(build.name, "build.sh")
            self.assertTrue(build.is_file())
            with self.assertRaises(ValueError):
                F.install("https://github.com/o/r/releases/download/v1/rattle-x86_64-linux.tar.xz", "0" * 64, t, lambda url: blob)

    def test_a_windows_package_has_a_build_cmd(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("rattle-x86_64-windows/build.cmd", "@echo off\n")
        blob = buf.getvalue()
        with tempfile.TemporaryDirectory() as t:
            build = F.install("https://github.com/o/r/releases/download/v1/rattle-x86_64-windows.zip", hashlib.sha256(blob).hexdigest(), t, lambda url: blob)
            self.assertEqual(build.name, "build.cmd")

    def test_names_that_leave_the_folder_are_refused(self):
        for name in ("../x", "/x", "a/../../x", "C:/x", "a\\b"):
            self.assertFalse(F.safe_name(name), name)
        self.assertTrue(F.safe_name("rattle-x86_64-linux/std/core.rts"))
        blob = self.tarball([("../escape", b"x")])
        with tempfile.TemporaryDirectory() as t:
            Path(t, "a.tar.xz").write_bytes(blob)
            with self.assertRaises(ValueError):
                F.unpack(Path(t, "a.tar.xz"), Path(t, "out"))

    def test_a_package_without_a_build_script_is_refused(self):
        blob = self.tarball([("x/readme", b"x")])
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(ValueError):
                F.install("https://github.com/o/r/releases/download/v1/p.tar.xz", hashlib.sha256(blob).hexdigest(), t, lambda url: blob)


class Shard(unittest.TestCase):
    class Args:
        rattle = Path("build.sh")
        index = 2
        date = "2026-12-24"
        minutes = 10
        chunk = 8
        build_timeout = 240
        queue_every = 2

    def make(self, **kw):
        a = self.Args()
        for k, v in kw.items():
            setattr(a, k, v)
        return a

    def clock(self, step):
        t = [0.0]

        def now():
            t[0] += step
            return t[0]
        return now

    def test_chunks_run_one_after_another_from_the_start_of_the_range_until_the_minutes_are_used(self):
        starts = []

        def runner(cmd, **kw):
            starts.append(int(cmd[cmd.index("--start") + 1]))
            return done(0, table())
        with tempfile.TemporaryDirectory() as t:
            result, status = F.fuzz_shard(self.make(out=t), runner, self.clock(30))
            self.assertEqual(status, 0)
            self.assertEqual(starts[0], F.seed_start(datetime.date(2026, 12, 24), 2))
            self.assertEqual(starts, [starts[0] + 8 * i for i in range(len(starts))])
            self.assertEqual(result["seeds"], 8 * len(starts))
            self.assertEqual(result["stopped"], "its minutes are used up")
            self.assertEqual(json.loads(Path(t, "result.json").read_text())["seeds"], result["seeds"])
            self.assertEqual(result["counts"]["baseline same"], 8 * len(starts))
            self.assertTrue(0 < len(starts) < 20)

    def test_every_fourth_program_is_built_with_o3(self):
        seen = []

        def runner(cmd, **kw):
            seen.append(cmd)
            return done(0, table())
        with tempfile.TemporaryDirectory() as t:
            F.fuzz_shard(self.make(out=t, minutes=1), runner, self.clock(1))
        self.assertEqual(seen[0][seen[0].index("--o3-every") + 1], "4")
        self.assertEqual(seen[0][seen[0].index("--whole-program-every") + 1], "8")

    def test_the_command_that_the_shard_gives_run_py_is_one_that_run_py_takes(self):
        # The fake runner above never starts run.py: here its own argument parser reads what the shard built.
        seen = []

        def runner(cmd, **kw):
            seen.append(cmd)
            return done(0, table())
        sys.path.insert(0, str(ROOT / "tools/fuzz"))
        import run
        with tempfile.TemporaryDirectory() as t:
            build = Path(t, "build.sh")
            build.write_text("")
            args = self.make(out=t, minutes=1)
            args.rattle = build
            F.fuzz_shard(args, runner, self.clock(1))
            options = run.parse(seen[0][3:])  # [python, -B, run.py, arguments...]
        self.assertEqual((options.o3_every, options.whole_program_every), (F.O3_EVERY, F.WHOLE_EVERY))

    def test_a_difference_makes_the_shard_red_and_is_counted(self):
        with tempfile.TemporaryDirectory() as t:
            result, status = F.fuzz_shard(self.make(out=t, minutes=1), lambda cmd, **kw: done(1, table(differs=1)), self.clock(1))
        self.assertEqual(status, 1)
        self.assertGreaterEqual(result["counts"]["baseline differs"], 1)

    def test_a_difference_stays_red_among_chunks_that_were_only_untrusted(self):
        outs = iter([done(2, table() + "  baseline generator 1\n"), done(1, table(differs=1)), done(0, table())] * 10)
        with tempfile.TemporaryDirectory() as t:
            _, status = F.fuzz_shard(self.make(out=t, minutes=1), lambda cmd, **kw: next(outs), self.clock(1))
        self.assertEqual(status, 1)
        self.assertEqual(F.worse(2, 0), 2)
        self.assertEqual(F.worse(1, 2), 1)
        self.assertEqual(F.worse(0, 0), 0)

    def test_a_program_that_rustc_refuses_is_told_and_not_red_but_a_slow_build_is(self):
        said = "seed 17: rustc generator error[E0608]: cannot index\n\nseeds 16..23\n  baseline same      7\n  baseline generator 1\n"
        with tempfile.TemporaryDirectory() as t:
            result, status = F.fuzz_shard(self.make(out=t, minutes=1), lambda cmd, **kw: done(2, said), self.clock(1))
            self.assertEqual(status, 0)
            self.assertEqual(result["generator_seeds"], ["17"] * len(result["generator_seeds"]))
            self.assertTrue(result["generator_seeds"])
        slow = "\nseeds 16..23\n  baseline same      7\n  baseline slow      1\n"
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(F.fuzz_shard(self.make(out=t, minutes=1), lambda cmd, **kw: done(2, slow), self.clock(1))[1], 2)

    def test_a_run_that_compared_nothing_is_not_green(self):
        with tempfile.TemporaryDirectory() as t:
            result, status = F.fuzz_shard(self.make(out=t, minutes=1), lambda cmd, **kw: done(2, "\nseeds 0..7\n  baseline generator 8\n"), self.clock(1))
        self.assertEqual(status, 2)
        self.assertIn("nothing was compared", result["stopped"])

    def test_a_crash_of_run_py_without_a_table_stops_the_shard(self):
        calls = []

        def runner(cmd, **kw):
            calls.append(1)
            return done(1, "", "Traceback ...")
        with tempfile.TemporaryDirectory() as t:
            result, status = F.fuzz_shard(self.make(out=t), runner, self.clock(1))
        self.assertEqual(len(calls), 1)
        self.assertEqual(status, 2)
        self.assertIn("no table", result["stopped"])

    def test_a_long_queue_stops_the_shard_politely_and_it_is_green(self):
        asked = []

        def queue():
            asked.append(1)
            return False, "5 runs wait"
        with tempfile.TemporaryDirectory() as t:
            result, status = F.fuzz_shard(self.make(out=t, minutes=100), lambda cmd, **kw: done(0, table()), self.clock(1), queue)
        self.assertEqual(status, 0)
        self.assertEqual(result["stopped"], "5 runs wait")
        self.assertEqual(result["chunks"], 2)
        self.assertEqual(len(asked), 1)

    def test_a_fault_that_hits_every_program_keeps_only_the_first_few(self):
        with tempfile.TemporaryDirectory() as t:
            for n in (9, 10, 100, 2, 3):
                d = Path(t, f"seed-{n}")
                d.mkdir()
                (d / "p.rs").write_text("x", encoding="utf-8")
            self.assertEqual(F.prune_found(t, 3), 5)
            self.assertEqual(sorted(p.name for p in Path(t).iterdir()), ["seed-2", "seed-3", "seed-9"])
        with tempfile.TemporaryDirectory() as t:
            Path(t, "seed-1").mkdir()
            self.assertEqual(F.prune_found(t), 1)

    def test_the_table_of_run_py_is_read(self):
        self.assertEqual(F.parse_run(table(same=5, differs=1, o3=1)), {("baseline", "same"): 5, ("baseline", "differs"): 1, ("-O3", "same"): 1})


class Levels(unittest.TestCase):
    """The table that tools/fuzz/run.py prints names a level in its first column: every level it can name must be read, or a night
    counts nothing for it (the plain build of a seed is `default`, and `-O3 --whole-program` has a space)."""

    def run_py(self):
        spec = importlib.util.spec_from_file_location("fuzz_run", ROOT / "tools/fuzz/run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_every_level_that_run_py_can_name_is_read_and_counted(self):
        levels = list(self.run_py().LEVELS)
        self.assertIn("-O3 --whole-program", levels)
        for level in levels:
            text = f"\nseeds 0..7; 0 of the programs panic under rustc\n  {level:8} {'differs':9} 1\n  {level:8} {'same':9} 3\n"
            self.assertEqual(F.parse_run(text), {(level, "differs"): 1, (level, "same"): 3}, level)
        with tempfile.TemporaryDirectory() as t:
            d = Path(t, "fuzz-result-0")
            d.mkdir()
            result = F.empty_result(0, datetime.date(2026, 12, 24), 0)
            result.update(seeds=8, counts={"default same": 2, "-O3 --whole-program same": 3, "-O3 --whole-program differs": 1})
            (d / "result.json").write_text(json.dumps(result), encoding="utf-8")
            text, red = F.fuzz_sum(t, "v1", "success")
        self.assertTrue(red)
        self.assertIn("8 programs, 6 builds compared", text)
        self.assertIn("5 same, 1 differ", text)
        self.assertIn("| 0 | linux | 0 | 8 | 5 | 1 | 0 |", text)


class Summary(unittest.TestCase):
    def results(self, folder, rows):
        for i, r in enumerate(rows):
            d = Path(folder, f"fuzz-result-{i}")
            d.mkdir()
            base = F.empty_result(i, datetime.date(2026, 12, 24), 100 * i)
            base.update(r)
            (d / "result.json").write_text(json.dumps(base), encoding="utf-8")

    def test_it_says_how_many_were_compared(self):
        with tempfile.TemporaryDirectory() as t:
            self.results(t, [{"seeds": 80, "counts": {"baseline same": 80, "-O3 same": 20}}, {"seeds": 40, "counts": {"baseline same": 40, "-O3 same": 10}}])
            text, red = F.fuzz_sum(t, "v1", "success success")
        self.assertIn("120 programs, 150 builds compared", text)
        self.assertIn("release `v1`", text)
        self.assertFalse(red)

    def test_a_difference_is_red_names_its_seeds_and_keeps_no_program(self):
        with tempfile.TemporaryDirectory() as t:
            self.results(t, [{"seeds": 8, "counts": {"baseline same": 8}}, {"seeds": 8, "counts": {"baseline same": 7, "baseline differs": 1}}])
            text, red = F.fuzz_sum(t, "v1", "success success")
        self.assertTrue(red)
        self.assertIn("It was found in shard 1 (linux), seeds 100 to 107.", text)
        self.assertNotIn("shard 0 (linux), seeds", text)
        self.assertIn("generate.py", text)
        self.assertIn("SECURITY.md", text)
        self.assertNotIn("fuzz-found", text)

    def test_a_failed_or_cancelled_job_is_red_even_when_nothing_differs(self):
        for results in ("success failure", "success cancelled"):
            with tempfile.TemporaryDirectory() as t:
                self.results(t, [{"seeds": 8, "counts": {"baseline same": 8}}])
                self.assertTrue(F.fuzz_sum(t, "v1", results)[1], results)

    def test_programs_that_rustc_refused_are_listed_by_seed_and_are_not_red(self):
        with tempfile.TemporaryDirectory() as t:
            self.results(t, [{"seeds": 8, "counts": {"baseline same": 7, "baseline generator": 1}, "generator_seeds": ["17"]}])
            text, red = F.fuzz_sum(t, "v1", "success")
        self.assertFalse(red)
        self.assertIn("17", text)
        self.assertIn("generate.py", text)

    def test_a_night_that_gave_way_is_green_and_says_so(self):
        with tempfile.TemporaryDirectory() as t:
            text, red = F.fuzz_sum(t, "", "success skipped skipped")
        self.assertFalse(red)
        self.assertIn("gave way", text)

    def test_no_shard_without_a_reason_is_red(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertTrue(F.fuzz_sum(t, "", "success failure failure")[1])
            text, red = F.fuzz_sum(t, "", "success success success")  # the jobs ended well and none left a result
        self.assertIn("fault of the night", text)
        self.assertTrue(red)


class NightShape:
    """What every night on free runners keeps, read from the text of its workflow. A mixin: the test case of each night sets
    FILE, QUEUE_JOB (the job whose output `go` the others wait for) and CRON."""
    FILE = QUEUE_JOB = CRON = ""

    @property
    def text(self):
        return (ROOT / ".github/workflows" / self.FILE).read_text(encoding="utf-8")

    def test_it_keeps_the_repository_rules(self):
        self.assertEqual(W.problems(self.FILE, self.text), [])

    def test_it_runs_between_one_and_five_in_berlin_in_winter_and_in_summer(self):
        crons = re.findall(r'cron:\s*"(\d+) (\d+) \* \* (\S+)"', self.text)
        self.assertEqual(len(crons), 1)
        minute, hour, days = crons[0]
        self.assertGreaterEqual(int(hour) + 1, 1)   # UTC+1
        self.assertLessEqual(int(hour) + 2, 4)      # UTC+2, and the run has an hour to go before 05:00
        self.assertNotEqual(minute, "0")
        self.assertRegex(f"{minute} {hour} * * {days}", self.CRON)

    def test_it_can_be_started_by_hand(self):
        self.assertIn("workflow_dispatch:", self.text)

    def test_nothing_but_the_selftest_starts_on_a_pull_request_and_it_takes_five_minutes(self):
        text = self.text
        for name, body in W.jobs(text).items():
            condition = "\n".join(l for l in body if l.strip().startswith("if:"))
            if name == "selftest":
                self.assertIn("github.event_name == 'pull_request'", condition)
                self.assertLessEqual(int(re.search(r"timeout-minutes: (\d+)", "\n".join(body)).group(1)), 5)
            else:
                self.assertIn("github.event_name != 'pull_request'", condition, name)
        on = text[text.index("\non:\n"):text.index("\npermissions: {}\n")]
        self.assertRegex(on, r"pull_request:\n    paths:")

    def test_it_has_a_concurrency_group_of_its_own(self):
        group = re.search(r"concurrency:\n  group: (\S+)", self.text).group(1)
        prefix = self.FILE.removesuffix(".yml") + "-"
        self.assertTrue(group.startswith(prefix), group)
        for other in (ROOT / ".github/workflows").glob("*.yml"):
            if other.name != self.FILE:
                self.assertNotIn(prefix, re.sub(r"\s+", " ", other.read_text(encoding="utf-8").split("concurrency:")[-1][:80]), other.name)

    def test_it_asks_the_queue_first_and_the_work_waits_for_the_answer(self):
        self.assertIn("free_night.py queue", self.text)
        self.assertIn(f"needs.{self.QUEUE_JOB}.outputs.go == 'true'", self.text)

    def test_it_holds_no_secret_and_no_cache(self):
        for word in ("secrets.", "actions/cache", "rust-cache"):
            self.assertNotIn(word, self.text)


class FuzzWorkflow(NightShape, unittest.TestCase):
    FILE, QUEUE_JOB, CRON = "nightly-fuzz.yml", "gate", r"\d+ \d+ \* \* \*"

    def test_it_has_at_most_12_jobs_on_linux_and_3_on_windows_and_one_hour_each(self):
        jobs = W.jobs(self.text)
        counts = {}
        for name in ("fuzz-linux", "fuzz-windows"):
            body = "\n".join(jobs[name])
            counts[name] = len(re.search(r"index: \[([^\]]*)\]", body).group(1).split(","))
            self.assertLessEqual(int(re.search(r"timeout-minutes: (\d+)", body).group(1)), 60)
        self.assertEqual(counts, {"fuzz-linux": F.LINUX_SHARDS, "fuzz-windows": F.SHARDS - F.LINUX_SHARDS})
        self.assertLessEqual(counts["fuzz-linux"], 12)
        self.assertLessEqual(counts["fuzz-windows"], 3)
        self.assertIn("index: [12, 13, 14]", self.text)

    def test_no_program_of_a_difference_leaves_the_runner(self):
        self.assertNotIn("fuzz-found", self.text)
        self.assertNotIn("out/found", self.text)

    def test_a_shard_stops_its_chunks_well_before_its_job_is_cut_off(self):
        self.assertEqual(self.text.count("--minutes 50"), 2)

    def test_it_uses_the_newest_release_and_checks_its_sum(self):
        self.assertIn("free_night.py release", self.text)
        self.assertEqual(self.text.count("free_night.py install"), 2)
        self.assertIn("SHA256", self.text)

    def test_a_command_whose_answer_goes_through_a_pipe_runs_with_pipefail(self):
        steps = re.split(r"(?m)^      - ", self.text)
        piped = [s for s in steps if "| tee " in s]
        self.assertTrue(piped)
        for step in piped:
            self.assertRegex(step, r"(?m)^        shell: bash\b")

    def test_it_never_runs_the_package_runner(self):
        self.assertNotIn("crater.py", self.text)


if __name__ == "__main__":
    unittest.main()

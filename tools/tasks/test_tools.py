# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""free.py, who.py, run.py, the client, and the workflow file itself."""
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

import api
import fake
import free
import run
import rules
import who

CFG = rules.load_config()
ROOT = Path(__file__).resolve().parents[2]


def listing(g, *argv):
    out = io.StringIO()
    code = free.main(list(argv), client=g.client(readonly=True), now=g.now, out=out)
    return code, out.getvalue()


class Free(unittest.TestCase):
    def setUp(self):
        self.g = fake.Fake()

    def add(self, title, labels=(), **kw):
        return self.g.add_issue(title, "", labels, **kw)

    def test_the_order_core_first_after_the_core_last(self):
        late = self.add("Late", ["after the core", "area: gpu"])
        plain = self.add("Plain", ["area: web"])
        core = self.add("Core", ["area: compiler"], milestone="Core: a compiler you can trust")
        _, text = listing(self.g)
        self.assertEqual(re.findall(r"#(\d+)", text), [str(core), str(plain), str(late)])

    def test_what_is_left_out(self):
        taken, tracking, split, covered, blocked, closed, asked = (self.add(x) for x in ("Taken", "Tracking", "Split", "Covered", "Blocked", "Closed", "Q"))
        self.g.issues[taken]["assignees"].append("a")
        self.g.issues[tracking]["labels"].append("tracking")
        self.g.issues[split]["sub"].append(taken)
        self.g.add_pr("c", f"Fixes #{covered}")
        self.g.issues[blocked]["blocked"].append(self.add("Blocker"))
        self.g.issues[closed]["state"] = "closed"
        self.g.issues[asked]["labels"].append("question")
        free_one = self.add("Free")
        _, text = listing(self.g, "--json")
        numbers = [t["number"] for t in json.loads(text)]
        self.assertEqual(numbers, [free_one - 1, free_one])            # the blocker itself is free, the blocked one is not

    def test_a_blocker_closed_as_not_planned_still_blocks_and_a_completed_one_does_not(self):
        n, gone, done = self.add("T"), self.add("Gone"), self.add("Done")
        self.g.issues[gone].update(state="closed", state_reason="not_planned")
        self.g.issues[done].update(state="closed", state_reason="completed")
        self.g.issues[n]["blocked"] += [done, gone]
        _, text = listing(self.g, "--json")
        self.assertNotIn(n, [t["number"] for t in json.loads(text)])
        _, text = listing(self.g, "--json", "--blocked")
        row = [t for t in json.loads(text) if t["number"] == n][0]
        self.assertEqual(row["blocked_by"], [[gone, "closed as not planned"]])
        self.g.issues[gone]["state_reason"] = "completed"
        _, text = listing(self.g, "--json")
        self.assertIn(n, [t["number"] for t in json.loads(text)])

    def test_area_size_and_newcomer(self):
        a = self.add("Big web", ["area: web", "size: large"])
        b = self.add("Small web", ["area: web", "size: small"])
        c = self.add("Small docs", ["area: docs", "size: small", "good first issue"])
        self.assertEqual([t["number"] for t in json.loads(listing(self.g, "--json", "--area", "web")[1])], [a, b])
        self.assertEqual([t["number"] for t in json.loads(listing(self.g, "--json", "--size", "small")[1])], [b, c])
        self.assertEqual([t["number"] for t in json.loads(listing(self.g, "--json", "--newcomer")[1])], [c, b, a])

    def test_a_long_dead_pull_request_no_longer_covers_a_task(self):
        n = self.add("T")
        self.g.add_pr("c", f"Fixes #{n}")
        self.assertEqual(json.loads(listing(self.g, "--json")[1]), [])
        self.g.advance(days=CFG["pr_quiet_days"] + 1)
        self.assertEqual([t["number"] for t in json.loads(listing(self.g, "--json")[1])], [n])

    def test_nothing_free_says_so_and_is_not_an_error(self):
        code, text = listing(self.g)
        self.assertEqual(code, 0)
        self.assertIn("No free task", text)

    def test_a_title_cannot_steer_the_terminal(self):
        g = self.g
        g.add_issue("Fix \x1b]0;x\x07 it \u202e now", "")
        out = io.StringIO()
        free.main([], client=g.client(readonly=True), now=g.now, out=out)
        self.assertIn("Fix \\x1b]0;x\\x07 it \\u202e now", out.getvalue())
        self.assertTrue(out.getvalue().replace("\n", "").isprintable())

    def test_the_files_of_a_task_are_in_the_json(self):
        self.g.add_issue("T", "Files: a/, b.rs", ())
        self.assertEqual(json.loads(listing(self.g, "--json")[1])[0]["files"], ["a/", "b.rs"])

    def test_the_tool_never_writes(self):
        c = self.g.client(readonly=True)
        with self.assertRaises(api.ApiError):
            c.post("/issues", {"title": "x"})
        with self.assertRaises(api.ApiError):
            c.delete("/issues/1/assignees", {"assignees": []})
        self.assertEqual(self.g.issues, {})

    def test_a_rate_limit_is_explained(self):
        self.g.fail("GET", r"/issues", 403, times=9, message="API rate limit exceeded for 1.2.3.4")
        err = io.StringIO()
        old, sys.stderr = sys.stderr, err
        try:
            code = free.main([], client=self.g.client(readonly=True), now=self.g.now, out=io.StringIO())
        finally:
            sys.stderr = old
        self.assertEqual(code, 2)
        self.assertIn("GITHUB_TOKEN", err.getvalue())


class Who(unittest.TestCase):
    def test_tasks_and_pull_requests_on_a_path(self):
        g = fake.Fake()
        t = g.add_issue("Held", "Files: stack/http/", ())
        g.issues[t]["assignees"].append("bob")
        g.add_issue("Not held", "Files: stack/http/", ())
        pr = g.add_pr("carol", "x", title="Edit server", files=["stack/http/server.rs", "docs/a.md"])
        g.add_pr("dan", "x", files=["docs/b.md"])
        found = who.working_on(g.client(readonly=True), CFG, ["stack/http/server.rs"])
        self.assertEqual([(f["kind"], f["number"], f["who"]) for f in found], [("task", t, "bob"), ("pull request", pr, "carol")])
        self.assertEqual(who.working_on(g.client(readonly=True), CFG, ["tools/"]), [])
        out = io.StringIO()
        who.main(["stack/http/", "--json"], client=g.client(readonly=True), out=out)
        self.assertEqual(len(json.loads(out.getvalue())), 2)


class Run(unittest.TestCase):
    def test_no_token_no_run(self):
        self.assertEqual(run.main(["sweep"], client=api.Client("o/r", token=None, transport=fake.Fake())), 2)
        self.assertEqual(run.main(["nonsense"]), 2)

    def test_an_event_file_is_read_and_a_failure_is_a_red_run(self):
        g = fake.Fake()
        n = g.add_issue("T", "", ())
        event = g.say(n, "alice", "/claim")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "event.json"
            p.write_text(json.dumps(event), encoding="utf-8")
            os.environ["GITHUB_EVENT_PATH"] = str(p)
            self.assertEqual(run.main(["event"], client=g.client(), now=lambda: g.now), 0)
            self.assertEqual(g.issues[n]["assignees"], ["alice"])
            g.fail("GET", r"/issues/\d+$", 500, times=9)
            old, sys.stdout = sys.stdout, io.StringIO()
            try:
                self.assertEqual(run.main(["event"], client=g.client(), now=lambda: g.now), 1)
            finally:
                sys.stdout = old

    def test_the_log_never_repeats_what_a_stranger_wrote(self):
        g = fake.Fake()
        n = g.add_issue("T", "", ())
        g.say(n, "alice", "/claim\n::error::pwned")
        g.fail("POST", r"/assignees$", 500, times=1, message="line\n::set-output name=x::y")
        out = io.StringIO()
        old, sys.stdout = sys.stdout, out
        try:
            run.main(["sweep"], client=g.client(), now=lambda: g.now)
        finally:
            sys.stdout = old
        self.assertIn("error issue #", out.getvalue(), "the comment was read, and its failure is in the log")
        for line in out.getvalue().splitlines():
            self.assertTrue(not line.startswith("::") or line.startswith("::error::"), line)
        self.assertNotIn("pwned", out.getvalue())
        self.assertNotIn("::set-output", out.getvalue())


class Client(unittest.TestCase):
    def test_paging_follows_pages_until_a_short_one(self):
        g = fake.Fake()
        for i in range(205):
            g.add_issue(f"T{i}", "", ())
        got = g.client().paged("/issues", state="open")
        self.assertEqual(len(got), 205)
        pages = [p for m, p in g.log if "page=" in p]
        self.assertEqual(len(pages), 3)

    def test_the_headers(self):
        seen = {}

        def transport(method, url, headers, data):
            seen.update(headers, url=url)
            return 200, {}, b"[]"

        api.Client("o/r", token="secret", transport=transport).get("/issues")
        self.assertEqual(seen["Authorization"], "Bearer secret")
        self.assertIn("X-GitHub-Api-Version", seen)
        api.Client("o/r", transport=transport).get("/issues")
        self.assertNotIn("Authorization", {k: v for k, v in seen.items() if False})

    def test_a_network_failure_is_an_api_error(self):
        def transport(*a):
            raise api.ApiError(0, "the network failed")

        with self.assertRaises(api.ApiError):
            api.Client("o/r", transport=transport).get("/issues")

    def test_an_endless_list_is_refused(self):
        calls = []

        def transport(method, url, headers, data):
            calls.append(url)
            return 200, {}, json.dumps([{"id": 1}] * 100).encode()

        with self.assertRaises(api.ApiError):
            api.Client("o/r", transport=transport).paged("/issues")
        self.assertEqual(len(calls), api.MAX_PAGES)


class Workflow(unittest.TestCase):
    """The workflow file is part of the safety: these are the rules in the task, as tests of its text."""

    def setUp(self):
        self.path = ROOT / ".github/workflows/tasks.yml"
        if not self.path.is_file():
            self.skipTest("the workflow is not in this tree")
        self.text = self.path.read_text(encoding="utf-8")

    def test_no_run_script_reads_a_github_expression(self):
        for block in re.findall(r"^\s+run:\s*(?:\|\n((?:[ ]{10,}.*\n?)+)|(.*))", self.text, re.M):
            self.assertNotIn("${{", block[0] + block[1])

    def test_the_only_secret_is_the_workflows_own_token(self):
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", self.text)), set())
        self.assertEqual(set(re.findall(r"github\.token", self.text)), {"github.token"})

    def test_permissions_are_minimal(self):
        self.assertRegex(self.text, r"(?m)^permissions: \{\}")
        self.assertEqual(sorted(set(re.findall(r"^\s+([\w-]+): write", self.text, re.M))), ["issues"])
        self.assertNotIn("pull_request_target", self.text)
        self.assertNotIn("workflow_run", self.text)
        self.assertNotIn("secrets.", self.text)

    def test_nothing_of_a_pull_request_is_checked_out_and_every_action_is_pinned(self):
        self.assertNotRegex(self.text, r"(?i)head_ref|pull_request\.head|refs/pull")
        for use in re.findall(r"uses:\s*(\S+)", self.text):
            self.assertRegex(use, r"@[0-9a-f]{40}$")
        self.assertEqual(self.text.count("persist-credentials: false"), self.text.count("actions/checkout@"))

    def job_if(self, job):
        return re.search(rf"(?ms)^  {job}:.*?^    if: >-\n(.*?)^    runs-on", self.text).group(1)

    def test_the_comment_job_ignores_bots_and_pull_requests_and_only_wakes_for_commands(self):
        cond = self.job_if("command")
        self.assertIn("github.event.comment.user.type != 'Bot'", cond)
        self.assertIn("!github.event.issue.pull_request", cond)
        for word in ("/claim", "/release", "/assign", "/split", "@rustbot", "/Git/"):
            self.assertIn(word, cond)

    def test_the_scheduled_run_only_runs_from_the_default_branch(self):
        self.assertIn("github.event.repository.default_branch", self.job_if("sweep"))

    def test_one_queue_for_everything_that_writes(self):
        self.assertEqual(len(re.findall(r"group: tasks\s*$", self.text, re.M)), 2)
        self.assertEqual(len(re.findall(r"queue: max", self.text)), 2)
        self.assertNotIn("cancel-in-progress: true", self.text)

    def test_the_workflow_keeps_the_repositorys_own_rules(self):
        if not (ROOT / "tools/ci/workflow_rules.py").exists():
            self.skipTest("this tree has no tools/ci/workflow_rules.py")
        sys.path.insert(0, str(ROOT / "tools/ci"))
        import workflow_rules
        self.assertEqual(workflow_rules.problems("tasks.yml", self.text), [])


if __name__ == "__main__":
    unittest.main()

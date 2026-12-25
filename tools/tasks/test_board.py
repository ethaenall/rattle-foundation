# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The page that shows who is working on what, against a fake GitHub."""
import json
import os
import tempfile
import unittest
from pathlib import Path

import board
import fake
import rules
import run

CFG = rules.load_config()


class Board(unittest.TestCase):
    def setUp(self):
        self.g = fake.Fake()
        self.g.members.add("maint")

    def refresh(self):
        return board.refresh(self.g.client(), CFG, self.g.now)

    def page(self):
        [i] = [i for i in self.g.issues.values() if i["title"] == board.TITLE and i["user"] == fake.BOT["login"]]
        return i

    def held(self, title="A held task", who="alice", labels=("area: compiler", "size: small")):
        n = self.g.add_issue(title, "", labels)
        self.g.issues[n]["assignees"].append(who)
        return n

    def test_the_page_is_made_once_and_then_written_only_when_something_changed(self):
        n = self.held()
        self.assertEqual(self.refresh(), "made")
        self.assertIn("tracking", self.page()["labels"], "nobody can claim the page")
        before = len(fake.pretty_log(self.g))
        self.assertEqual(self.refresh(), "same")
        self.assertEqual(len(fake.pretty_log(self.g)), before, "nothing changed, nothing written")
        self.g.issues[n]["assignees"].clear()
        self.assertEqual(self.refresh(), "changed")
        self.assertIn("Being worked on: 0", self.page()["body"])
        self.assertEqual(sum(1 for i in self.g.issues.values() if i["title"] == board.TITLE), 1)

    def test_it_says_who_has_what_with_the_pull_request_and_the_core_first(self):
        later = self.held("Draw a button", "bob", ("after the core", "area: ui"))
        n = self.held("Fix the parser", "alice")
        pr = self.g.add_pr("alice", f"Fixes #{n}", title="parser: take a guard")
        self.refresh()
        text = self.page()["body"]
        self.assertIn("Being worked on: 2", text)
        self.assertIn(f"| #{n} | Fix the parser | [alice](https://github.com/alice) | #{pr} |", text)
        self.assertLess(text.index("Fix the parser"), text.index("Draw a button"))
        self.assertIn(f"| #{later} | Draw a button | [bob](https://github.com/bob) |  |", text)
        self.assertIn(f"| #{pr} | parser: take a guard | [alice](https://github.com/alice) | ready for review |", text)

    def test_free_tasks_are_offered_and_taken_ones_and_tracking_issues_are_not(self):
        easy = self.g.add_issue("Easy", "", ("good first issue", "size: small", "area: docs"))
        big = self.g.add_issue("Big", "", ("size: large", "area: proofs"))
        taken = self.held("Taken")
        goal = self.g.add_issue("A goal", "", ("tracking",))
        self.refresh()
        body = self.page()["body"]
        tail = body[body.index("## Free to take"):]
        self.assertIn(f"- #{easy} (small, docs)", tail)
        self.assertIn(f"- #{big} (large, proofs)", tail)
        self.assertLess(tail.index(f"#{easy} "), tail.index(f"#{big} "))
        self.assertEqual(tail.count(f"#{easy} "), 1, "a task stands in one list only")
        self.assertNotIn(f"#{taken} ", tail)
        self.assertNotIn(f"#{goal} ", tail)
        self.assertNotIn(board.TITLE, body, "the page does not list itself")

    def test_a_strangers_title_can_do_nothing_on_the_page(self):
        self.held("x | y <img src=a> @everyone closes #7 [a](https://github.com/evil) `q`\n## Big", "alice")
        self.g.add_pr("mallory", "", title="a | b @maint fixes #1 <!-- hidden")
        self.refresh()
        body = self.page()["body"]
        for bad in ("<img", "@everyone", "@maint", "closes #7", "fixes #1", "github.com/evil", "\n## Big"):
            self.assertNotIn(bad, body)
        self.assertEqual(body.count("<!--"), 1, "the marker is the only hidden text")
        [line] = [x for x in body.split("\n") if x.startswith("| ") and "everyone" in x]
        self.assertEqual(line.replace("\\|", "").count("|"), 6, "a bar in a title starts no new cell")

    def test_a_page_that_somebody_else_wrote_is_not_taken_for_ours(self):
        n = self.g.add_issue(board.TITLE, board.MARKER + "\nmine", (), user="mallory")
        self.assertEqual(self.refresh(), "made")
        self.assertEqual(self.g.issues[n]["body"], board.MARKER + "\nmine", "left alone")

    def test_a_flood_of_tasks_still_fits_into_one_issue(self):
        for i in range(400):
            self.held("T" * 300 + str(i))
        self.refresh()
        self.assertLessEqual(len(self.page()["body"]), 65536)
        self.assertIn("and 250 more.", self.page()["body"])

    def test_a_few_requests_are_enough_however_many_tasks_are_held(self):
        for i in range(90):
            self.held(f"T{i}")
        self.g.log.clear()
        self.refresh()
        self.assertLessEqual(len(self.g.log), 4)

    def test_bots_have_no_row_among_the_pull_requests(self):
        self.g.add_pr("dependabot[bot]", "", title="bump")
        self.refresh()
        self.assertIn("Open pull requests: 0", self.page()["body"])

    def test_both_runs_of_the_workflow_keep_the_page_and_a_failure_there_does_not_undo_a_claim(self):
        n = self.g.add_issue("T", "", ("size: small",))
        event = self.g.say(n, "alice", "/claim")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "event.json"
            p.write_text(json.dumps(event), encoding="utf-8")
            os.environ["GITHUB_EVENT_PATH"] = str(p)
            self.assertEqual(run.main(["event"], client=self.g.client(), now=lambda: self.g.now), 0)
        self.assertIn("[alice](https://github.com/alice)", self.page()["body"])
        self.g.issues[n]["assignees"].clear()
        self.assertEqual(run.main(["sweep"], client=self.g.client(), now=lambda: self.g.now), 0)
        self.assertNotIn("[alice]", self.page()["body"])
        self.g.say(n, "bob", "/claim")
        self.g.fail("PATCH", r"/issues/\d+$", 500, times=9)
        self.assertEqual(run.main(["sweep"], client=self.g.client(), now=lambda: self.g.now), 1, "a failure is a red run")
        self.assertEqual(self.g.issues[n]["assignees"], ["bob"], "and the claim stands")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of weekly.py: python3 -m unittest test_weekly (no Docker, no network)."""
import json
import tempfile
import unittest
from pathlib import Path

import crater
import weekly


def row(name, verdict="ok", summary=None, cause=""):
    r = {"name": name, "version": "0.1.0", "sha256_ok": True, "verdict": verdict, "summary": summary or ("ok/ok/ok" if verdict == "ok" else "ok/ok/refused"),
         "steps": {s: {"rc": 0, "seconds": 1.0, "verdict": "ok"} for s in crater.STEPS}}
    if cause:
        r["cause"] = cause
    return r


def write(path, rows):
    Path(path).write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


class Merge(unittest.TestCase):
    def test_rows_are_joined_by_name_and_sorted(self):
        with tempfile.TemporaryDirectory() as t:
            write(Path(t, "a"), [row("b"), row("d")])
            write(Path(t, "b"), [row("a"), row("c")])
            self.assertEqual([r["name"] for r in weekly.merge([Path(t, "a"), Path(t, "b")])], ["a", "b", "c", "d"])

    def test_a_package_without_a_row_is_found(self):
        manifest = [{"name": "a", "vers": "1.0.0"}, {"name": "b", "vers": "1.0.0"}, {"name": "c", "vers": "1.0.0", "error": "no archive"},
                    {"name": "d", "vers": "1.0.0", "newest": False}]
        self.assertEqual(weekly.missing(manifest, [row("a")]), ["b"])
        self.assertEqual(weekly.missing(manifest, [row("a"), row("b")]), [])

    def test_the_command_says_one_when_a_shard_is_missing(self):
        with tempfile.TemporaryDirectory() as t:
            write(Path(t, "m.jsonl"), [{"name": "a", "vers": "1.0.0"}, {"name": "b", "vers": "1.0.0"}])
            write(Path(t, "r.jsonl"), [row("a")])
            self.assertEqual(weekly.main(["merge", "--manifest", str(Path(t, "m.jsonl")), "--release", "v1", "--out", str(Path(t, "o")), str(Path(t, "r.jsonl"))]), 1)
            write(Path(t, "r2.jsonl"), [row("b")])
            self.assertEqual(weekly.main(["merge", "--manifest", str(Path(t, "m.jsonl")), "--release", "v1", "--out", str(Path(t, "o")),
                                          str(Path(t, "r.jsonl")), str(Path(t, "r2.jsonl"))]), 0)
            rows, meta = weekly.load(Path(t, "o"))
            self.assertEqual((len(rows), meta["release"]), (2, "v1"))


class Compare(unittest.TestCase):
    def test_only_a_package_that_passed_and_does_not_now_newly_fails(self):
        before = [row("a"), row("b", "refused", cause="prove: x"), row("c"), row("gone")]
        after = [row("a", "refused", cause="prove: nope"), row("b", "refused", cause="prove: x"), row("c"), row("fresh", "refused", cause="check: y")]
        self.assertEqual([x[0] for x in weekly.newly_failing(before, after)], ["a"])
        self.assertEqual(weekly.newly_passing([row("b", "refused")], [row("b")]), ["b"])

    def test_the_text_says_that_the_fault_may_be_ours_and_names_the_package(self):
        text = weekly.summary([row("a", "refused", cause="prove: nope"), row("c")], {"release": "v2"}, [row("a"), row("c")], {"release": "v1"})
        self.assertIn("may well be ours", text)
        self.assertIn("`a`", text)
        self.assertIn("release `v1`; this one uses `v2`", text)

    def test_a_name_with_an_underscore_stays_as_it_is_and_a_hash_failure_says_so(self):
        text = weekly.summary([row("agent_audit", "sha256", cause="the archive's hash is not the index's")], {"release": "v2"}, [row("agent_audit")], {"release": "v1"})
        self.assertIn("`agent_audit`: ok/ok/ok, now sha256", text)
        for bad in "`[]()<>|":
            self.assertNotIn(bad, weekly.name_of("x" + bad + "y"))

    def test_nothing_failing_says_none(self):
        text = weekly.summary([row("a")], {"release": "v2"}, [row("a")], {"release": "v2"})
        self.assertIn("What newly fails (0)", text)
        self.assertIn("- none", text)

    def test_the_first_run_has_nothing_to_compare(self):
        text = weekly.summary([row("a")], {"release": "v2"})
        self.assertIn("nothing to compare yet", text)
        self.assertNotIn("a run before it", text)

    def test_text_from_a_package_cannot_make_markup_or_a_mention(self):
        said = weekly.clean("see [x](http://evil) @someone `code` <b>\n|row|")
        for bad in "[]()@`<>|\n":
            self.assertNotIn(bad, said)
        self.assertLessEqual(len(weekly.clean("x" * 1000)), 160)


if __name__ == "__main__":
    unittest.main()

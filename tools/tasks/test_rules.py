# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""rules.py: commands, files, hidden state, leases, split lists and hostile text. No network, no clock."""
import json
import time
import unittest
from datetime import datetime, timedelta, timezone

import rules

CFG = rules.load_config()
T0 = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)


class Commands(unittest.TestCase):
    def name(self, body):
        c = rules.parse_command(body)
        return c and (c.name, c.arg)

    def test_only_the_first_line_counts(self):
        self.assertEqual(self.name("/claim"), ("claim", ""))
        self.assertIsNone(self.name("Hello\n/claim"))
        self.assertIsNone(self.name("I would like to /claim this"))
        self.assertEqual(self.name("/release\nI am done, thanks"), ("release", ""))

    def test_a_lease_and_a_login_are_arguments(self):
        self.assertEqual(self.name("/claim 3d"), ("claim", "3d"))
        self.assertEqual(self.name("/assign @alice"), ("assign", "@alice"))

    def test_rustbot_spellings_are_understood(self):
        self.assertEqual(self.name("@rustbot claim"), ("claim", ""))
        self.assertEqual(self.name("@rustbot release-assignment"), ("release", ""))
        self.assertEqual(self.name("@rustbot assign @bob"), ("assign", "@bob"))
        self.assertEqual(self.name("/unclaim"), ("release", ""))

    def test_git_bash_turns_the_slash_into_a_windows_path(self):
        self.assertEqual(self.name("C:/Program Files/Git/claim"), ("claim", ""))
        self.assertEqual(self.name("C:/Program Files/Git/claim 2d"), ("claim", "2d"))
        self.assertEqual(self.name("D:\\tools\\Git\\release"), ("release", ""))
        self.assertIsNone(self.name("C:/Program Files/Git/bin/bash"))

    def test_a_longer_word_is_not_a_command(self):
        self.assertIsNone(self.name("/claimed"))
        self.assertIsNone(self.name("/claiming this"))
        self.assertIsNone(self.name("claim"))

    def test_case_and_a_carriage_return_do_not_matter(self):
        self.assertEqual(self.name("/Claim\r\nthanks"), ("claim", ""))

    def test_a_very_long_body_is_cut_before_it_is_read(self):
        c = rules.parse_command("/split\n" + "- a part\n" * 100000)
        self.assertLessEqual(len(c.rest), rules.MAX_TEXT)

    def test_the_lease_is_never_longer_than_the_default(self):
        self.assertEqual(rules.lease_arg("3d", 7, 7), 3)
        self.assertEqual(rules.lease_arg("30", 7, 7), 7)
        self.assertEqual(rules.lease_arg("0d", 7, 7), 1)
        self.assertIsNone(rules.lease_arg("soon", 7, 7))


class Files(unittest.TestCase):
    def test_a_files_line_and_its_forms(self):
        self.assertEqual(rules.parse_files("x\nFiles: stack/http/, `tls/a.rs`\n"), ["stack/http/", "tls/a.rs"])
        self.assertEqual(rules.parse_files("**Files:** a/, b/"), ["a/", "b/"])
        self.assertEqual(rules.parse_files("- Files: a.rs b.rs"), ["a.rs", "b.rs"])

    def test_the_heading_of_an_issue_form_works_too(self):
        self.assertEqual(rules.parse_files("### What\nx\n\n### Files\n\nstack/a/, stack/b/\n\n### Size\nsmall"), ["stack/a/", "stack/b/"])

    def test_the_placeholder_in_an_html_comment_is_not_a_file(self):
        self.assertEqual(rules.parse_files("<!-- Files: secret/ -->\nFiles: real/"), ["real/"])
        self.assertEqual(rules.parse_files("<!-- Files: never closed\nFiles: x/"), [])

    def test_nothing_unsafe_or_empty_is_a_path(self):
        self.assertEqual(rules.parse_files("Files: none"), [])
        self.assertEqual(rules.parse_files("Files: ../../etc/passwd, a/../b"), [])
        self.assertEqual(rules.parse_files("Files: /abs/path, ./rel"), ["abs/path", "rel"])
        self.assertEqual(len(rules.parse_files("Files: " + ", ".join(f"f{i}" for i in range(100)))), rules.MAX_FILES)
        self.assertEqual(rules.parse_files("Files: " + "x" * 500), [])

    def test_overlap_is_a_folder_a_file_or_a_glob(self):
        self.assertEqual(rules.shared_paths(["stack/http/"], ["stack/http/a.rs", "stack/tls/a.rs"]), ["stack/http/a.rs"])
        self.assertEqual(rules.shared_paths(["stack/http/a.rs"], ["stack/http/"]), ["stack/http/"])
        self.assertEqual(rules.shared_paths(["stack/http*"], ["stack/http3/q.rs"]), ["stack/http3/q.rs"])
        self.assertEqual(rules.shared_paths(["stack/http/"], ["stack/http2/a.rs"]), [])
        self.assertEqual(rules.shared_paths([], ["a"]), [])


class Closing(unittest.TestCase):
    def test_which_issues_a_pull_request_promises_to_close(self):
        self.assertEqual(rules.closes("Fixes #12 and closes #13, resolved #14", "o/r"), [12, 13, 14])
        self.assertEqual(rules.closes("Fixes o/r#5", "o/r"), [5])
        self.assertEqual(rules.closes("Fixes other/repo#5", "o/r"), [])
        self.assertEqual(rules.closes("See #7", "o/r"), [])
        self.assertEqual(rules.closes("<!-- Fixes #9 -->", "o/r"), [])

    def test_a_pull_request_cannot_claim_a_crowd_of_issues(self):
        self.assertEqual(len(rules.closes(" ".join(f"Fixes #{i}" for i in range(50)), "o/r")), 5)


class State(unittest.TestCase):
    def test_the_state_round_trips(self):
        s = rules.new_state("alice", T0, 7, 12)
        self.assertEqual(rules.decode_state("text\n" + rules.encode_state(s)), s)

    def test_the_last_marker_wins_and_garbage_is_nothing(self):
        a, b = rules.new_state("alice", T0, 7), rules.new_state("bob", T0, 7)
        self.assertEqual(rules.decode_state(rules.encode_state(a) + "\n" + rules.encode_state(b))["holder"], "bob")
        for bad in ("<!-- tasks:state {not json} -->", "<!-- tasks:state {\"v\":2,\"holder\":null} -->",
                    "<!-- tasks:state {\"v\":1,\"holder\":\"a b\",\"since\":\"x\"} -->", ""):
            self.assertIsNone(rules.decode_state(bad))

    def test_a_holder_without_a_good_time_or_lease_is_refused(self):
        for patch in ({"since": "yesterday"}, {"lease": 0}, {"lease": "7"}, {"lease": 9999}, {"pr": "12"}, {"reminded": "no"}):
            s = {**rules.new_state("alice", T0, 7), **patch}
            self.assertIsNone(rules.decode_state(rules.encode_state(s)), patch)

    def test_text_in_the_state_cannot_close_the_comment(self):
        s = {**rules.new_state("alice", T0, 7), "x": "--> <script>"}
        enc = rules.encode_state(s)
        self.assertEqual(enc.count("-->"), 1)
        self.assertNotIn("<script>", enc)


class Leases(unittest.TestCase):
    def test_quiet_for_the_lease_then_a_reminder_then_free(self):
        s = rules.new_state("alice", T0, 7)
        self.assertEqual(rules.lease_step(s, None, T0 + timedelta(days=6, hours=23), CFG)[0], "ok")
        self.assertEqual(rules.lease_step(s, None, T0 + timedelta(days=7), CFG)[0], "remind")
        r = {**s, "reminded": rules.iso(T0 + timedelta(days=7))}
        self.assertEqual(rules.lease_step(r, None, T0 + timedelta(days=9, hours=23), CFG)[0], "ok")
        self.assertEqual(rules.lease_step(r, None, T0 + timedelta(days=10), CFG)[0], "free")

    def test_a_sign_of_life_restarts_the_lease_and_spends_the_reminder(self):
        s = {**rules.new_state("alice", T0, 7), "reminded": rules.iso(T0 + timedelta(days=7))}
        seen = T0 + timedelta(days=8)
        step, _, reminded = rules.lease_step(s, seen, T0 + timedelta(days=11), CFG)
        self.assertEqual((step, reminded), ("ok", None))
        self.assertEqual(rules.lease_step(s, seen, T0 + timedelta(days=15), CFG)[0], "remind")

    def test_a_short_lease_has_a_short_grace(self):
        s = rules.new_state("alice", T0, 1)
        self.assertEqual(rules.lease_step(s, None, T0 + timedelta(days=1), CFG)[0], "remind")
        r = {**s, "reminded": rules.iso(T0 + timedelta(days=1))}
        self.assertEqual(rules.lease_step(r, None, T0 + timedelta(days=2), CFG)[0], "free")

    def test_the_day_it_would_be_freed(self):
        s = rules.new_state("alice", T0, 7)
        self.assertEqual(rules.day(rules.free_on(s, None, T0, CFG)), "2027-01-01")
        self.assertEqual(rules.day(rules.free_on(s, T0 + timedelta(days=2), T0, CFG)), "2027-01-03")

    def test_limits_grow_with_merged_pull_requests(self):
        self.assertEqual([rules.limit_for(m, False, CFG) for m in (0, 1, 4, 5, 14, 15, 99)], [1, 2, 2, 3, 3, 5, 5])
        self.assertEqual(rules.limit_for(0, True, CFG), CFG["member_claims"])


class Parts(unittest.TestCase):
    def test_a_good_list(self):
        parts, err = rules.parse_parts("- one | files: a/, b/\n- two | after: 1 | size: small\n3. three | after: #45, 2\n", CFG)
        self.assertIsNone(err)
        self.assertEqual([p.title for p in parts], ["one", "two", "three"])
        self.assertEqual(parts[0].files, ["a/", "b/"])
        self.assertEqual(parts[1].after, [("part", 1)])
        self.assertEqual(parts[2].after, [("issue", 45), ("part", 2)])
        self.assertEqual(parts[1].size, "small")

    def test_bad_lists_say_what_is_wrong(self):
        for text, word in (("", "empty"), ("- a | after: 1", "after"), ("- a | after: 2\n- b", "after"), ("- a | colour: red", "colour"),
                           ("- a | size: huge", "size"), ("- " + "x" * 200, "title"), ("\n".join(f"- p{i}" for i in range(11)), "at most 10")):
            parts, err = rules.parse_parts(text, CFG)
            self.assertIsNone(parts, text[:20])
            self.assertIn(word, err)

    def test_code_fences_and_blank_lines_are_ignored(self):
        parts, err = rules.parse_parts("```\n- one\n\n- two\n```", CFG)
        self.assertEqual([p.title for p in parts], ["one", "two"])


class Hostile(unittest.TestCase):
    def test_a_mention_a_reference_and_a_link_are_defused(self):
        out = rules.defang("@alice please fix #12 see https://github.com/o/r/issues/3 <b>x</b> `code`")
        self.assertNotIn("@alice", out)
        self.assertNotIn("#12", out)
        self.assertNotIn("github.com", out)
        self.assertNotIn("<b>", out)
        self.assertNotIn("`", out)

    def test_a_link_to_another_site_is_defused(self):
        for text in ("[log in](https://example.com/x)", "![x](https://example.com/x.png)", "see https://example.com/x",
                     "HTTP://example.com", "www.example.com", "[a][b]"):
            out = rules.defang(text)
            for live in ("](", "][", "://", "www."):
                self.assertNotIn(live, out.lower(), text)

    def test_other_spellings_of_a_link_or_a_mention_are_defused(self):
        self.assertNotIn("www.", rules.defang("_www.example.com"))
        for text in ("GH-12", "see gh-12", "_GH-12_", "GH\\-12"):
            self.assertNotRegex(rules.defang(text).upper(), r"H\\?-12")
        for length in (7, 40):
            self.assertNotRegex(rules.defang("see " + ("a123456789bcdef0" * 3)[:length]), "[0-9a-f]{7}")
        self.assertNotRegex(rules.defang("fix it aa " + "0123456789abcdef" * 2 + "01234567zz", 50), "[0-9a-f]{7}")
        for path in ("docs/20261222-notes.md", "a/1a2b3c4d5e.txt", "a/@x&y.md"):
            self.assertEqual(rules.parse_files("Files: " + rules.defang(path, 600)), rules.parse_files("Files: " + path), path)
            self.assertTrue(rules.parse_files("Files: " + path))
        for path in ("docs/a&copy.md", "src/&notes.md", "a?x=1&reg=2"):  # as a person writes it
            self.assertEqual(rules.parse_files("Files: " + path), [path])
            self.assertEqual(rules.parse_files("Files: " + rules.defang(path, 600)), [path])
        for text in ("see 1234567", "see deadbeef", "\u017fa1b2c3d4"):
            self.assertNotRegex(rules.defang(text), "[0-9a-f]{7}")
        self.assertEqual(rules.defang("Q&A <b>", markdown=False), "Q&A <b>")
        for text in ("&#x40;octocat", "&commat;octocat", "&#64;octocat", "&num;12"):
            self.assertTrue(rules.defang(text).startswith("&amp;"), text)

    def test_line_breaks_cannot_start_a_new_line_of_markup(self):
        self.assertNotIn("\n", rules.defang("a\n\n# heading\n- x"))

    def test_the_length_is_bounded(self):
        self.assertEqual(len(rules.defang("x" * 5000, 50)), 50)

    def test_the_config_is_valid_json_with_every_key_the_code_reads(self):
        for key in ("bot_login", "claim_label", "lease_days", "grace_days", "limits", "member_claims", "split_max", "suggestions"):
            self.assertIn(key, CFG)
        json.dumps(CFG)


class Slow(unittest.TestCase):
    def test_no_text_of_a_stranger_takes_long_to_read(self):
        """Each of these took seconds to minutes with a pattern that could match blanks in many ways."""
        texts = [" " * 40000 + "x", "files" + " " * 40000 + "x", "- **" + " \t" * 20000, "<!--" * 10000, "<!-- -" * 6000,
                 "fixes " * 6000, "fixes" + " " * 19000 + "x", "/" * 20000, "C:/" + "a/" * 9000]
        start = time.process_time()
        for text in texts:
            rules.parse_files(text)
            rules.closes(text)
            rules.parse_command(text)
            rules.defang(text)
        self.assertLess(time.process_time() - start, 2.0)

    def test_comments_are_cut_out_in_one_pass_as_before(self):
        for text, want in (("a <!-- x --> b", "a  b"), ("a <!-- x", "a "), ("<!-- a --><!-- b -->c", "c"), ("<!---->x", "x"), ("a --> b", "a --> b"), ("", "")):
            self.assertEqual(rules.strip_html_comments(text), want)


if __name__ == "__main__":
    unittest.main()

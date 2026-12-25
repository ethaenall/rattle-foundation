#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Planted bugs in the task system: each must be caught by a test, or the tests have a blind spot.

    python3 -B tools/tasks/controls.py            # run every control
    python3 -B tools/tasks/controls.py --list     # name them

Each control is (file, exact text, replacement, test module, the tests that must fail), in the way of
tools/ci/controls.py. The text must occur exactly once in the file, so a control whose context moved
is an error and never a silent pass. The bug is planted in a copy of the files in a temporary folder
and the module's tests run there. The control is caught when every named test fails and nothing
errors. Each bug is a plausible regression: a refusal that stops refusing, a trust check that
trusts, a replay that answers twice.
"""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parents[2]
T = "tools/tasks/"
WF = ".github/workflows/tasks.yml"

CONTROLS = [
    # --- rules.py: what a command, a file list and the hidden state are
    (T + "rules.py", "    elif MANGLED.match(first):", "    elif False:",
     "test_rules", "test_git_bash_turns_the_slash_into_a_windows_path"),
    (T + "rules.py", "    elif RUSTBOT.match(first):", "    elif False:",
     "test_rules", "test_rustbot_spellings_are_understood"),
    (T + "rules.py", '    first, _, rest = text.partition("\\n")', '    first, rest = text.replace("\\n", " "), ""',
     "test_rules", "test_only_the_first_line_counts"),
    (T + "rules.py", '        if not isinstance(s.get("lease"), int) or not 1 <= s["lease"] <= 365:', "        if False:",
     "test_rules", "test_a_holder_without_a_good_time_or_lease_is_refused"),
    (T + "rules.py", '        return ("remind" if now >= due else "ok")', '        return ("remind" if now > due else "ok")',
     "test_rules", "test_quiet_for_the_lease_then_a_reminder_then_free"),
    (T + "rules.py", "    if reminded and last > reminded:", "    if False:",
     "test_rules", "test_a_sign_of_life_restarts_the_lease_and_spends_the_reminder"),
    (T + "rules.py", "    lines = strip_html_comments((body", "    lines = ((body",
     "test_rules", "test_the_placeholder_in_an_html_comment_is_not_a_file"),
    (T + "rules.py", '    if a == b or b.startswith(a + "/") or a.startswith(b + "/"):', "    if a == b:",
     "test_rules", "test_overlap_is_a_folder_a_file_or_a_glob"),
    (T + "rules.py", '    t = re.sub(r"@(?=[A-Za-z0-9_])", "@" + ZWSP, t)', "    t = t",
     "test_rules", "test_a_mention_a_reference_and_a_link_are_defused"),
    (T + "rules.py", "        if m.group(1) and (repo is None or m.group(1).lower() != repo.lower()):", "        if False:",
     "test_rules", "test_which_issues_a_pull_request_promises_to_close"),
    (T + "rules.py", "        if len(parts) > cfg[\"split_max\"]:", "        if len(parts) > 10 ** 6:",
     "test_rules", "test_bad_lists_say_what_is_wrong"),
    # --- bot.py: who wins, who is believed, what is never done twice
    (T + "bot.py", 'for c in sorted(comments, key=lambda c: c["id"]):\n            if self.is_bot(c.get("user")) or', 'for c in sorted(comments, key=lambda c: -c["id"]):\n            if self.is_bot(c.get("user")) or',
     "test_bot", "test_two_claims_in_the_same_second_have_one_winner_whatever_order_the_runs_start_in"),
    (T + "bot.py", '        return u.get("login") == self.cfg["bot_login"] and u.get("type") == "Bot"', "        return True",
     "test_bot", "test_a_human_cannot_forge_the_hidden_state"),
    (T + "bot.py", '        if "pull_request" in issue or self.is_bot(comment.get("user")) or', '        if "pull_request" in issue or',
     "test_bot", "test_bots_are_ignored_and_the_bot_cannot_answer_itself"),
    (T + "bot.py", "        if len(mine) >= allowed:", "        if len(mine) > allowed:",
     "test_bot", "test_a_newcomer_holds_one_task_then_more_after_merged_pull_requests"),
    (T + "bot.py", "        if holder:\n            if state and state.get(\"holder\") == holder and self.free_on", "        if False:\n            if state and state.get(\"holder\") == holder and self.free_on",
     "test_bot", ("test_a_taken_task_says_who_has_it_until_when_and_what_is_free", "test_two_claims_in_the_same_second_have_one_winner_whatever_order_the_runs_start_in")),
    (T + "bot.py", '        return [r["content"] for r in reactions if (r.get("user") or {}).get("login") == self.cfg["bot_login"]]', "        return []",
     "test_bot", "test_a_run_for_a_comment_that_was_done_does_nothing_again"),
    (T + "bot.py", '        if any(self.by_bot(c) and marker in c.get("body", "") for c in comments):\n            return\n        self.c.post(f"/issues/{n}/comments", {"body": f"{text}',
     '        if False:\n            return\n        self.c.post(f"/issues/{n}/comments", {"body": f"{text}',
     "test_bot", "test_a_failed_reaction_is_retried_by_the_sweep_without_a_second_answer"),
    (T + "bot.py", '        if who not in [a["login"] for a in done.get("assignees", [])]:', "        if False:",
     "test_bot", "test_a_person_who_cannot_be_assigned_gets_an_answer_and_no_claim"),
    (T + "bot.py", '            if p["user"]["login"] == holder and (says or p["number"] == linked):', '            if False:',
     "test_bot", "test_a_push_to_the_linked_pull_request_counts"),
    (T + "bot.py", '                 if (c.get("user") or {}).get("login") == holder and not self.by_bot(c)]', '                 if (c.get("user") or {}).get("login") == "nobody" and not self.by_bot(c)]',
     "test_bot", "test_a_comment_of_the_holder_restarts_the_lease"),
    (T + "bot.py", '        if any(self.by_bot(c) and marker in c.get("body", "") for c in self.comments(pr["number"])):', "        if False:",
     "test_bot", "test_a_pull_request_for_a_task_somebody_else_holds_gets_one_friendly_comment"),
    (T + "bot.py", "            s = have.get(i)\n", "            s = None\n",
     "test_bot", "test_an_error_in_the_middle_leaves_the_parts_that_exist_and_the_next_run_finishes_it"),
    (T + "bot.py", "        if total + len(parts) > 100:", "        if total + len(parts) > 10 ** 6:",
     "test_bot", "test_more_than_a_hundred_sub_issues_is_refused"),
    (T + "bot.py", '        if not cmd or cmd.name != "split" or rules.digest(cmd.rest) != m.group(3):', '        if not cmd or cmd.name != "split":',
     "test_bot", "test_a_list_edited_after_the_member_was_asked_is_not_confirmed"),
    (T + "bot.py", "        if holder != who and not member:", "        if False:",
     "test_bot", "test_somebody_else_cannot_release_but_a_member_can"),
    (T + "bot.py", "        if not member:\n            raise Refusal(f\"@{who} only a member can give", "        if False:\n            raise Refusal(f\"@{who} only a member can give",
     "test_bot", "test_a_non_member_cannot_assign"),
    (T + "bot.py", '        if self.cfg["claim_label"] not in v["labels"]:\n            self.c.post', '        if False:\n            self.c.post',
     "test_bot", "test_a_label_taken_off_by_hand_comes_back"),
    (T + "bot.py", '        if not state and self.cfg["claim_label"] not in v["labels"]:', "        if False:",
     "test_bot", "test_somebody_assigned_by_hand_is_left_alone_and_keeps_the_task"),
    (T + "bot.py", '            if v["claimed"] or (state and state.get("holder")):', "            if False:",
     "test_bot", "test_somebody_taken_off_by_hand_frees_the_task"),
    (T + "bot.py", '            if self.is_bot(pr["user"]):\n                continue', "            if False:\n                continue",
     "test_bot", "test_a_bot_pull_request_is_ignored"),
    # --- what a stranger could do
    (T + "bot.py", '        if origin is c and not (member or self.merged(who) >= ', '        if origin is c and not (member or holder == who or self.merged(who) >= ',
     "test_bot", "test_a_holder_without_a_merged_pull_request_cannot_make_issues_in_bulk"),
    (T + "bot.py", '            if self.over_limit(author, n, pr.get("author_association") in MEMBERS):', "            if False:",
     "test_bot", "test_pull_requests_do_not_go_round_the_limit_of_claims"),
    (T + "bot.py", "            if e.status in (404, 410):\n                raise Refusal(f\"@{who} `after:", "            if False:\n                raise Refusal(f\"@{who} `after:",
     "test_bot", "test_a_split_that_waits_for_an_issue_that_does_not_exist_gets_an_answer_and_makes_nothing"),
    (T + "rules.py", "`after: {defang(tok, 40)}`", "`after: {tok}`", "test_bot", "test_the_answer_to_a_bad_list_mentions_nobody"),
    (T + "rules.py", "#(\\d{1,9})(?!\\d)", "#(\\d+)", "test_bot", "test_a_number_that_is_no_number_does_not_stop_the_run"),
    (T + "rules.py", '        line = " ".join(line.split())        #', "        pass        #", "test_rules", "test_no_text_of_a_stranger_takes_long_to_read"),
    # --- board.py: the page that shows who is working on what
    (T + "board.py", '.replace("|", "\\\\|")', "", "test_board", "test_a_strangers_title_can_do_nothing_on_the_page"),
    (T + "board.py", '            and r["user"]["login"] == cfg["bot_login"]]', "            ]",
     "test_board", "test_a_page_that_somebody_else_wrote_is_not_taken_for_ours"),
    (T + "board.py", '    if (page.get("body") or "").replace("\\r\\n", "\\n").strip() == text.strip():', "    if False:",
     "test_board", "test_the_page_is_made_once_and_then_written_only_when_something_changed"),
    (T + "board.py", ', exclude={v["number"] for v in easy})', ")", "test_board", "test_free_tasks_are_offered_and_taken_ones_and_tracking_issues_are_not"),
    (T + "run.py", '    b.attempt("the page", board.refresh, client, b.cfg, b.now())\n', "",
     "test_board", "test_both_runs_of_the_workflow_keep_the_page_and_a_failure_there_does_not_undo_a_claim"),
    # --- free.py and api.py
    (T + "free.py", '        elif b.get("state_reason") == "not_planned":', "        elif False:",
     "test_tools", "test_a_blocker_closed_as_not_planned_still_blocks_and_a_completed_one_does_not"),
    (T + "free.py", '        if quiet > cfg["pr_quiet_days"]:', "        if False:",
     "test_tools", "test_a_long_dead_pull_request_no_longer_covers_a_task"),
    (T + "api.py", "            if len(chunk) < PAGE:", "            if True:",
     "test_tools", "test_paging_follows_pages_until_a_short_one"),
    (T + "api.py", '        if self.readonly and method != "GET":', "        if False:",
     "test_tools", "test_the_tool_never_writes"),
    (T + "run.py", "    b = bot.Bot(client, now=now)", "    b = bot.Bot(client)",
     "test_board", "test_both_runs_of_the_workflow_keep_the_page_and_a_failure_there_does_not_undo_a_claim"),
    (T + "run.py", "    b = bot.Bot(client, now=now)", "    b = bot.Bot(client)",
     "test_tools", "test_the_log_never_repeats_what_a_stranger_wrote"),
    (T + "run.py", '    return 1 if b.errors else 0', "    return 0",
     "test_tools", "test_an_event_file_is_read_and_a_failure_is_a_red_run"),
    # --- the workflow
    (WF, "        run: python3 -B tools/tasks/run.py event", "        run: echo \"${{ github.event.comment.body }}\" | python3 -B tools/tasks/run.py event",
     "test_tools", "test_no_run_script_reads_a_github_expression"),
    (WF, "      github.event.comment.user.type != 'Bot' &&\n", "",
     "test_tools", "test_the_comment_job_ignores_bots_and_pull_requests_and_only_wakes_for_commands"),
    (WF, "      !github.event.issue.pull_request &&\n", "",
     "test_tools", "test_the_comment_job_ignores_bots_and_pull_requests_and_only_wakes_for_commands"),
    (WF, "  workflow_dispatch:\n\npermissions: {}", "  workflow_dispatch:\n  pull_request_target:\n\npermissions: {}",
     "test_tools", "test_permissions_are_minimal"),
    (WF, "      github.event_name != 'issue_comment' &&\n      github.ref == format('refs/heads/{0}', github.event.repository.default_branch)", "      github.event_name != 'issue_comment'",
     "test_tools", "test_the_scheduled_run_only_runs_from_the_default_branch"),
    ('tools/tasks/rules.py', '    t = t.replace("\\\\", "\\\\" + ZWSP)  # GH\\-12 is GH-12 in Markdown\n', '', 'test_rules', 'test_other_spellings_of_a_link_or_a_mention_are_defused'),
    ('tools/tasks/rules.py', '    t = re.sub(r"(?ai)(?<![0-9a-z])[0-9a-f]{7,}", lambda m: ZWSP.join(re.findall(".{1,6}", m[0])), t)\n', '', 'test_rules', 'test_other_spellings_of_a_link_or_a_mention_are_defused'),
    ('tools/tasks/rules.py', '    t = re.sub(r"(?ai)(#|(?<![a-z0-9])GH-)(?=[0-9])", r"\\1" + ZWSP, t)\n', '    t = re.sub(r"#(?=\\d)", "#" + ZWSP, t)\n', 'test_rules', 'test_other_spellings_of_a_link_or_a_mention_are_defused'),
    ('tools/tasks/rules.py', '    t = re.sub(r"\\](?=[(\\[])", "]" + ZWSP, t)  # [text](url) and [text][name]\n', '', 'test_rules', 'test_a_link_to_another_site_is_defused'),
    ('tools/tasks/rules.py', '    t = re.sub(r"(?i)(:(?=//)|www(?=\\.))", r"\\1" + ZWSP, t)  # an address that GitHub makes a link\n', '', 'test_rules', ('test_a_link_to_another_site_is_defused', 'test_other_spellings_of_a_link_or_a_mention_are_defused')),
    ('tools/tasks/rules.py', '    if markdown:\n        t = t.replace("&", "&amp;")', '    if True:\n        t = t.replace("&", "&amp;")', 'test_rules', 'test_other_spellings_of_a_link_or_a_mention_are_defused'),
    ('tools/tasks/rules.py', '    raw = raw.replace(ZWSP, "").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")\n', '', 'test_rules', 'test_other_spellings_of_a_link_or_a_mention_are_defused'),
]

COPY = [T.rstrip("/"), WF] + [p for p in ["tools/ci/workflow_rules.py"] if (ROOT / p).exists()]
RESULT = re.compile(r"^(FAIL|ERROR): (\w+) \(", re.M)


def apply(base, rel, old, new):
    path = base / rel
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"task-controls: the text of a control on {rel} occurs {text.count(old)} times, not once; repair the control\n{old[:80]!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def run(control):
    rel, old, new, module, test = control
    with tempfile.TemporaryDirectory(prefix="task-controls-") as tmp:
        base = pathlib.Path(tmp)
        for item in COPY:
            src = ROOT / item
            dst = base / item
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(src, dst)
        apply(base, rel, old, new)
        out = subprocess.run([sys.executable, "-B", "-m", "unittest", module], cwd=base / "tools" / "tasks",
                             capture_output=True, text=True, timeout=600)
    found = RESULT.findall(out.stderr)
    fails = {name for what, name in found if what == "FAIL"}
    errors = {name for what, name in found if what == "ERROR"}
    if out.returncode != 0 and not found:
        errors = {"(the module did not run: " + (out.stderr.strip().splitlines() or ["?"])[-1] + ")"}
    return fails, errors


def names(test):
    return "+".join(test) if isinstance(test, tuple) else test


def main(argv):
    if "--list" in argv:
        for rel, _, _, module, test in CONTROLS:
            print(f"{rel}: {module}.{names(test)}")
        return 0
    bad = 0
    # Each control runs in a copy of its own; the report keeps the order of the list.
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        for control, (fails, errors) in zip(CONTROLS, pool.map(run, CONTROLS)):
            rel, _, _, module, test = control
            want = set(test) if isinstance(test, tuple) else {test}
            if want <= fails | errors and not any(e.startswith('(the module') for e in errors):
                print(f"caught  {module}.{names(test)}")
                continue
            bad += 1
            why = "no test failed" if not fails and not errors else f"failed {sorted(fails)}, errored {sorted(errors)}"
            print(f"MISSED  {module}.{names(test)} ({rel}): {why}")
    print(f"task-controls: {len(CONTROLS) - bad} of {len(CONTROLS)} caught")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

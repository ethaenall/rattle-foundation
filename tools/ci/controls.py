#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Negative controls for the CI tools themselves: plant a bug, require its tests to fail.

    python3 -B tools/ci/controls.py           # run every control
    python3 -B tools/ci/controls.py --list    # name them

Each control is (file, exact text, replacement, test module, the tests that must fail).
The text must occur exactly once, so a control whose context moved is an error, never a
silent pass. The bug is planted in a copy of the tools and workflows in a temporary folder;
the module's tests run there, and the control is caught only when exactly the named tests fail
and nothing errors. Any other result (no failure, another test failing, an import error)
fails this script. Each bug is a plausible regression of the kind a hurried change makes.

A gate that passes a skipped job, a plan that forgets a dependent crate, a workflow that
loses its `!failure()`: each is here, because a check that nobody tested can go blind.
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
CI = "tools/ci/"
WF = ".github/workflows/ci.yml"

# the steps `busy` and `ask` of the job `changed` in nightly.yml, in the right order and swapped
ORDER_OK = "      # The scheduled night always runs. It takes at most 8 of the 20 jobs of the plan (max-parallel 4 for the tests and 4 for the\n      # proofs below), so pull requests keep at least 12. A night started by hand first looks whether a pull request that\n      # touches rattle/ or antt/ is running (or whether GitHub cannot say), and then ENDS RED instead of starting: a green run\n      # would count as \"checked\" for this commit, and the scheduled night would skip it. It comes BEFORE `ask`: a step that stops the job\n      # leaves no `changed` output, and `report` starts only on `changed == 'true'` (the output of a failed job is still read).\n      - id: busy\n        if: ${{ github.event_name == 'workflow_dispatch' }}\n        env:\n          GH_TOKEN: ${{ github.token }}\n          REPO: ${{ github.repository }}\n        run: |\n          said=$(python3 -B tools/ci/lanes.py busy --repo \"$REPO\" --workflow ci.yml --prefix rattle/ --prefix antt/ --github-output \"$GITHUB_OUTPUT\")\n          echo \"$said\"\n          case \"$said\" in\n            busy=true*)\n              echo \"**The night did not start** ($said). The run is red on purpose; start it again when the pull requests are through.\" >> \"$GITHUB_STEP_SUMMARY\"\n              exit 1;;\n          esac\n      - id: ask\n        env:\n          GH_TOKEN: ${{ github.token }}\n          REPO: ${{ github.repository }}\n          SHA: ${{ github.sha }}\n          EVENT: ${{ github.event_name }}\n        run: |\n          # A manual run always runs; the night asks.\n          if [ \"$EVENT\" = schedule ]; then\n            python3 -B tools/ci/lanes.py changed --repo \"$REPO\" --workflow nightly.yml --sha \"$SHA\" --github-output \"$GITHUB_OUTPUT\"\n          else\n            echo \"changed=true\" >> \"$GITHUB_OUTPUT\"\n          fi\n"
ORDER_BAD = "      - id: ask\n        env:\n          GH_TOKEN: ${{ github.token }}\n          REPO: ${{ github.repository }}\n          SHA: ${{ github.sha }}\n          EVENT: ${{ github.event_name }}\n        run: |\n          # A manual run always runs; the night asks.\n          if [ \"$EVENT\" = schedule ]; then\n            python3 -B tools/ci/lanes.py changed --repo \"$REPO\" --workflow nightly.yml --sha \"$SHA\" --github-output \"$GITHUB_OUTPUT\"\n          else\n            echo \"changed=true\" >> \"$GITHUB_OUTPUT\"\n          fi\n      # The scheduled night always runs. It takes at most 8 of the 20 jobs of the plan (max-parallel 4 for the tests and 4 for the\n      # proofs below), so pull requests keep at least 12. A night started by hand first looks whether a pull request that\n      # touches rattle/ or antt/ is running (or whether GitHub cannot say), and then ENDS RED instead of starting: a green run\n      # would count as \"checked\" for this commit, and the scheduled night would skip it. It comes BEFORE `ask`: a step that stops the job\n      # leaves no `changed` output, and `report` starts only on `changed == 'true'` (the output of a failed job is still read).\n      - id: busy\n        if: ${{ github.event_name == 'workflow_dispatch' }}\n        env:\n          GH_TOKEN: ${{ github.token }}\n          REPO: ${{ github.repository }}\n        run: |\n          said=$(python3 -B tools/ci/lanes.py busy --repo \"$REPO\" --workflow ci.yml --prefix rattle/ --prefix antt/ --github-output \"$GITHUB_OUTPUT\")\n          echo \"$said\"\n          case \"$said\" in\n            busy=true*)\n              echo \"**The night did not start** ($said). The run is red on purpose; start it again when the pull requests are through.\" >> \"$GITHUB_STEP_SUMMARY\"\n              exit 1;;\n          esac\n"


CONTROLS = [
    # --- plan.py: the mounts' source must select the AnTT proofs job
    (CI + "plan.py", '"lib": bool(self.antt_lib or self.mounts or self.postgres or self.full),', '"lib": bool(self.antt_lib or self.postgres or self.full),',
     "test_plan", "test_the_reference_mounts_and_their_source_select_the_library_check_only"),
    # --- plan.py: the PostgreSQL crate must select it too, for the framing proof, and the job must check that proof
    (CI + "plan.py", '"lib": bool(self.antt_lib or self.mounts or self.postgres or self.full),', '"lib": bool(self.antt_lib or self.mounts or self.full),',
     "test_plan", ("test_the_postgres_crate_selects_the_library_check_and_no_antt_test",
                   "test_a_green_ci_ok_needs_the_framing_proof_checked_never_a_silent_skip",
                   "test_the_postgres_rule_and_the_quiet_stack_rule_meet_without_taking_from_each_other")),
    (WF, '      - name: The proof about the first PostgreSQL message checks\n        run: ./target/release/antt check --no-cache ../stack/postgres/src/framing/src\n', "",
     "test_plan", "test_the_antt_job_checks_the_framing_proof_with_the_checker_it_built"),
    # A required check is judged by the newest run of its workflow: no run may leave it out (#549 stayed blocked after edits).
    (WF, 'types: [opened, synchronize, reopened, ready_for_review]', 'types: [opened, synchronize, reopened, ready_for_review, edited]',
     "test_workflow_rules", 'test_ci_does_not_run_on_an_edit_and_runs_again_on_a_reopen'),
    (WF, 'types: [opened, synchronize, reopened, ready_for_review]', 'types: [opened, synchronize, ready_for_review]',
     "test_workflow_rules", 'test_ci_does_not_run_on_an_edit_and_runs_again_on_a_reopen'),
    (WF, "    name: ci-ok\n", "    name: ${{ github.event.action == 'edited' && 'ci-edit' || 'ci-ok' }}\n",
     "test_workflow_rules", 'test_every_run_of_a_required_checks_workflow_makes_the_check'),
    (WF, "    if: ${{ always() }}\n    needs: [plan, stage1-repo", "    if: ${{ always() && github.event.action != 'edited' }}\n    needs: [plan, stage1-repo",
     "test_workflow_rules", 'test_every_run_of_a_required_checks_workflow_makes_the_check'),
    ('.github/workflows/description.yml', "    name: description\n    runs-on", "    name: description\n    if: ${{ github.event.action != 'edited' }}\n    runs-on",
     "test_workflow_rules", 'test_every_run_of_a_required_checks_workflow_makes_the_check'),
    (WF, "        if: ${{ github.event_name == 'pull_request' && github.event.pull_request.base.ref != github.event.repository.default_branch }}", "        if: ${{ github.event_name == 'pull_request' && false }}",
     "test_workflow_rules", 'test_the_gate_is_red_for_a_base_that_is_not_the_default'),
    (WF, "    if: ${{ !cancelled() && !failure() && needs.plan.result == 'success' && github.event_name != 'merge_group' && fromJSON(needs.plan.outputs.plan).lean[0]", "    if: ${{ !cancelled() && !failure() && github.event_name != 'merge_group' && fromJSON(needs.plan.outputs.plan).lean[0]",
     "test_workflow_rules", 'test_a_job_that_runs_when_another_was_skipped_still_needs_the_plan_to_have_run'),
    # A compiler out of the cache is used only if main published its sum.
    ('.github/workflows/ci.yml', '      fresh: ${{ steps.said.outputs.fresh }}', '      fresh: ${{ steps.look.outputs.cache-hit }}',
     'test_workflow_rules', 'test_the_stamp_calls_an_entry_fresh_only_if_main_published_a_sum_for_it'),
    ('.github/workflows/ci.yml', '            elif python3 -B trusted/tools/ci/compiler.py main-sums --key "$KEY" --repo "$REPO" > "$RUNNER_TEMP/sums"; then', '            elif true; then',
     'test_workflow_rules', 'test_the_stamp_calls_an_entry_fresh_only_if_main_published_a_sum_for_it'),
    ('.github/workflows/ci.yml', '  rattle-tests:\n    name: Rattle tests, shard ${{ matrix.index }} of ${{ matrix.of }}\n    needs: [plan, rattle-select, rattle-compiler, rattle-stamp, rattle-remote]\n    if: ${{ !cancelled() && (needs.rattle-remote.result != \'success\' || needs.rattle-remote.outputs.outcome != \'pass\' || vars.BUILDBUDDY_COMPARE == \'on\') && needs.rattle-stamp.result == \'success\' && needs.rattle-select.result == \'success\' && contains(fromJSON(\'["success", "skipped"]\'), needs.rattle-compiler.result) }}\n    runs-on: ubuntu-latest\n    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n      actions: read\n', '  rattle-tests:\n    name: Rattle tests, shard ${{ matrix.index }} of ${{ matrix.of }}\n    needs: [plan, rattle-select, rattle-compiler, rattle-stamp, rattle-remote]\n    if: ${{ !cancelled() && (needs.rattle-remote.result != \'success\' || needs.rattle-remote.outputs.outcome != \'pass\' || vars.BUILDBUDDY_COMPARE == \'on\') && needs.rattle-stamp.result == \'success\' && needs.rattle-select.result == \'success\' && contains(fromJSON(\'["success", "skipped"]\'), needs.rattle-compiler.result) }}\n    runs-on: ubuntu-latest\n    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n',
     'test_workflow_rules', 'test_the_jobs_that_ask_what_main_published_may_read_the_runs_of_the_repository'),
    ('.github/workflows/ci.yml', '      contents: read\n      actions: read\n    outputs:\n      outcome:', '      contents: read\n    outputs:\n      outcome:',
     'test_workflow_rules', 'test_the_jobs_that_ask_what_main_published_may_read_the_runs_of_the_repository'),
    ('.github/actions/bazel/action.yml', 'if ! python3 -B "$TOOLS/tools/ci/compiler.py" verify --key "$KEY"', 'if false && python3 -B "$TOOLS/tools/ci/compiler.py" verify --key "$KEY"',
     'test_workflow_rules', 'test_the_bazel_action_compares_what_it_restored_with_what_main_published_before_it_uses_it'),
    ('.github/actions/bazel/action.yml', 'if [ "$EXACT" = true ]; then\n            echo "::error::', 'if [ "$EXACT" = never ]; then\n            echo "::error::',
     'test_workflow_rules', 'test_the_bazel_action_compares_what_it_restored_with_what_main_published_before_it_uses_it'),
    ('.github/actions/compiler/action.yml', '        if ! python3 -B "$TOOLS/tools/ci/compiler.py" verify --key "$KEY" --repo "$REPO" --file "$RUNNER_TEMP/compiler/rattle"; then\n          echo "::warning::the cached compiler is not one that main published: it is not used, the seed builds the tree"\n          rm -rf "$RUNNER_TEMP/compiler"\n        fi', '        true',
     'test_workflow_rules', 'test_the_compiler_action_builds_only_with_a_compiler_that_main_published'),
    ('.github/actions/publish/action.yml', "      if: ${{ github.event_name == 'push' && github.ref == 'refs/heads/main' }}\n", '',
     'test_workflow_rules', 'test_only_a_push_to_main_publishes_and_both_places_that_store_a_compiler_do'),
    ('.github/workflows/compiler.yml', "        if: ${{ steps.said.outputs.published == 'false' }}\n        uses: ./.github/actions/publish", '        uses: ./.github/actions/publish',
     'test_workflow_rules', 'test_only_a_push_to_main_publishes_and_both_places_that_store_a_compiler_do'),
    ('tools/ci/compiler.py', 'run.get("head_branch") != "main" or run.get("head_repository_id") != run.get("repository_id")', 'False',
     'test_compiler', 'test_an_artifact_of_a_pull_request_or_a_fork_is_not_main'),
    ('tools/ci/compiler.py', '(info.get("event"), info.get("path"), info.get("head_branch"), info.get("status"), info.get("conclusion")) != ("push", PUBLISHER, "main", "completed", "success")', 'False',
     'test_compiler', 'test_a_run_that_is_not_a_successful_push_of_the_publishing_workflow_of_this_repository_is_not_main'),
    ('tools/ci/compiler.py', '(info.get("head_repository") or {}).get("full_name") != repo', 'False',
     'test_compiler', 'test_a_run_that_is_not_a_successful_push_of_the_publishing_workflow_of_this_repository_is_not_main'),
    ('tools/ci/compiler.py', 'if m and not other.get("expired"):', 'if m:',
     'test_compiler', 'test_an_expired_artifact_and_a_name_of_another_tree_are_not_taken'),
    ('tools/ci/compiler.py', 'if not STAMP.match(stamp) or not REPO.match(repo):', 'if False:',
     'test_compiler', 'test_a_stamp_or_a_repository_that_is_not_one_is_refused_before_anything_is_asked'),
    ('tools/ci/compiler.py', '        if mine in sums:', '        if True:',
     'test_compiler', 'test_the_command_verifies_a_file_only_when_main_published_its_sum'),
    ('tools/ci/compiler.py', 'if artifact.get("expired") or run.get("head_branch")', 'if run.get("head_branch")',
     'test_compiler', 'test_an_expired_artifact_and_a_name_of_another_tree_are_not_taken'),
    ('tools/ci/compiler.py', '&per_page=100&page={page}"', '&per_page=100"',
     'test_compiler', 'test_artifacts_of_forks_that_fill_the_first_pages_do_not_hide_what_main_published'),
    ('tools/ci/compiler.py', 'if len(found) < 100 or enough():', 'if len(found) < 100:',
     'test_compiler', 'test_no_page_is_asked_for_after_the_one_with_main_s_run_and_never_more_than_the_limit'),
    # The check of our own proofs is required, and reports in the merge queue.
    ('.github/rulesets/main.json', ',\n          { "context": "contracts", "integration_id": 15368 }', '',
     'test_workflow_rules', 'test_every_required_check_has_a_workflow_that_runs_for_both_events_and_for_every_path'),
    ('.github/workflows/contracts.yml', '  merge_group:\n    types: [checks_requested]\n', '',
     'test_workflow_rules', 'test_every_required_check_has_a_workflow_that_runs_for_both_events_and_for_every_path'),
    ('.github/workflows/contracts.yml', "        if: ${{ github.event_name == 'merge_group' }}\n", "        if: ${{ github.event_name == 'never' }}\n",
     'test_workflow_rules', 'test_the_contracts_job_does_nothing_in_the_merge_queue_and_reads_the_change_only_for_a_pull_request'),
    ('.github/workflows/contracts.yml', "      - name: Compare the contracts with the base\n        if: ${{ github.event_name == 'pull_request' }}\n", '      - name: Compare the contracts with the base\n',
     'test_workflow_rules', 'test_the_contracts_job_does_nothing_in_the_merge_queue_and_reads_the_change_only_for_a_pull_request'),
    # --- check.py: a failing step must not fill the summary past what GitHub takes
    ("tools/check.py", 'kept = [r if len(r) <= width else r[:width] + f" ... ({len(r) - width} more characters)" for r in rows[-lines:]]',
     "kept = list(rows[-lines:])", "test_steps", "test_one_huge_line_or_many_lines_stay_far_below_the_size_github_takes"),
    ("tools/check.py", "rows[-lines:]]\n    cut =", "rows]\n    cut =",
     "test_steps", "test_one_huge_line_or_many_lines_stay_far_below_the_size_github_takes"),
    # --- steps.py: a folder of tests that no job runs is not noticed, as those of cargo-rattle were not
    (CI + "steps.py", "    left = folders - run - set(BY_HAND)\n", "    left = set()\n",
     "test_steps", ("test_a_folder_of_tests_that_nobody_runs_is_found", "test_a_workflow_that_only_names_the_folder_does_not_run_its_tests")),
    (CI + "steps.py", 'r"test_[\\w-]*\\.py", workflows)', 'r"", workflows)',
     "test_steps", "test_a_workflow_that_only_names_the_folder_does_not_run_its_tests"),
    # --- gate.py: the one required check
    # A required job that was skipped passes.
    (CI + "gate.py", "        elif job in required and result != PASSED:", "        elif job in required and result == \"failure\":",
     "test_gate", ("test_a_skipped_required_job_is_red", "test_a_cancelled_required_job_is_red",
                   "test_the_command_line_exits_one_when_red_and_zero_when_green", "test_the_report_names_each_problem",
                   "test_a_pass_does_not_excuse_the_compiler_job", "test_a_pass_excuses_the_test_and_proof_jobs_and_no_others",
                   "test_a_pass_with_no_count_or_no_outputs_is_not_a_pass", "test_a_remote_run_that_is_not_in_the_gates_needs_excuses_nothing",
                   "test_every_answer_but_pass_leaves_the_skipped_jobs_red", "test_skipped_jobs_with_no_remote_run_are_red",
                   "test_the_run_itself_must_have_succeeded")),
    # A job that nothing required, and that was cancelled, passes.
    (CI + "gate.py", 'FINE_WHEN_NOT_REQUIRED = {"success", "skipped"}', 'FINE_WHEN_NOT_REQUIRED = {"success", "skipped", "cancelled"}',
     "test_gate", "test_a_cancelled_job_that_nothing_required_is_still_red"),
    # A required job that the gate does not wait for is not noticed.
    (CI + "gate.py", "        if job not in needs:\n", "        if False:\n",
     "test_gate", "test_a_required_job_the_gate_does_not_wait_for_is_red"),
    # A plan job that was skipped or cancelled is taken for a plan.
    # --- plan.py: what a change selects
    # Only the crates that use a changed crate directly are selected.
    (CI + "plan.py", "        for name, (_, deps) in graph.items():\n            if name not in reach and deps & reach:",
     "        for name, (_, deps) in graph.items():\n            if name not in reach and deps & set(changed):",
     "test_plan", "test_a_crate_change_reaches_the_crates_built_on_it_and_no_others"),
    # A path that no rule knows no longer selects everything.
    (CI + "plan.py", '        self.full.append(f"no rule for {path}")\n', "",
     "test_plan", "test_a_path_no_rule_knows_selects_everything"),
    # The shallowest crate folder wins, so a kernel's sub-crate is taken for its parent.
    (CI + "plan.py", "(best is None or len(rel) > len(graph[best][0]))", "(best is None or len(rel) < len(graph[best][0]))",
     "test_plan", "test_the_deepest_crate_folder_wins"),
    # A draft is held to the heavy stage as well.
    (CI + "plan.py", "if not (draft and j in HEAVY)]", "if not (False and j in HEAVY)]",
     "test_plan", ("test_a_draft_does_not_require_the_heavy_stage", "test_a_draft_does_not_require_them")),
    # The merge queue stops requiring the landing gate.
    (CI + "plan.py", '            jobs += ["landing", "macos"]', '            jobs += ["macos"]',
     "test_plan", "test_the_merge_queue_adds_the_landing_gate_and_drops_the_pull_request_tests"),
    # The merge queue runs only the controls that a pull request would.
    (CI + "plan.py", '        return event == "merge_group" and bool(self.stack_files or self.rows_changed)', "        return False",
     "test_plan", ("test_the_merge_queue_runs_every_control_when_stack_changed", "test_a_change_that_only_adds_a_control_runs_the_controls_of_its_crate")),
    # An unreadable dependency graph no longer selects everything.
    (CI + "plan.py", '        p.full.append("the antt dependency graph could not be read")\n', "        pass\n",
     "test_plan", "test_an_unreadable_graph_selects_everything"),
    # A crate that was never timed counts as free, so it always lands in the quick tier.
    (CI + "plan.py", "shards.DEFAULT_SECONDS if measured else FAST_SECONDS + 1.0", "0.0",
     "test_plan", ("test_crates_that_were_never_timed_are_not_free", "test_with_no_timings_at_all_nothing_is_quick")),
    # A change to the CI no longer says where to test it.
    (CI + "gate.py", "and plan.get(\"event\") == \"pull_request\"", "and False",
     "test_gate", "test_a_change_to_the_ci_says_where_to_test_it"),
    # A change to the CI tools no longer requires their controls.
    (CI + "plan.py", "            self.ci = self.scripts = True\n", "            self.scripts = True\n",
     "test_plan", "test_a_change_to_ci_requires_its_controls"),
    # --- unread.py: a folder with no BUILD file, and what every rule reads
    (CI + "unread.py", "    if GLOBAL.search(path) and not README.match(path):\n        return None\n", "",
     "test_unread", "test_what_every_rule_reads_stays_read_but_the_readmes_of_the_bootstrap_folder"),
    (CI + "unread.py", "    if not known(build_text):\n", "    if build_text is None:\n",
     "test_unread", ("test_anything_in_doubt_is_read", "test_a_glob_that_is_not_a_list_of_strings_is_in_doubt",
                     "test_a_glob_that_may_return_folders_is_in_doubt", "test_what_computes_a_name_leaves_the_file_in_doubt")),
    (CI + "unread.py", "any(_matches(a or b, name) for a, b in STRING.findall(build_text))", "any((a or b) == name for a, b in STRING.findall(build_text))",
     "test_unread", ("test_a_file_it_names_or_globs_is_read", "test_a_folder_named_as_a_source_reads_what_is_in_it",
                     "test_a_glob_of_plain_strings_is_judged_by_its_patterns", "test_a_label_written_with_a_colon_in_the_root_build_file_reads_the_file",
                     "test_a_root_build_that_reads_the_folder_makes_it_read")),
    (CI + "unread.py", "and not (labelled is not None and labelled(name))", "",
     "test_unread", "test_a_label_of_the_root_package_in_another_build_file_makes_the_file_read"),
    # The target of a link is taken for a file that nothing reads.
    (CI + "unread.py", " or tree.linked(path) or not tree.root_at_base", " or not tree.root_at_base",
     "test_unread", ("test_the_target_of_a_link_is_read", "test_a_file_below_a_linked_folder_is_read", "test_a_chain_of_links_is_followed_to_its_end",
                     "test_a_link_that_the_change_removes_still_reads_its_target", "test_a_link_that_the_change_adds_reads_its_target",
                     "test_a_chain_of_folders_reads_every_link_on_the_way", "test_a_link_that_loops_is_in_doubt",
                     "test_a_link_through_dot_dot_after_a_link_is_in_doubt", "test_a_link_to_a_folder_in_the_middle_of_a_link_path_is_read",
                     "test_the_same_when_the_change_removes_the_link_to_the_folder")),
    # A file that Bazel loads (a deleted BUILD file, a .bzl file) is taken for a file of the root package.
    (CI + "unread.py", "    if BAZEL_FILE.search(path):\n        return None\n", "",
     "test_unread", "test_a_file_that_bazel_loads_is_never_unread"),
    # A file whose package the change deletes is taken for a file of no package.
    (CI + "unread.py", " or not tree.root_at_base(path, \"rattle\")", "",
     "test_unread", ("test_a_file_of_a_package_that_the_change_deletes_is_not_unread",)),
    (CI + "plan.py", "        if why:\n            self.docs = True\n            return self.note(path, \"rattle, \" + why)\n", "",
     "test_plan", ("test_a_new_folder_with_no_build_file_under_rattle_selects_no_bazel_target",
                   "test_the_target_of_a_link_and_a_file_of_a_deleted_package_are_selected")),
    (CI + "bazel_select.py", "            changed.remove(path)\n", "            pass\n",
     "test_bazel_select", "test_a_new_folder_with_no_build_file_reaches_nothing_and_says_so"),
    # --- stack_scope.py
    (CI + "stack_scope.py", "        if folder not in reach and deps & reach:", "        if folder not in reach and deps & changed:",
     "test_stack_scope", ("test_a_crate_change_reaches_every_crate_built_on_it", "test_parts_follow_the_number_of_controls",
                       "test_extra_crates_run_without_the_crates_built_on_them")),
    # A folder that a Rust source includes a file from is quiet again: the lsp tests would run on a changed page unseen.
    (CI + "stack_scope.py", "    return path not in included_files\n", "    return True\n",
     "test_stack_scope", ("test_a_file_that_a_rust_source_includes_is_never_quiet",)),
    # A folder in which a control plants a bug is quiet: that control would never run for a change to it.
    (CI + "stack_scope.py", "or parts[1] in planted_in:", ":",
     "test_stack_scope", "test_a_folder_that_a_control_plants_a_bug_in_is_never_quiet"),
    # test.sh may name a folder and the plan still calls it quiet.
    (CI + "stack_scope.py", '    if re.search(r"(?<![\\w.-])" + re.escape(parts[1]) + r"(?![\\w.-])", test_sh):\n        return False\n', "",
     "test_stack_scope", "test_a_folder_that_test_sh_names_is_never_quiet"),
    # A change to the code around the list is taken for a change of rows.
    (CI + "stack_scope.py", "        if [ast.dump(n) for n in rest_old] != [ast.dump(n) for n in rest_new]:\n            return None\n", "",
     "test_stack_scope", "test_a_change_to_the_code_around_the_list_runs_everything"),
    # A row counts as new only when its planted file is new: an altered row is not seen.
    (CI + "stack_scope.py", "crates = {r[0] for r in rows_new if repr(r) not in seen}", "crates = {r[0] for r in rows_new if r[1] not in {q[1] for q in rows_old}}",
     "test_stack_scope", "test_an_altered_row_names_its_crate"),
    # A row of a crate that test.sh does not build is accepted.
    (CI + "stack_scope.py", "    return crates if crates <= set(folders) else None\n", "    return crates\n",
     "test_stack_scope", "test_a_row_of_a_folder_that_test_sh_does_not_build_runs_everything"),
    # The merge queue takes a rows-only change of controls.py for a small one.
    (CI + "plan.py", "bool(self.stack_files or self.rows_changed)", "bool(self.stack_files)",
     "test_plan", "test_a_change_that_only_adds_a_control_runs_the_controls_of_its_crate"),
    # The night runs the controls of a list of crates, not of every crate.
    (".github/workflows/nightly.yml", '        run: python3 -B stack/controls.py --shard "$PART/$PARTS"\n', '        run: python3 -B stack/controls.py --shard "$PART/$PARTS" log\n',
     "test_stack_scope", "test_the_night_runs_every_planted_bug_of_stack"),
    # The report of the night does not wait for the planted bugs.
    (".github/workflows/nightly.yml", "proofs, stack-plan, stack-controls, lean]", "proofs, lean]",
     "test_stack_scope", "test_a_red_part_makes_the_night_red"),
    # A folder becomes quiet by itself, without being named in QUIET.
    (CI + "stack_scope.py", "parts[1] not in QUIET or ", "",
     "test_stack_scope", "test_a_new_folder_is_not_quiet_by_itself"),
    # controls.py is run, not read.
    (CI + "stack_scope.py", "            return ast.literal_eval(node.value)\n",
     "            ns = {\"__name__\": \"x\", \"__file__\": str(path)}\n            exec(Path(path).read_text(encoding=\"utf-8\"), ns)\n            return ns[\"CONTROLS\"]\n",
     "test_stack_scope", "test_controls_are_read_as_data_and_never_run"),
    # --- shards.py
    # The longest program goes on the fullest shard.
    (CI + "shards.py", "        i = min(range(n), key=lambda j: (load[j], j))", "        i = max(range(n), key=lambda j: (load[j], j))",
     "test_shards", ("test_the_split_is_even_by_time", "test_the_commands_of_all_shards_together_run_every_program")),
    # A program that has no time is weighed as nothing.
    (CI + "shards.py", "return {u: max(known.get(whole(u)[0], default) / whole(u)[2], 0.1) for u in units}", "return {u: known.get(whole(u)[0], 0.0) / whole(u)[2] for u in units}",
     "test_shards", "test_a_unit_without_a_time_gets_the_median_never_zero"),
    # The doc tests are never run.
    # A program of any length stays in a pull request's shards.
    (CI + "shards.py", "if sec > HEAVY_SECONDS and pieces_of(u, timings) == 1}", "if sec > 10 ** 9}",
     "test_shards", ("test_a_program_too_long_for_a_pull_request_is_left_to_the_merge_queue",
                     "test_a_program_that_can_be_cut_is_no_longer_left_to_the_merge_queue")),
    # The doc tests go on the same cargo call as the other targets, which cargo refuses.
    (CI + "shards.py", '            lines.append(cargo + " --doc")', '            lines.append(cargo + " " + " ".join(args) + " --doc")',
     "test_shards", ("test_the_doc_tests_never_share_a_cargo_call_with_other_targets",
                     "test_the_commands_of_all_shards_together_run_every_program")),
    (CI + "shards.py", 'if t.get("doctest", True) and "lib" in kind:', "if False:",
     "test_shards", ("test_the_units_of_a_crate_are_its_programs", "test_the_commands_of_all_shards_together_run_every_program",
                     "test_a_skipped_program_is_left_out_and_the_crate_is_then_named_by_its_programs")),
    # A cut of a program: the first test of every piece is skipped, so the last piece runs one too few and the first is run twice.
    (CI + "shards.py", "    return sorted(mine + [name for name in names if name not in heavy][k - 1::n])",
     "    return sorted(mine + [name for name in names if name not in heavy][k::n])",
     "test_shards", ("test_the_pieces_cover_every_test_name_once", "test_the_slow_tests_are_spread_over_the_pieces_and_every_test_is_still_run_once",
                     "test_a_piece_runs_its_names_with_exact_and_fails_when_a_test_fails")),
    # The slow tests are not spread: every piece takes the ones that its names happen to give it.
    (CI + "shards.py", "    heavy = {name: sec for name, sec in (slow or {}).items() if name in present}", "    heavy = {}",
     "test_shards", "test_the_slow_tests_are_spread_over_the_pieces_and_every_test_is_still_run_once"),
    # A test that was slow is put on every piece (a name that is in the list is taken by each).
    (CI + "shards.py", "        if j == k - 1:\n            mine.append(name)", "        if True:\n            mine.append(name)",
     "test_shards", "test_the_slow_tests_are_spread_over_the_pieces_and_every_test_is_still_run_once"),
    # A program with three tests is cut into five pieces, which are then empty.
    (CI + "shards.py", "    return n if timings.get(\"tests\", {}).get(unit, 0) >= n * MIN_TESTS_PER_PIECE else 1",
     "    return n",
     "test_shards", ("test_a_long_program_with_many_tests_is_cut_and_nothing_else_is",
                     "test_a_program_that_can_be_cut_is_no_longer_left_to_the_merge_queue",
                     "test_a_program_too_long_for_a_pull_request_is_left_to_the_merge_queue")),
    # A program that cannot be listed passes without running a test.
    (CI + "shards.py", "    if not names:\n        print(f\"shards.py: no test of", "    if False:\n        print(f\"shards.py: no test of",
     "test_shards", "test_a_piece_of_a_program_that_cannot_be_listed_fails_and_never_passes_empty"),
    # A piece runs a name as a filter, so one test also runs every test whose name contains it.
    (CI + "shards.py", '"--", "--exact", *batch]', '"--", *batch]',
     "test_shards", "test_a_piece_runs_its_names_with_exact_and_fails_when_a_test_fails"),
    # The names that do not fill a last batch are dropped.
    (CI + "shards.py", "    if batch:\n        yield batch", "    if False:\n        yield batch",
     "test_shards", ("test_names_are_batched_to_fit_a_command_line_and_none_is_lost",
                     "test_a_piece_runs_its_names_with_exact_and_fails_when_a_test_fails")),
    # A failing batch of a piece is forgotten, so the piece passes.
    (CI + "shards.py", "        bad += bool(subprocess.run(line, cwd=antt_dir).returncode)", "        subprocess.run(line, cwd=antt_dir)",
     "test_shards", "test_a_piece_runs_its_names_with_exact_and_fails_when_a_test_fails"),
    # A program that can be cut stays out of the pull request's shards, as before.
    (CI + "shards.py", "if sec > HEAVY_SECONDS and pieces_of(u, timings) == 1}", "if sec > HEAVY_SECONDS}",
     "test_shards", "test_a_program_that_can_be_cut_is_no_longer_left_to_the_merge_queue"),
    # The pieces are weighed as the whole program, so they all land on one shard.
    (CI + "shards.py", "known.get(whole(u)[0], default) / whole(u)[2]", "known.get(whole(u)[0], default)",
     "test_shards", "test_the_pieces_weigh_what_the_program_weighs"),
    # No test is ever kept as slow.
    (CI + "timings.py", "float(m.group(2)) >= SLOW_TEST:", "float(m.group(2)) >= 10 ** 9:",
     "test_timings", "test_the_slow_tests_of_a_program_are_kept_by_name_and_the_quick_ones_are_not"),
    # The counts of tests are not written.
    (CI + "timings.py", "            tests[current] = tests.get(current, 0) + int(m.group(1))", "            pass",
     "test_timings", "test_the_tests_of_each_program_are_counted_for_the_cutting_of_long_ones"),
    # --- workflow_rules.py
    # Any mention of the guard counts, whatever stands beside it.
    (CI + "workflow_rules.py", '    if "${{" in text or "}}" in text:\n        return False\n    if "||" in text or re.search(r"!\\s*\\(", text) or "#" in text:\n        return False\n    terms = [term.strip() for term in text.split("&&")]\n    if not all(balanced(term) for term in terms):\n        return False\n    return any(term in GUARDS for term in terms)',
     "    return any(g in text for g in GUARDS)",
     "test_workflow_rules", ("test_a_guard_with_an_or_beside_it_is_refused", "test_a_guard_under_a_not_is_refused",
                             "test_a_guard_in_a_comment_is_refused", "test_a_guard_that_is_part_of_another_term_is_refused",
                             "test_the_five_forms_that_the_review_found_are_refused",
                             "test_brackets_that_do_not_balance_are_refused_and_balanced_ones_are_fine")),
    # The guard may be any part of the condition, not one whole term.
    (CI + "workflow_rules.py", "    return any(term in GUARDS for term in terms)", '    return any(g in text for g in GUARDS)',
     "test_workflow_rules", "test_a_guard_that_is_part_of_another_term_is_refused"),
    # Text around `${{ }}` is not looked at.
    (CI + "workflow_rules.py", '    if "${{" in text or "}}" in text:\n        return False\n', "",
     "test_workflow_rules", "test_the_five_forms_that_the_review_found_are_refused"),
    # Brackets are not counted.
    (CI + "workflow_rules.py", "    if not all(balanced(term) for term in terms):\n        return False\n", "",
     "test_workflow_rules", ("test_the_five_forms_that_the_review_found_are_refused", "test_brackets_that_do_not_balance_are_refused_and_balanced_ones_are_fine")),
    # BuildBuddy: the run takes a result that was in the cache before it.
    (CI + "remote.py", '"--noremote_accept_cached", ', "",
     "test_workflow_rules", "test_bazel_takes_no_cached_result_and_no_action_may_be_answered_by_another_ones_run"),
    # BuildBuddy: the answer of an identical action that somebody else started is taken.
    (CI + "remote.py", '"--modify_execution_info=.*=+no-remote-cache", ', "",
     "test_workflow_rules", "test_bazel_takes_no_cached_result_and_no_action_may_be_answered_by_another_ones_run"),
    (CI + "remote.py", "[*root_flags, *extra], instance, helper", "[*root_flags, *extra], a.instance, helper",
     "test_remote", ("test_every_run_has_a_cache_name_of_its_own", "test_the_key_is_in_no_command_and_no_stream_is_opened")),
    (CI + "remote.py", "if status == 0 and CACHED.search", "if False and CACHED.search",
     "test_remote", "test_a_result_from_a_cache_is_not_a_pass"),
    (CI + "remote.py", ", *FRESH_STARTUP]", "]",
     "test_workflow_rules", "test_no_repository_rule_is_answered_by_the_cache"),
    # BuildBuddy: the job is a container job again, so main's compiler is looked for under another path.
    (WF, "    outputs:\n      outcome: ${{ steps.remote.outputs.outcome }}", "    container:\n      image: x\n    outputs:\n      outcome: ${{ steps.remote.outputs.outcome }}",
     "test_workflow_rules", "test_the_job_has_no_container_of_its_own"),
    # BuildBuddy: the value of the key is written into the command line of docker.
    (WF, "--env BUILDBUDDY_API_KEY --env RUNNER_TEMP", '--env BUILDBUDDY_API_KEY="$BUILDBUDDY_API_KEY" --env RUNNER_TEMP',
     "test_plan", "test_the_key_is_given_to_the_one_step_that_runs_remote_py_and_to_no_command_line"),
    # Red tests hide the proofs.
    (WF, '    needs: [plan, rattle-select, rattle-compiler, rattle-stamp, rattle-remote]\n    if: ${{ !cancelled() && (needs.rattle-remote.result != \'success\' || needs.rattle-remote.outputs.outcome != \'pass\' || vars.BUILDBUDDY_COMPARE == \'on\') && needs.rattle-stamp.result == \'success\' && needs.rattle-select.result == \'success\' && contains(fromJSON(\'["success", "skipped"]\'), needs.rattle-compiler.result) }}\n    runs-on: ubuntu-latest\n    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n      actions: read\n    strategy:\n      fail-fast: false\n      matrix: ${{ fromJSON(needs.rattle-select.outputs.proofs) }}',
     '    needs: [plan, rattle-select, rattle-compiler, rattle-stamp, rattle-remote, rattle-tests]\n    if: ${{ !cancelled() && (needs.rattle-remote.result != \'success\' || needs.rattle-remote.outputs.outcome != \'pass\' || vars.BUILDBUDDY_COMPARE == \'on\') && needs.rattle-stamp.result == \'success\' && needs.rattle-select.result == \'success\' && contains(fromJSON(\'["success", "skipped"]\'), needs.rattle-compiler.result) }}\n    runs-on: ubuntu-latest\n    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n      actions: read\n    strategy:\n      fail-fast: false\n      matrix: ${{ fromJSON(needs.rattle-select.outputs.proofs) }}',
     "test_workflow_rules", "test_the_proofs_do_not_wait_for_the_tests_and_every_shard_has_its_own_limit"),
    # A shard has the same limit as every other, and the proofs that take hours are killed at two.
    (WF, '    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n      actions: read\n    strategy:\n      fail-fast: false\n      matrix: ${{ fromJSON(needs.rattle-select.outputs.proofs) }}',
     "    timeout-minutes: 120\n    permissions:\n      contents: read\n    strategy:\n      fail-fast: false\n      matrix: ${{ fromJSON(needs.rattle-select.outputs.proofs) }}",
     "test_workflow_rules", ('test_the_proofs_do_not_wait_for_the_tests_and_every_shard_has_its_own_limit', 'test_the_jobs_that_ask_what_main_published_may_read_the_runs_of_the_repository')),
    (WF, '--kind proofs --index "$INDEX" --root . --limit-minutes "$LIMIT" --summary "$GITHUB_STEP_SUMMARY"', '--kind proofs --index "$INDEX" --root .',
     "test_workflow_rules", "test_the_proofs_do_not_wait_for_the_tests_and_every_shard_has_its_own_limit"),
    # The bazel action looks for the tree where no job has it.
    (".github/actions/bazel/action.yml", "    default: .\n  artifact:", "    default: subject\n  artifact:",
     "test_workflow_rules", "test_the_bazel_action_looks_for_the_checkout_at_the_root_unless_told_otherwise"),
    # A run started by hand has no base and still passes one.
    (".github/workflows/ci.yml", 'if [ "$EVENT" = pull_request ]; then range=(--base "$(git rev-parse HEAD^1)" --head HEAD); else range=(--all); fi', 'range=(--base "$(git rev-parse HEAD^1)" --head HEAD)',
     "test_workflow_rules", "test_a_run_of_ci_started_by_hand_selects_everything_because_it_has_no_base"),
    # A build that proves nothing.
    (CI + "bazel_select.py", 'BUILD_FLAGS = ["--define", "checked=off", "--keep_going"]', 'BUILD_FLAGS = ["--define", "checked=off", "--keep_going", "--nobuild"]',
     "test_bazel_select", "test_the_build_of_a_library_workspace_really_builds"),
    # The shards of the night are skipped with their compiler.
    (".github/workflows/nightly.yml", "    needs: select\n    if: ${{ !cancelled() && needs.select.result == 'success' }}\n    runs-on: ubuntu-latest\n    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n    strategy:\n      fail-fast: false\n      max-parallel: 4\n      matrix: ${{ fromJSON(needs.select.outputs.tests) }}",
     "    needs: select\n    runs-on: ubuntu-latest\n    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n    strategy:\n      fail-fast: false\n      max-parallel: 4\n      matrix: ${{ fromJSON(needs.select.outputs.tests) }}",
     "test_lanes", "test_the_shards_of_the_night_run_whenever_their_targets_were_selected"),
    # Only the first level of a stack workspace is left out.
    (CI + "plan.py", 'LEFT_OUT = re.compile(r"^(antt/|x86-model/|stack/(http|crypto)/)")', 'LEFT_OUT = re.compile(r"^(antt/|x86-model/|stack/[^/]+/proofs/)")',
     "test_plan", ("test_every_file_of_a_stack_workspace_that_reach_py_says_reaches_a_proof_is_named_as_left_out",
                   "test_a_change_that_reaches_every_proof_but_selects_no_job_says_so")),
    # The night takes every slot of the plan.
    (".github/workflows/nightly.yml", "      fail-fast: false\n      max-parallel: 4\n      matrix: ${{ fromJSON(needs.select.outputs.proofs) }}", "      fail-fast: false\n      matrix: ${{ fromJSON(needs.select.outputs.proofs) }}",
     "test_lanes", "test_the_night_looks_for_a_pull_request_first_and_takes_at_most_eight_slots"),
    # The night does not look at the pull requests.
    (".github/workflows/nightly.yml", "      - id: busy\n        if: ${{ github.event_name == 'workflow_dispatch' }}\n", "      - id: busy\n        if: ${{ false }}\n",
     "test_lanes", "test_a_night_by_hand_that_waits_ends_red_and_the_scheduled_night_never_waits"),
    # A night that waits ends green, so the scheduled night believes this commit was checked.
    (".github/workflows/nightly.yml", "              exit 1;;\n", "              ;;\n",
     "test_lanes", "test_a_night_by_hand_that_waits_ends_red_and_the_scheduled_night_never_waits"),
    # The scheduled night looks too, and may wait for ever while pull requests are open.
    (".github/workflows/nightly.yml", "        if: ${{ github.event_name == 'workflow_dispatch' }}\n        env:\n          GH_TOKEN: ${{ github.token }}\n          REPO: ${{ github.repository }}\n        run: |\n          said=", "        env:\n          GH_TOKEN: ${{ github.token }}\n          REPO: ${{ github.repository }}\n        run: |\n          said=",
     "test_lanes", "test_a_night_by_hand_that_waits_ends_red_and_the_scheduled_night_never_waits"),
    # The night asks about another workflow than the pull requests'.
    (CI + "lanes.py", 'f"repos/{repo}/actions/workflows/{workflow}/runs?event=pull_request', 'f"repos/{repo}/actions/workflows/nightly.yml/runs?event=pull_request',
     "test_lanes", ("test_a_pull_request_that_touches_only_other_things_does_not", "test_a_pull_request_that_touches_rattle_and_runs_makes_the_night_wait",
                    "test_a_queued_run_counts_too", "test_a_run_that_names_no_pull_request_counts", "test_nothing_running_is_not_busy")),
    # A question that GitHub does not answer counts as nobody running.
    (CI + "lanes.py", "        if code != 0:\n            found.append(-1)\n        elif any(", "        if code != 0:\n            pass\n        elif any(",
     "test_lanes", "test_a_token_that_may_not_read_the_files_of_a_pull_request_counts_as_busy"),
    # A pull request that touches rattle/ is not counted.
    (CI + "lanes.py", "        elif any(name.startswith(tuple(prefixes)) for name in out.split()):", "        elif False:",
     "test_lanes", ("test_a_pull_request_that_touches_rattle_and_runs_makes_the_night_wait", "test_a_queued_run_counts_too")),
    # The job that builds each program without proofs is green whatever it found.
    (".github/workflows/nightly.yml", '          exit "$status"\n', "",
     "test_lanes", "test_a_program_that_only_the_checks_at_run_time_break_makes_the_night_red"),
    # A night that tested nothing is green, and a red night leaves its run green.
    (".github/workflows/nightly.yml", '          if [ "$PINNED" = true ]; then case " $RESULTS " in *" skipped "*) state=red;; esac; fi\n', "",
     "test_lanes", "test_a_night_with_a_skipped_job_is_red_when_a_compiler_is_pinned"),
    (".github/workflows/nightly.yml", '          if [ "$state" = red ]; then exit 1; fi\n', "",
     "test_lanes", "test_a_red_night_makes_the_run_red_too"),
    # A cache entry is restored from another path than the one it was saved from.
    (".github/actions/bazel/action.yml", "        path: ${{ runner.temp }}/seedkept\n", "        path: ${{ runner.temp }}/seed\n",
     "test_workflow_rules", "test_every_cache_entry_is_restored_from_the_path_it_is_saved_from"),
    # bazel test is used for a workspace that holds no test.
    (CI + "bazel_select.py", "    if own is not None:\n        return float(own)\n", "",
     "test_bazel_select", ("test_the_time_of_a_target_itself_wins_over_its_package", "test_the_slowest_tests_never_meet_in_one_shard")),
    (CI + "bazel_select.py", '            rc = runner([bazel, "build", *BUILD_FLAGS, *common], cwd=cwd)\n', "            rc = 0\n",
     "test_bazel_select", ("test_proof_targets_without_a_test_are_decided_by_a_build", "test_that_build_can_fail_the_shard")),
    (CI + "bazel_select.py", 'if rc == NO_TESTS and kind == "proofs" and', "if rc == NO_TESTS and",
     "test_bazel_select", "test_a_test_shard_without_a_test_stays_red"),
    (CI + "bazel_select.py", "if rc == NO_TESTS and kind", "if rc and kind",
     "test_bazel_select", ("test_a_failed_proof_is_not_asked_again",
                           "test_no_clean_while_the_disk_is_roomy_and_a_failure_does_not_stop_the_next_package")),
    (CI + "bazel_select.py", '["test", *TEST_FLAGS] if s["ws"] == "rattle" else', '["test", *TEST_FLAGS] if True else',
     "test_bazel_select", "test_a_workspace_without_tests_is_built_not_tested"),
    # A timed label that names no target (a renamed slow test) is a weight that balances nothing and hides the rename.
    (CI + "bazel_select.py", "        found.update((n, n + \"_test\"))\n", "        found.add(n)\n",
     "test_bazel_select", ("test_names_come_from_a_name_a_macro_suffix_and_the_rows_of_a_loop",
                           "test_a_label_that_names_a_target_passes_and_one_that_names_none_is_listed_with_its_reason")),
    (CI + "bazel_select.py", "    if suffixes:\n", "    if False:\n",
     "test_bazel_select", ("test_names_come_from_a_name_a_macro_suffix_and_the_rows_of_a_loop",
                           "test_a_label_that_names_a_target_passes_and_one_that_names_none_is_listed_with_its_reason")),
    (CI + "bazel_select.py", "                if name in target_names(text):\n", "                if True:\n",
     "test_bazel_select", ("test_a_label_that_names_a_target_passes_and_one_that_names_none_is_listed_with_its_reason",
                           "test_the_command_exits_with_1_and_names_the_label")),
    (CI + "bazel_select.py", "            gone.append((label, f\"{pkg} has no BUILD file\"))\n", "            pass\n",
     "test_bazel_select", "test_a_label_that_names_a_target_passes_and_one_that_names_none_is_listed_with_its_reason"),
    (CI + "bazel_select.py", "        return 1 if gone else 0\n", "        return 0\n",
     "test_bazel_select", "test_the_command_exits_with_1_and_names_the_label"),
    (CI + "bazel_timings.json", "weights for balancing the shards, not wall time", "times of the shards",
     "test_bazel_select", "test_the_file_says_that_its_times_are_weights_and_not_wall_time"),
    # A missing lock file stops every query.
    (CI + "bazel_select.py", '"--lockfile_mode=error" if (Path(cwd) / "MODULE.bazel.lock").is_file() else "--lockfile_mode=update"', '"--lockfile_mode=error"',
     "test_bazel_select", "test_a_workspace_without_a_lock_file_updates_it_instead_of_stopping"),
    # A test for the executable bit passes (an artifact has lost it).
    (CI + "workflow_rules.py", '        if re.search(r"\\[\\s+-x\\s", line):', '        if False:',
     "test_workflow_rules", "test_a_test_for_the_executable_bit_is_refused"),
    # `permissions: write-all` and an inline map pass.
    (CI + "workflow_rules.py", '        if p and p.group(1) != "{}":', "        if False:",
     "test_workflow_rules", "test_write_all_and_an_inline_map_are_refused"),
    # A quoted `write` is not a write.
    (CI + "workflow_rules.py", '["\']?write["\']?', "write",
     "test_workflow_rules", "test_a_quoted_write_is_still_a_write"),
    # An input in brackets or through format() reaches a script.
    (CI + "workflow_rules.py", r"(\binputs\b|\bformat\s*\()", r"(\binputs\s*\.|\bformat\s*\()",
     "test_workflow_rules", "test_an_input_spelled_with_brackets_or_through_format_is_refused"),
    # --- lanes.py: a report that did not happen is not reported as done
    (CI + "lanes.py", '    if code != 0:\n        raise RuntimeError(f"{what}', '    if False:\n        raise RuntimeError(f"{what}',
     "test_lanes", ("test_a_failed_comment_on_a_red_lane_is_an_error_not_a_report", "test_a_failed_close_is_an_error_not_a_report",
                    "test_a_failed_comment_on_a_green_lane_is_an_error_and_closes_nothing")),
    (CI + "lanes.py", '            must("could not comment on the issue", gh("issue", "comment", str(number), "--repo", repo, "--body", text, runner=runner))',
     '            (lambda r: r)(gh("issue", "comment", str(number), "--repo", repo, "--body", text, runner=runner))',
     "test_lanes", "test_a_failed_comment_on_a_red_lane_is_an_error_not_a_report"),
    # --- the lanes' report jobs
    (".github/workflows/platforms.yml", "github.ref == 'refs/heads/main' && github.event_name", "github.event_name",
     "test_lanes", "test_a_report_job_runs_only_for_main"),
    (".github/workflows/stack-cloud.yml", "github.ref == 'refs/heads/main' && github.event_name", "github.event_name",
     "test_lanes", "test_a_report_job_runs_only_for_main"),
    (".github/workflows/platforms.yml", '["success", "failure", "cancelled"]', '["success", "failure"]',
     "test_lanes", "test_a_report_job_runs_when_the_lane_was_cancelled_and_says_what_to_do_then"),
    (CI + "workflow_rules.py", r'r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$"', r'r"^[\w.-]+/[\w./-]+@[0-9a-f]{7,40}$"',
     "test_workflow_rules", "test_an_action_pinned_to_a_short_commit_is_refused"),
    (CI + "workflow_rules.py", 'for forbidden in ("pull_request_target", "workflow_run"):', 'for forbidden in ("workflow_run",):',
     "test_workflow_rules", ("test_pull_request_target_is_refused", "test_a_trigger_named_in_a_flow_list_is_seen")),
    (CI + "workflow_rules.py", "        if not re.search(r\"persist-credentials:\\s*false\", step):", "        if False:",
     "test_workflow_rules", "test_a_checkout_that_keeps_the_token_is_refused"),
    # --- ci.yml
    # ci-ok stops reporting when a job failed.
    (WF, "    if: ${{ always() }}\n    needs: [plan, stage1-repo", "    needs: [plan, stage1-repo",
     "test_plan", "test_ci_ok_runs_even_when_a_job_failed_or_was_cancelled"),
    # ci-ok forgets a job.
    (WF, ", landing, macos]\n    runs-on: ubuntu-latest\n    timeout-minutes: 5", ", landing]\n    runs-on: ubuntu-latest\n    timeout-minutes: 5",
     "test_plan", "test_ci_ok_waits_for_every_other_job"),
    # The shards start after a failure in stage 1.
    (WF, "    if: ${{ !cancelled() && !failure() && needs.plan.result == 'success' && github.event_name != 'merge_group' && fromJSON(needs.plan.outputs.plan).antt.slow[0]",
     "    if: ${{ !cancelled() && github.event_name != 'merge_group' && fromJSON(needs.plan.outputs.plan).antt.slow[0]",
     "test_plan", "test_stage_two_does_not_start_after_a_failure_in_stage_one"),
    # The planner is taken from the change itself.
    (WF, "      # the rule that says what it must pass. The change itself is only read as data.\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n          ref: ${{ github.event.pull_request.base.ref || github.event.merge_group.base_sha || github.sha }}\n",
     "      # the rule that says what it must pass. The change itself is only read as data.\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n",
     "test_plan", "test_the_planner_and_the_gate_come_from_the_base_of_the_change"),
    # The gate is taken from the change itself.
    (WF, "    steps:\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n          ref: ${{ needs.plan.outputs.tools_sha || github.event.pull_request.base.ref || github.event.merge_group.base_sha || github.sha }}\n          path: trusted\n          sparse-checkout: tools/ci\n          persist-credentials: false\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n          path: subject\n",
     "    steps:\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n          path: trusted\n          sparse-checkout: tools/ci\n          persist-credentials: false\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n          path: subject\n",
     "test_plan", "test_the_tools_are_resolved_once_in_the_plan_job_and_every_later_job_and_the_gate_use_that_commit"),
    # The fallback is taken even when the base has the tools: the change judges itself.
    (WF, "          WHAT: plan.py\n        run: |\n          if [ -f \"trusted/tools/ci/$WHAT\" ]; then\n            echo \"dir=trusted\"",
     "          WHAT: plan.py\n        run: |\n          if [ -f \"trusted/tools/ci/$WHAT\" ]; then\n            echo \"dir=subject\"",
     "test_plan", "test_a_base_without_the_tools_falls_back_to_the_changes_own_copy_and_says_so"),
    (WF, "          WHAT: gate.py\n        run: |\n          if [ -f \"trusted/tools/ci/$WHAT\" ]; then\n            echo \"dir=trusted\"",
     "          WHAT: gate.py\n        run: |\n          if [ -f \"trusted/tools/ci/$WHAT\" ]; then\n            echo \"dir=subject\"",
     "test_plan", "test_a_base_without_the_tools_falls_back_to_the_changes_own_copy_and_says_so"),
    # The long gate runs on every pull request.
    (WF, "    if: ${{ !cancelled() && !failure() && needs.plan.result == 'success' && github.event_name == 'merge_group' && fromJSON(needs.plan.outputs.plan).antt.run }}\n    runs-on: ubuntu-latest\n    timeout-minutes: 330",
     "    if: ${{ !cancelled() && !failure() && needs.plan.result == 'success' && github.event_name != 'x' && fromJSON(needs.plan.outputs.plan).antt.run }}\n    runs-on: ubuntu-latest\n    timeout-minutes: 330",
     "test_plan", "test_the_landing_gate_runs_only_in_the_merge_queue"),
    # --- the repository checks that the old planted-bug list covered (they still run, and are still tested)
    # Executables pass up to the huge-file limit, so a 56 MB build output slips in.
    (".github/scripts/tracked_binaries.py", "if what and size > EXECUTABLE:", "if what and size > LARGEST:",
     "test_tracked_binaries", ("test_a_large_executable_is_refused", "test_a_staged_build_output_fails_and_is_named",
                              "test_one_git_process_reads_every_large_file")),
    # A rule with no check slips through: only refs that are listed get looked at.
    (".github/scripts/floor_docs.py", "        for k in sorted(body - set(enforcement)):\n", "        for k in sorted(set()):\n",
     "test_floor_docs", "test_a_rule_with_no_check_is_refused"),
    # A required document that is missing passes.
    (".github/scripts/floor_docs.py", "            problems.append(f\"{name}.yaml: missing, and every checkout holds it\")\n", "            pass\n",
     "test_floor_docs", "test_a_missing_required_document_is_refused"),
    # Any `document:` line passes, even one naming another document.
    (".github/scripts/floor_docs.py", 'rf"^document: {re.escape(name)}$"', 'r"^document: "',
     "test_floor_docs", "test_a_required_document_that_names_another_is_refused"),
    # A ref that names a missing file is taken on trust.
    (".github/scripts/floor_docs.py", "                p = resolve(r, root)\n", "                p = None if r else resolve(r, root)\n",
     "test_floor_docs", "test_a_ref_that_does_not_resolve_is_refused"),
    (".github/scripts/floor_docs.py", "for n in sorted(real - listed)]", "for n in sorted(set())]",
     "test_floor_docs", "test_a_check_script_missing_from_the_list_is_refused"),
    # An unlisted root file or folder passes.
    (".github/scripts/repo_layout.py", "    for name in sorted(root_names - allowed_root):", "    for name in sorted(set()):",
     "test_repo_layout", ("test_an_unlisted_root_file_is_refused", "test_an_unlisted_root_folder_is_refused")),
    # An unlisted stack/ crate passes.
    (".github/scripts/repo_layout.py", "    for name in sorted(crates - allowed_crates):", "    for name in sorted(set()):",
     "test_repo_layout", ("test_an_unlisted_stack_crate_from_src_is_refused",
                          "test_an_unlisted_stack_crate_from_test_sh_is_refused")),
    # Stale entries in LAYOUT.yaml pass.
    (".github/scripts/repo_layout.py", "    for name in sorted(allowed_root - root_names):", "    for name in sorted(set()):",
     "test_repo_layout", "test_stale_root_and_stack_entries_are_refused"),
    (".github/scripts/repo_layout.py", "    for name in sorted(allowed_crates - crates):", "    for name in sorted(set()):",
     "test_repo_layout", "test_stale_root_and_stack_entries_are_refused"),
    (".github/scripts/floor_docs.py", "for n in sorted(listed - real)]", "for n in sorted(set())]",
     "test_floor_docs", "test_a_listed_script_that_is_gone_is_refused"),
    # --- compiler.py: the one compiler that CI starts from
    # The compiler inside the archive is not compared with the pin.
    (CI + "compiler.py", '    if got != seed["binary_sha256"]:', "    if False:",
     "test_compiler", "test_a_compiler_in_the_archive_that_is_not_the_pinned_one_is_refused_and_removed"),
    # A kept file is used without looking at its sum.
    (CI + "compiler.py", '        if kept.is_file() and sha256_of(kept) == seed["binary_sha256"]:', "        if kept.is_file():",
     "test_compiler", "test_a_kept_file_with_another_sum_is_not_trusted"),
    # A pin without the sum of the compiler is accepted.
    (CI + "compiler.py", '    if not SUM.match(binary or ""):', "    if False:",
     "test_compiler", "test_a_pin_without_the_sum_of_the_compiler_is_not_usable"),
    # A download is used whatever its sum.
    (CI + "compiler.py", '        if got != seed["sha256"]:', "        if False:",
     "test_compiler", "test_a_download_with_another_sum_is_refused_and_nothing_is_written"),
    # A pin may name any host, over any scheme.
    (CI + "compiler.py", 'URL = re.compile(r"^https://github\\.com/', 'URL = re.compile(r"^https?://[^/]+/',
     "test_compiler", "test_an_address_that_is_not_a_github_release_is_refused"),
    # An archive with two candidates for the compiler gives the first one.
    (CI + "compiler.py", "            if len(hits) != 1:", "            if len(hits) < 1:",
     "test_compiler", "test_an_archive_with_two_candidates_is_refused"),
    # Half a pin switches the jobs on.
    (CI + "compiler.py", '    return seed is not None and bool(seed.get("url")) and bool(seed.get("sha256")) and not problems(seed)',
     '    return seed is not None and (bool(seed.get("url")) or bool(seed.get("sha256")))',
     "test_compiler", ("test_half_a_pin_is_wrong_not_unpinned", "test_a_pin_without_the_sum_of_the_compiler_is_not_usable")),
    # --- plan.py: Rattle's tests and proofs, and the Lean models
    # Proofs that no job runs are not mentioned.
    (CI + "plan.py", '    if b.get("left_out"):', '    if False:',
     "test_plan", "test_a_change_that_reaches_every_proof_but_selects_no_job_says_so"),
    # The jobs are required although no compiler is pinned, so ci-ok could never be green.
    (CI + "plan.py", '    if plan["bazel"]["run"] and plan["bazel"]["enabled"] and event != "merge_group":', '    if plan["bazel"]["run"] and event != "merge_group":',
     "test_plan", "test_with_no_compiler_pinned_nothing_of_rattle_is_required_and_the_plan_says_so"),
    # ... or not required and not said: a green run that hides what it did not check.
    (CI + "plan.py", '    if b["run"] and not b["enabled"]:', "    if False:",
     "test_plan", "test_with_no_compiler_pinned_nothing_of_rattle_is_required_and_the_plan_says_so"),
    # A kind of target that the change does not reach makes the job vanish, and ci-ok never knows.
    (CI + "bazel_select.py", "    n = max(1, len(group))", "    n = len(group)",
     "test_bazel_select", ("test_the_matrix_has_at_least_one_entry_per_kind", "test_a_change_that_reaches_only_proofs_or_only_tests_still_gives_both_jobs_an_answer")),
    (CI + "bazel_select.py", "that is the answer, not a skipped job)\")\n        return 0", "that is the answer, not a skipped job)\")\n        return 1",
     "test_bazel_select", ("test_an_empty_shard_says_so_and_succeeds_without_calling_bazel", "test_a_change_that_reaches_only_proofs_or_only_tests_still_gives_both_jobs_an_answer")),
    (WF, '    if: ${{ !cancelled() && (needs.rattle-remote.result != \'success\' || needs.rattle-remote.outputs.outcome != \'pass\' || vars.BUILDBUDDY_COMPARE == \'on\') && needs.rattle-stamp.result == \'success\' && needs.rattle-select.result == \'success\' && contains(fromJSON(\'["success", "skipped"]\'), needs.rattle-compiler.result) }}\n    runs-on: ubuntu-latest\n    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n      actions: read\n    strategy:\n      fail-fast: false\n      matrix: ${{ fromJSON(needs.rattle-select.outputs.proofs) }}', '    if: ${{ !cancelled() && (needs.rattle-remote.result != \'success\' || needs.rattle-remote.outputs.outcome != \'pass\' || vars.BUILDBUDDY_COMPARE == \'on\') && needs.rattle-stamp.result == \'success\' && needs.rattle-select.outputs.proofs != \'\' && needs.rattle-select.result == \'success\' && contains(fromJSON(\'["success", "skipped"]\'), needs.rattle-compiler.result) }}\n    runs-on: ubuntu-latest\n    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n      actions: read\n    strategy:\n      fail-fast: false\n      matrix: ${{ fromJSON(needs.rattle-select.outputs.proofs) }}',
     "test_workflow_rules", "test_neither_rattle_job_waits_for_the_other_kind_to_have_targets"),
    # The plan and the gate use one commit of the tools; a push to main in between must not split them.
    (WF, "          ref: ${{ needs.plan.outputs.tools_sha || github.event.pull_request.base.ref || github.event.merge_group.base_sha || github.sha }}\n          path: trusted\n          sparse-checkout: tools/ci\n", "          ref: ${{ github.event.pull_request.base.ref || github.sha }}\n          path: trusted\n          sparse-checkout: tools/ci\n",
     "test_plan", "test_the_tools_are_resolved_once_in_the_plan_job_and_every_later_job_and_the_gate_use_that_commit"),
    (CI + "gate.py", "    lacks = missing_keys(plan)\n    if lacks:", "    lacks = []\n    if lacks:",
     "test_gate", "test_a_plan_that_lacks_a_key_the_gate_knows_is_red_not_nothing_to_do"),
    # The select job does not say how many targets it left out, and the gate calls that 0.
    (CI + "gate.py", '.get("not_run", "")).strip()', '.get("not_run", "0")).strip()',
     "test_gate", "test_a_select_job_that_does_not_say_how_many_were_left_out_is_red"),
    (WF, "      not_run: ${{ steps.select.outputs.not_run }}\n", "",
     "test_plan", "test_the_select_job_hands_its_count_of_left_out_targets_to_the_gate"),
    (CI + "bazel_select.py", 'fh.write("not_run=" + str(len(sh["not_run"])) + "\\n")', 'fh.write("notrun=" + str(len(sh["not_run"])) + "\\n")',
     "test_plan", "test_the_select_job_hands_its_count_of_left_out_targets_to_the_gate"),
    # An empty tools_sha gives the change its own tools: nothing stops the plan job, and the gate has no fallback.
    (WF, '          [ -n "$sha" ] || { echo "the commit of the tools is unknown"; exit 1; }\n', "",
     "test_plan", "test_the_tools_are_resolved_once_in_the_plan_job_and_every_later_job_and_the_gate_use_that_commit"),
    (WF, "ref: ${{ needs.plan.outputs.tools_sha || github.event.pull_request.base.ref || github.event.merge_group.base_sha || github.sha }}", "ref: ${{ needs.plan.outputs.tools_sha }}",
     "test_plan", "test_the_tools_are_resolved_once_in_the_plan_job_and_every_later_job_and_the_gate_use_that_commit"),
    # A question that GitHub does not answer about the runs counts as nobody running.
    (CI + "lanes.py", "        if code != 0:\n            waiting.append(-1)\n", "        if code != 0:\n            pass\n",
     "test_lanes", "test_a_question_that_github_cannot_answer_counts_as_busy_and_is_said"),
    # The proofs that need the whole compiler are found by their dependencies, and they get a shard of their own.
    (CI + "bazel_select.py", "if l in pool and whole and n >= share * whole and n >= HEAVY_MIN_PACKAGES", "if False", "test_bazel_select",
     ("test_a_verdict_that_reaches_much_of_the_graph_is_heavy_by_its_dependencies", "test_a_new_verdict_lands_there_whatever_it_is_called",
      "test_a_theorem_test_with_as_large_a_closure_as_a_verdict_is_not_heavy", "test_a_verdict_that_reaches_less_than_a_third_of_the_packages_is_not_heavy",
      "test_select_asks_the_graph_and_hands_the_heavy_ones_on")),
    (CI + "bazel_select.py", "        out[kind] = first + [dict(s, limit=limit_of(s[\"seconds\"], shard_limit)) for s in shards_]", "        out[kind] = [dict(s, limit=limit_of(s[\"seconds\"], shard_limit)) for s in shards_] + first",
     "test_bazel_select", "test_the_heavy_ones_are_one_shard_of_their_own_with_a_limit_of_their_own_and_it_comes_first"),
    (CI + "bazel_select.py", "max(shard_limit, math.ceil(LIMIT_ROOM * seconds / 60))", "shard_limit",
     "test_bazel_select", "test_a_shard_has_room_for_twice_its_planned_time_within_what_github_allows"),
    (CI + "bazel_select.py", '"heavy": True, "limit": max(HEAVY_LIMIT_MINUTES, shard_limit)}', '"heavy": True, "limit": shard_limit}',
     "test_bazel_select", "test_the_heavy_ones_are_one_shard_of_their_own_with_a_limit_of_their_own_and_it_comes_first"),
    (CI + "bazel_select.py", "        items = [i for i in selection[kind] if i not in heavy]", "        items = list(selection[kind])",
     "test_bazel_select", "test_the_heavy_ones_are_one_shard_of_their_own_with_a_limit_of_their_own_and_it_comes_first"),
    # A shard at its limit does not say which targets are done.
    (CI + "bazel_select.py", "    if limit_minutes:\n        timer = threading.Timer(", "    if False:\n        timer = threading.Timer(",
     "test_bazel_select", ("test_a_shard_that_reaches_80_percent_of_its_limit_writes_the_warning_to_the_summary",
                           "test_a_test_that_is_only_built_is_not_done")),
    (CI + "bazel_select.py", '            for key in keys:', '            for key in ("testSummary",):',
     "test_bazel_select", ("test_finished_targets_are_read_from_the_event_file_even_when_its_last_line_is_cut",
                           "test_a_shard_that_reaches_80_percent_of_its_limit_writes_the_warning_to_the_summary")),
    # tools_sha is always empty: every job after the plan checks out the change's own tools.
    (WF, 'echo "tools_sha=$sha" >> "$GITHUB_OUTPUT"', 'echo "tools_sha=" >> "$GITHUB_OUTPUT"',
     "test_plan", "test_the_tools_are_resolved_once_in_the_plan_job_and_every_later_job_and_the_gate_use_that_commit"),
    # A question that GitHub answers with something that is not JSON counts as nobody running.
    (CI + "lanes.py", "        except ValueError:\n            waiting.append(-1)", "        except ValueError:\n            pass",
     "test_lanes", "test_an_answer_that_is_not_json_counts_as_busy_and_is_said"),
    # A night that waits has a changed output, and the report opens an issue.
    (".github/workflows/nightly.yml", ORDER_OK,
     ORDER_BAD,
     "test_lanes", "test_busy_comes_before_ask_so_that_a_night_that_waits_has_no_changed_output_and_opens_no_issue"),
    (".github/workflows/nightly.yml", ORDER_OK, ORDER_BAD, "test_night",
     ("test_busy_by_hand_the_run_is_red_the_report_does_not_start_and_the_next_night_runs", "test_free_by_hand_the_night_runs",
      "test_scheduled_with_a_pull_request_running_it_still_runs", "test_scheduled_without_a_change_it_does_not_run_and_the_run_is_green")),
    # The report starts for a night whose changed output is anything at all.
    (".github/workflows/nightly.yml", "github.event_name != 'pull_request' && needs.changed.outputs.changed == 'true' }}", "github.event_name != 'pull_request' && needs.changed.outputs.changed != '' }}",
     "test_lanes", "test_busy_comes_before_ask_so_that_a_night_that_waits_has_no_changed_output_and_opens_no_issue"),
    # The night's shards stop at 120 minutes, and one took 146.
    (".github/workflows/nightly.yml", " --max-shards 10 --shard-limit 350 --out", " --max-shards 10 --out",
     "test_lanes", "test_the_night_looks_for_a_pull_request_first_and_takes_at_most_eight_slots"),
    # No graph is read as "nothing is heavy", and nobody is told.
    (CI + "bazel_select.py", '    if done.returncode != 0 or "digraph" not in done.stdout:', "    if False:",
     "test_bazel_select", "test_the_graph_is_asked_unfactored_and_a_failing_or_empty_answer_stops_the_run"),
    (CI + "bazel_select.py", '"--output=graph", "--nograph:factored"]', '"--output=label"]',
     "test_bazel_select", "test_the_graph_is_asked_unfactored_and_a_failing_or_empty_answer_stops_the_run"),
    # A share of almost nothing: every verdict is heavy.
    (CI + "bazel_select.py", "HEAVY_SHARE = 1 / 3\n", "HEAVY_SHARE = 0.05\n",
     "test_bazel_select", "test_a_verdict_that_reaches_less_than_a_third_of_the_packages_is_not_heavy"),
    # A large workspace takes every shard, and the targets of the small ones are left out.
    (CI + "bazel_select.py", "min(room - later, math.ceil(total / budget))", "min(room, math.ceil(total / budget))",
     "test_bazel_select", ("test_a_large_workspace_leaves_a_shard_for_each_small_one",
                           "test_a_workspace_in_the_middle_that_wants_several_shards_leaves_one_for_the_last")),
    # Only Rattle keeps shards back for the workspaces after it: one in the middle takes them, and the last is left out.
    (CI + "bazel_select.py", "min(room - later, math.ceil(total / budget))",
     "min(room - later if ws == reach.RATTLE else room, math.ceil(total / budget))",
     "test_bazel_select", "test_a_workspace_in_the_middle_that_wants_several_shards_leaves_one_for_the_last"),
    # The heavy shard is not counted in the cap of the shards.
    (CI + "bazel_select.py", "max(0, cap_kind - len(first))", "cap_kind",
     "test_bazel_select", "test_the_heavy_ones_are_one_shard_of_their_own_with_a_limit_of_their_own_and_it_comes_first"),
    # A test that is only built counts as done.
    (CI + "bazel_select.py", '("testSummary",) if kind == "tests" else ("testSummary", "targetCompleted")', '("testSummary", "targetCompleted")',
     "test_bazel_select", "test_a_test_that_is_only_built_is_not_done"),
    # Every target with a large closure is heavy, verdict or not.
    (CI + "bazel_select.py", "    pool = set(labels if candidates is None else candidates)", "    pool = set(labels)",
     "test_bazel_select", ("test_a_theorem_test_with_as_large_a_closure_as_a_verdict_is_not_heavy",
                           "test_select_asks_the_graph_and_hands_the_heavy_ones_on")),
    (CI + "bazel_select.py", "                    candidates = set(verdicts) | set(reach.built_not_tested(plan, ws))", "                    candidates = set(mine)",
     "test_bazel_select", "test_select_asks_the_graph_and_hands_the_heavy_ones_on"),
    # The tests of a pull request keep a limit of 120 minutes whatever select wrote.
    (WF, '    timeout-minutes: ${{ matrix.limit }}\n    permissions:\n      contents: read\n      actions: read\n    strategy:\n      fail-fast: false\n      matrix: ${{ fromJSON(needs.rattle-select.outputs.tests) }}',
     "    timeout-minutes: 120\n    permissions:\n      contents: read\n    strategy:\n      fail-fast: false\n      matrix: ${{ fromJSON(needs.rattle-select.outputs.tests) }}",
     "test_workflow_rules", ('test_the_proofs_do_not_wait_for_the_tests_and_every_shard_has_its_own_limit', 'test_the_jobs_that_ask_what_main_published_may_read_the_runs_of_the_repository')),
    # --- the compiler of main is found by the stamp of the base's trees, and nothing else is taken
    # a pull request is judged by the newest compiler of main, whatever it was built from
    (".github/actions/bazel/action.yml", "restore-keys: ${{ inputs.compiler-key == '' && format('rattle-compiler-{0}-', steps.pin.outputs.sha256) || '' }}",
     "restore-keys: rattle-compiler-${{ steps.pin.outputs.sha256 }}-",
     "test_workflow_rules", "test_tests_run_only_against_the_compiler_of_the_tree_they_judge"),
    # no entry under the exact key: the tests go on with the seed, without a word
    (".github/actions/bazel/action.yml", 'would judge nothing"\n        exit 1', 'would judge nothing"\n        exit 0',
     "test_workflow_rules", "test_tests_run_only_against_the_compiler_of_the_tree_they_judge"),
    # a stale or seed-only compiler is not rebuilt
    (WF, "needs.rattle-stamp.outputs.fresh != 'true'", "false",
     "test_workflow_rules", "test_tests_run_only_against_the_compiler_of_the_tree_they_judge"),
    # main stores nothing
    (".github/workflows/compiler.yml", "branches: [main]", "branches: [none]",
     "test_workflow_rules", "test_main_stores_the_compiler_under_the_key_of_its_trees"),
    # main stores the compiler under the commit, which no pull request ever asks for (or asks for any, with the prefix)
    (".github/actions/compiler/action.yml", "        path: ${{ runner.temp }}/compiler\n        key: ${{ steps.key.outputs.key }}", "        path: ${{ runner.temp }}/compiler\n        key: rattle-compiler-${{ steps.pin.outputs.sha256 }}-${{ github.sha }}",
     "test_workflow_rules", "test_main_stores_the_compiler_under_the_key_of_its_trees"),
    # the stamp does not look at what is in the files
    (CI + "compiler.py", 'h.update(f"{blob} {path}\\n".encode())', 'h.update(f"{path}\\n".encode())',
     "test_compiler", ("test_stale_a_change_to_any_tree_of_the_compiler_changes_the_key",
                      "test_a_tree_at_another_revision_is_read_from_git_not_from_the_files")),
    # the key does not name the seed
    (CI + "compiler.py", "return f\"rattle-compiler-{seed['binary_sha256']}-{stamp(rev, root)}\"", "return f\"rattle-compiler-{stamp(rev, root)}\"",
     "test_compiler", ("test_seed_only_another_seed_is_another_key_and_the_key_names_it", "test_a_key_is_never_empty_and_an_unpinned_seed_has_none")),
    # the stamp reads the files of the checkout, not the tree of the revision
    (CI + "compiler.py", '["git", "ls-tree", "-r", "-z", rev, "--", "rattle", "antt", "x86-model"]', '["git", "ls-tree", "-r", "-z", "HEAD", "--", "rattle", "antt", "x86-model"]',
     "test_compiler", "test_a_tree_at_another_revision_is_read_from_git_not_from_the_files"),
    # --- what the stamp and the plan call the inputs of the compiler
    (CI + "compiler.py", '"rattle/antt/", "rattle/third_party/", "x86-model/", "antt/")', '"rattle/antt/", "rattle/third_party/", "x86-model/")',
     "test_compiler", ("test_every_folder_that_the_bootstrap_scripts_read_is_in_the_stamp", "test_a_path_is_an_input_only_by_the_rule",
                       "test_stale_a_change_to_any_tree_of_the_compiler_changes_the_key")),
    (CI + "compiler.py", '"rattle/reference/", "rattle/logic/",', '"rattle/reference/",',
     "test_compiler", ("test_every_folder_that_the_bootstrap_scripts_read_is_in_the_stamp", "test_a_path_is_an_input_only_by_the_rule",
                       "test_stale_a_change_to_any_tree_of_the_compiler_changes_the_key")),
    (CI + "compiler.py", '"rattle/antt/", "rattle/third_party/", "x86-model/", "antt/")', '"rattle/antt/", "rattle/third_party/", "antt/")',
     "test_compiler", ("test_every_folder_that_the_bootstrap_scripts_read_is_in_the_stamp", "test_a_path_is_an_input_only_by_the_rule",
                       "test_stale_a_change_to_any_tree_of_the_compiler_changes_the_key")),
    # antt/tools/cfg is read by the build
    (CI + "compiler.py", "^antt/tools/(?!cfg/|workspace/)", "^antt/tools/",
     "test_compiler", ("test_stale_a_change_to_any_tree_of_the_compiler_changes_the_key",)),
    # the tests, examples and benches of a crate are compiled into the binary
    (CI + "compiler.py", "(tests|examples|benches)/\")", "(examples|benches)/\")",
     "test_compiler", ("test_fresh_the_same_trees_have_the_same_key_whatever_else_changed", "test_a_path_is_an_input_only_by_the_rule")),
    # third_party left out again: 778 links of the compiler's sources end there, and the blob of a link is only a path
    (CI + "compiler.py", "^antt/(docs|editors|bench|fixtures|mathlib)/|", "^antt/(docs|editors|bench|fixtures|mathlib|third_party)/|",
     "test_compiler", ("test_a_path_is_an_input_only_by_the_rule",)),
    (CI + "compiler.py", '"rattle/antt/", "rattle/third_party/", "x86-model/", "antt/")', '"rattle/antt/", "x86-model/", "antt/")',
     "test_compiler", ("test_a_path_is_an_input_only_by_the_rule", "test_a_link_that_ends_outside_the_inputs_is_found")),
    # a change to antt/ is no change to the compiler
    (CI + "plan.py", "        if compiler.is_input(path):\n            self.compiler_inputs = True\n", "        if False:\n            self.compiler_inputs = True\n",
     "test_plan", ("test_a_change_to_the_compiler_the_library_bazel_or_the_bootstrap_needs_a_compiler_built_from_the_change",
                   "test_a_green_ci_ok_needs_the_compiler_built_from_a_change_to_the_core_never_a_silent_skip")),
    # the compiler of a change that selects no Bazel target is not built
    (CI + "plan.py", '    if plan["bazel"]["compiler"] and plan["bazel"]["enabled"] and event != "merge_group":\n        jobs += ["rattle-compiler"]',
     '    if plan["bazel"]["run"] and plan["bazel"]["compiler"] and plan["bazel"]["enabled"] and event != "merge_group":\n        jobs += ["rattle-compiler"]',
     "test_plan", ("test_a_change_to_the_compiler_the_library_bazel_or_the_bootstrap_needs_a_compiler_built_from_the_change",)),
    # the shards go on although the stamp job did not succeed
    (WF, "    name: Rattle tests, shard ${{ matrix.index }} of ${{ matrix.of }}\n    needs: [plan, rattle-select, rattle-compiler, rattle-stamp, rattle-remote]\n    if: ${{ !cancelled() && (needs.rattle-remote.result != 'success' || needs.rattle-remote.outputs.outcome != 'pass' || vars.BUILDBUDDY_COMPARE == 'on') && needs.rattle-stamp.result == 'success' && ",
     "    name: Rattle tests, shard ${{ matrix.index }} of ${{ matrix.of }}\n    needs: [plan, rattle-select, rattle-compiler, rattle-stamp, rattle-remote]\n    if: ${{ !cancelled() && (needs.rattle-remote.result != 'success' || needs.rattle-remote.outputs.outcome != 'pass' || vars.BUILDBUDDY_COMPARE == 'on') && ",
     "test_workflow_rules", ('test_tests_run_only_against_the_compiler_of_the_tree_they_judge', 'test_a_job_that_runs_when_another_was_skipped_still_needs_the_plan_to_have_run')),
    # A skipped compiler job is fine for ci-ok.
    (CI + "gate.py", '        elif job in required and result != PASSED:', '        elif job in required and result not in (PASSED, "skipped"):',
     "test_plan", ("test_a_green_ci_ok_needs_the_compiler_built_from_a_change_to_the_core_never_a_silent_skip",
                  "test_a_skipped_tests_or_proofs_job_is_red_also_when_the_other_kind_is_all_there_is",
                  "test_a_green_ci_ok_needs_the_framing_proof_checked_never_a_silent_skip")),
    # The Lean models are never required.
    (CI + "plan.py", '    if plan["lean"] and event != "merge_group":', '    if False:',
     "test_plan", "test_a_model_change_requires_the_lean_job"),
    # --- gate.py: what did not fit is not green
    (CI + "gate.py", '        elif int(left) > 0:', '        elif False:',
     "test_gate", "test_targets_that_did_not_fit_the_shards_make_it_red"),
    # --- gate.py: ci-ok says what was not checked
    (CI + "gate.py", "    for text in not_run(needs):", "    for text in []:",
     "test_gate", "test_a_green_run_still_says_what_it_did_not_check"),
    # --- bazel_select.py
    # The disk is never given back.
    (CI + "bazel_select.py", "        if left < floor:", "        if False:",
     "test_bazel_select", "test_a_package_at_a_time_and_a_clean_when_the_disk_runs_low"),
    # The first failure is forgotten.
    (CI + "bazel_select.py", "        status = status or rc\n", "        status = rc\n",
     "test_bazel_select", "test_no_clean_while_the_disk_is_roomy_and_a_failure_does_not_stop_the_next_package"),
    # What does not fit a shard is dropped without a word.
    (CI + "bazel_select.py", "            else:\n                left.append((ws, l))\n", "            else:\n                pass\n",
     "test_bazel_select", ("test_the_summary_names_what_was_left_out", "test_what_does_not_fit_is_left_out_and_never_dropped_silently",
                           "test_a_workspace_in_the_middle_that_wants_several_shards_leaves_one_for_the_last")),
    # A target that was never timed is free, so one shard takes everything.
    (CI + "bazel_select.py", '    return float(timings.get("defaults", {}).get(kind, DEFAULT_SECONDS[kind]))', "    return 0.0",
     "test_bazel_select", ("test_a_target_that_was_never_timed_is_not_free", "test_the_longest_measured_prefix_wins",
                           "test_what_does_not_fit_is_left_out_and_never_dropped_silently", "test_the_summary_names_what_was_left_out",
                           "test_a_large_workspace_leaves_a_shard_for_each_small_one",
                           "test_a_workspace_in_the_middle_that_wants_several_shards_leaves_one_for_the_last",
                           "test_the_time_of_a_target_itself_wins_over_its_package",
                           "test_the_slowest_tests_never_meet_in_one_shard")),
    # The proofs of the compiler are run as plain tests.
    (CI + "bazel_select.py", "                tests += [(ws, l) for l in labels if l not in proved]", "                tests += [(ws, l) for l in labels]",
     "test_bazel_select", ("test_the_members_of_the_proved_set_are_proofs_not_tests", "test_a_change_to_a_build_input_selects_everything",
                           "test_a_full_run_selects_everything_and_says_why")),
    # Bazel's failure is not the shard's failure.
    (CI + "bazel_select.py", "        status = status or rc\n", "        status = 0\n",
     "test_bazel_select", ("test_a_status_that_is_not_zero_is_the_shards_status_in_every_workspace", "test_bazels_failure_is_the_shards_failure",
                           "test_a_failed_proof_is_not_asked_again", "test_a_test_shard_without_a_test_stays_red",
                           "test_that_build_can_fail_the_shard",
                           "test_no_clean_while_the_disk_is_roomy_and_a_failure_does_not_stop_the_next_package")),
    # A package that does not load is an empty answer.
    (CI + "bazel_select.py", "        except RuntimeError as e:\n            errors.append(str(e))", "        except RuntimeError:\n            pass",
     "test_bazel_select", "test_a_package_that_does_not_load_is_an_error_not_an_empty_answer"),
    # A path that git quotes (non-ASCII) is in no workspace, so its tests are not selected.
    (CI + "bazel_select.py", '"--name-only", "-z", "--no-renames", base, head]', '"--name-only", "--no-renames", base, head]',
     "test_bazel_select", ("test_a_changed_file_with_a_non_ascii_name_reaches_its_tests", "test_a_change_to_a_build_input_selects_everything",
                           "test_a_change_that_also_edits_a_bzl_file_skips_no_file", "test_a_new_folder_with_no_build_file_reaches_nothing_and_says_so")),
    (CI + "bazel_select.py", '["git", "ls-files", "-z"]', '["git", "ls-files"]',
     "test_bazel_select", ("test_a_file_in_a_package_with_a_non_ascii_name_reaches_that_package", "test_a_changed_file_with_a_non_ascii_name_reaches_its_tests",
                           "test_select_asks_the_graph_and_hands_the_heavy_ones_on", "test_the_members_of_the_proved_set_are_proofs_not_tests",
                           "test_a_change_to_the_compiler_also_builds_the_verdicts", "test_a_change_to_a_leaf_reaches_only_its_own_tests",
                           "test_a_change_reaches_its_tests_and_those_of_the_packages_built_on_it", "test_a_full_run_selects_everything_and_says_why",
                           "test_a_package_that_does_not_load_is_an_error_not_an_empty_answer", "test_a_change_to_a_build_input_selects_everything",
                           "test_a_change_that_no_proof_reads_selects_nothing_and_says_so",
                           "test_a_new_folder_with_no_build_file_reaches_nothing_and_says_so",
                           "test_the_target_of_a_link_and_a_deleted_build_file_are_still_reached")),
    # --- lanes.py: one issue per lane
    (CI + "lanes.py", '        if i["title"] == title:', '        if title in i["title"]:',
     "test_lanes", "test_an_issue_with_another_title_is_not_ours"),
    (CI + "lanes.py", "        if number is not None:\n            must(", "        if False:\n            must(",
     "test_lanes", ("test_red_with_an_open_issue_comments_and_opens_nothing", "test_a_failed_comment_on_a_red_lane_is_an_error_not_a_report")),
    (CI + "lanes.py", '    return last_green_sha(repo, workflow, runner) != sha', '    return (last_green_sha(repo, workflow, runner) != sha) and False',
     "test_lanes", ("test_another_commit_is_a_change", "test_a_lane_that_was_never_green_runs", "test_an_answer_that_is_not_a_commit_runs_the_lane",
                    "test_a_failing_question_runs_the_lane")),
    (CI + "lanes.py", '    must("could not close the issue", gh("issue", "close", str(number), "--repo", repo, runner=runner))\n', "",
     "test_lanes", ("test_green_closes_the_open_issue_and_says_so", "test_a_failed_close_is_an_error_not_a_report")),
    # --- the workflow that builds and tests the Windows package (windows-package.yml) and its script
    # The Windows package is not checked against its own sums.
    (".github/scripts/windows_package.py", "            if listed.get(name) != sha256(data):", "            if False:",
     "test_windows_package", ("test_a_file_that_changed_after_the_sums_were_written_is_refused",
                              "test_an_extra_file_that_the_sums_do_not_list_is_refused")),
    # A file that is no Windows program passes as one.
    (".github/scripts/windows_package.py", '        if exe in files and files[exe][:2] != b"MZ":', "        if False:",
     "test_windows_package", "test_a_program_that_is_not_a_windows_program_is_refused"),
    # The package leaves out the objects at -O3, and `build --release` takes a minute again with nobody the wiser.
    (".github/scripts/windows_package.py", ', ("bodies", "rtb"), ("optimized", "rts"))', ', ("bodies", "rtb"))',
     "test_windows_package", ("test_a_package_is_laid_out_and_passes_its_own_check", "test_a_package_without_the_objects_at_o3_is_refused")),
    # A zip with a second folder at its top passes.
    (".github/scripts/windows_package.py", "        if tops != {NAME}:", "        if False:",
     "test_windows_package", "test_a_second_folder_at_the_top_is_refused"),
    # A symlink in the zip passes.
    (".github/scripts/windows_package.py", "            if (mode & 0o170000) == 0o120000:", "            if False:",
     "test_windows_package", "test_a_symlink_is_refused"),
    # The version of cargo-rattle is stamped on a script that has no version line, or has two.
    (".github/scripts/windows_package.py", "    if text.count(old) != 1:\n        fail(\"stack/cargo-rattle/cargo-rattle has no single",
     "    if False:\n        fail(\"stack/cargo-rattle/cargo-rattle has no single",
     "test_windows_package", "test_the_stamp_needs_exactly_one_version_line"),
    # A commit that is not 40 hex digits is taken.
    (".github/scripts/windows_package.py", '    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):', "    if False:",
     "test_windows_package", "test_a_commit_that_is_not_40_hex_digits_is_refused"),
    # A missing file of the standard library is not noticed.
    (".github/scripts/windows_package.py", "            if not source.is_file():\n                fail(f\"{source} is not there\")",
     "            if False:\n                fail(f\"{source} is not there\")",
     "test_windows_package", "test_a_missing_standard_library_file_stops_the_pack"),
    # build.cmd keeps its Unix line ends.
    (".github/scripts/windows_package.py", '    return re.sub(rb"\\r?\\n", b"\\r\\n", data)', "    return data",
     "test_windows_package", "test_build_cmd_has_windows_line_ends"),
    # A link to nothing is copied as if it were fine, and a symlink goes into the zip.
    (".github/scripts/windows_package.py", "            if path.is_symlink():\n                fail(f\"{path} is a symlink, which a zip does not take\")",
     "            if False:\n                fail(f\"{path} is a symlink, which a zip does not take\")",
     "test_windows_package", "test_a_zip_with_a_symlink_in_the_folder_is_not_written"),
    # The shape of the two workflows: a pull request starts the Windows one.
    (".github/workflows/windows-package.yml", "on:\n  workflow_dispatch:\n", "on:\n  pull_request:\n  workflow_dispatch:\n",
     "test_windows_package_workflow", "test_it_runs_by_hand_and_once_a_week_and_for_nothing_else"),
    # The Windows job that tests the package takes a checkout (and with it the symlinks of the tree).
    (".github/workflows/windows-package.yml", "    needs: [package]\n    runs-on: windows-2025\n    timeout-minutes: 45\n    permissions:\n      contents: read\n    steps:\n",
     "    needs: [package]\n    runs-on: windows-2025\n    timeout-minutes: 45\n    permissions:\n      contents: read\n    steps:\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n          persist-credentials: false\n",
     "test_windows_package_workflow", "test_the_two_windows_jobs_run_on_a_named_windows_and_check_out_nothing"),
    # The planted faults are not run on Windows.
    (".github/workflows/windows-package.yml", "-Plant $plant -SkipBuildCheck", "-SkipBuildCheck",
     "test_windows_package_workflow", "test_the_test_plants_a_fault_for_each_thing_it_looks_at"),
    (".github/workflows/windows-package.yml", "greeting = 'run prints the greeting'", "greeting = 'run prints a greeting'",
     "test_windows_package_workflow", "test_the_test_plants_a_fault_for_each_thing_it_looks_at"),
    (".github/workflows/windows-package.yml", "          exit 0  # else", "          # else",
     "test_windows_package_workflow", "test_the_planted_faults_do_not_fail_the_step_that_plants_them"),
    # --- lean.py
    (CI + "lean.py", "    if want != have:", "    if False:", "test_lean", "test_another_installed_version_stops_before_lake_runs"),
    # --- workflow_rules.py: the new rules
    (CI + "workflow_rules.py", "            if writes and not (cond and guarded(cond.group(1))):", "            if False:",
     "test_workflow_rules", ("test_a_write_job_that_a_pull_request_can_start_is_refused", "test_a_guard_that_only_looks_like_one_is_refused",
                            "test_a_guard_with_an_or_beside_it_is_refused", "test_a_guard_under_a_not_is_refused",
                            "test_a_guard_in_a_comment_is_refused", "test_a_guard_that_is_part_of_another_term_is_refused",
                            "test_the_five_forms_that_the_review_found_are_refused",
                            "test_brackets_that_do_not_balance_are_refused_and_balanced_ones_are_fine")),
    (CI + "workflow_rules.py", '        if not re.search(r"^\\s*(?:-\\s+)?shell:', '        if False and not re.search(r"^\\s*(?:-\\s+)?shell:',
     "test_workflow_rules", "test_a_run_step_without_a_shell_is_refused"),
    # --- the walk over the crates in rattle/bootstrap/steps.sh
    ("rattle/bootstrap/steps.sh", "for (i = n; i; --i)", "for (i = n; i > 1; --i)",
     "test_bootstrap_crates", "test_a_small_graph_with_a_cycle_a_named_target_and_shared_crates"),
    ("rattle/bootstrap/steps.sh", "count = split(line, words)", "count = 1; words[1] = line",
     "test_bootstrap_crates", "test_a_small_graph_with_a_cycle_a_named_target_and_shared_crates"),
    # --- a proof file whose name the compiler can't take, and a word for it with a second equals sign
    ("stack/cargo-rattle/cargo-rattle", '    if any("=" in part for part in below):', "    if False:",
     "test_proof_file_names", ("test_the_rule", "test_prove_refuses_it_in_a_library_below_the_program_before_any_step", "test_check_and_watch_refuse_it_and_build_does_not_read_it",
                               "test_status_counts_no_proof_with_such_a_file", "test_pack_and_the_reading_of_an_archive_refuse_it",
                               "test_the_index_has_the_same_rule")),
    ("stack/cargo-rattle/cargo-rattle", '                        refuse_proof_file("the crate `%s`" % crate.name, path.relative_to(crate.folder).as_posix())', "                        pass",
     "test_proof_file_names", ("test_prove_refuses_it_in_a_library_below_the_program_before_any_step", "test_a_line_end_in_a_name_is_refused_and_shown_in_quotes")),
    ("stack/cargo-rattle/cargo-rattle", '                        refuse_proof_file("the crate `%s`" % crate.name, rel[1:])', "                        pass",
     "test_proof_file_names", "test_check_and_watch_refuse_it_and_build_does_not_read_it"),
    ("stack/cargo-rattle/cargo-rattle", '            if not rel.startswith("src/") and proof_file_problem(rel):', "            if False:",
     "test_proof_file_names", "test_status_counts_no_proof_with_such_a_file"),
    ("stack/cargo-rattle/cargo-rattle", '        refuse_proof_file("the package", path.relative_to(folder).as_posix())\n', "",
     "test_proof_file_names", "test_pack_and_the_reading_of_an_archive_refuse_it"),
    ("stack/cargo-rattle/cargo-rattle", "        why = proof_file_problem(info.filename[len(top) + 1:])", "        why = None",
     "test_proof_file_names", "test_pack_and_the_reading_of_an_archive_refuse_it"),
    ("stack/cargo-rattle/cargo-rattle", "            text = os.path.relpath(os.path.join(base, path), base).replace(os.sep, \"/\")", "            pass",
     "test_proof_file_names", ("test_a_project_below_a_folder_with_the_sign_is_built_and_proved", "test_the_word_itself")),
    ("stack/cargo-rattle/cargo-rattle", '    signs = "=" if needs is None else "=,"', '    signs = ","',
     "test_proof_file_names", ("test_a_project_below_a_folder_with_the_sign_is_built_and_proved", "test_a_path_that_the_compiler_cannot_take_is_told_before_the_first_step", "test_the_word_itself")),
    ("stack/cargo-rattle/cargo-rattle", "        self.kit.logic_words(False, self.project.folder)  # says so if the kit lies where the compiler can't name it\n", "",
     "test_proof_file_names", "test_a_path_that_the_compiler_cannot_take_is_told_before_the_first_step"),
    # --- the index takes a package with a proof file whose name the compiler can't take
    (".github/scripts/crate_index.py", 'any("=" in part or part[0] in "-@" for part in parts[at + 1:])', "False",
     "test_crate_index", "test_each_hostile_zip_is_refused_with_its_code"),
    # --- a recheck takes a result that the kit brings, or a step that checks less
    ("stack/cargo-rattle/cargo-rattle", "        self.kit.check_replay()\n", "",
     "test_prove_recheck", ("test_a_recipe_that_leaves_a_result_unchecked_is_refused_before_any_step",
                            "test_a_recipe_with_other_options_than_the_rules_give_is_refused_before_any_step")),
    ("stack/cargo-rattle/cargo-rattle", "                    good = made.get(value) == _RECIPE_READS[word]", "                    good = True",
     "test_prove_recheck", "test_a_recipe_that_leaves_a_result_unchecked_is_refused_before_any_step"),
    ("stack/cargo-rattle/cargo-rattle", "                    good = word in _RECIPE_VALUES or word.startswith(\"--max-\")", "                    good = True",
     "test_prove_recheck", "test_a_recipe_that_leaves_a_result_unchecked_is_refused_before_any_step"),
    # --- the modules that a recheck lets a crate leave out of its proof are those of its BUILD.bazel
    ("stack/cargo-rattle/cargo-rattle", '("alloc-unproved", "object-unproved", "vec-unproved")', '("alloc-unproved", "object-unproved", "vec-unproved", "more-unproved")',
     "test_prove_recheck", "test_each_crate_may_leave_out_what_its_build_file_leaves_out"),
    ("stack/cargo-rattle/cargo-rattle", '"object-unproved", "slice-disjoint-unproved"),', '"object-unproved"),',
     "test_prove_recheck", "test_each_crate_may_leave_out_what_its_build_file_leaves_out"),
    # --- the lock file of watch: a link is followed
    ("stack/cargo-rattle/cargo-rattle", '    if is_link(path):\n        die("%s is a link, and this command locks', '    if False:\n        die("%s is a link, and this command locks',
     "test_check_watch", "test_a_link_or_a_pipe_in_the_place_of_the_lock_is_told"),
    # --- an archive with a folder that Git takes as a repository, its parts spread over two folders
    ("stack/cargo-rattle/cargo-rattle", 'if "commondir" in here or {"objects", "refs"} <= here:', 'if {"objects", "refs"} <= here:',
     "test_archive_git", "test_a_folder_that_git_takes_as_a_repository_is_refused"),
    (".github/scripts/crate_index.py", 'there(home + "/commondir") or (there(home + "/objects")', '(there(home + "/objects")',
     "test_crate_index", "test_each_hostile_zip_is_refused_with_its_code"),
    # --- the settings of a project name an index on another computer
    ("stack/cargo-rattle/cargo-rattle", 'startswith(("//", "/??/"))', 'startswith("//")',
     "test_network_addresses", ("test_the_second_spelling_of_a_device_path_is_another_computer", "test_a_file_address_is_judged_by_the_path_that_windows_makes_of_it",
                                "test_a_project_cannot_name_an_index_on_another_computer")),
    ("stack/cargo-rattle/cargo-rattle", "                if is_other_computer(index):", "                if False:",
     "test_network_addresses", "test_a_project_cannot_name_an_index_on_another_computer"),
    # --- stack/cargo-rattle: `cargo rattle doctor` (the pull request 282, and what was mended on top of it)
    ("stack/cargo-rattle/cargo-rattle", '    if _platform.machine().lower() not in ("x86_64", "amd64"):\n        return "skip", "AVX2", "not an x86 processor", None\n', '',
     'test_doctor_real', 'test_an_arm_processor_is_not_asked'),
    ("stack/cargo-rattle/cargo-rattle", '        if any("avx2" in line.lower().split() for line in cpuinfo.splitlines()\n               if line.lower().startswith("flags")):', '        if "avx2" in cpuinfo.lower():',
     'test_doctor_real', ('test_only_the_flags_line_counts', 'test_a_flag_is_a_whole_word')),
    ("stack/cargo-rattle/cargo-rattle", 'print(json.dumps(_doctor_json(results), indent=2))', 'print(json.dumps(_doctor_json(results), indent=2, ensure_ascii=False))',
     'test_doctor_real', 'test_json_is_valid_on_a_console_that_cannot_show_a_letter'),
    ("stack/cargo-rattle/cargo-rattle", '    except (OSError, RuntimeError) as e:  # the folder was removed', '    except RuntimeError as e:  # the folder was removed',
     'test_doctor_real', ('test_a_folder_that_is_gone', 'test_a_folder_that_cannot_be_read', 'test_the_real_folder_removed_under_it')),
    ("stack/cargo-rattle/cargo-rattle", '    except (OSError, RuntimeError) as e:  # the folder was removed', '    except OSError as e:  # the folder was removed',
     'test_doctor_real', 'test_no_home_folder'),
    ("stack/cargo-rattle/cargo-rattle", '    except (OSError, RuntimeError) as e:\n        return "error", "Toolchain"', '    except RuntimeError as e:\n        return "error", "Toolchain"',
     'test_doctor_real', 'test_the_toolchain_line_when_the_folder_is_gone'),
    ("stack/cargo-rattle/cargo-rattle", '        return ("error", "Proof kit", str(e).replace(', '        return ("warning", "Proof kit", str(e).replace(',
     'test_doctor test_doctor_real', ('test_kit_missing', 'test_a_kit_made_for_another_compiler_is_an_error', 'test_a_kit_with_garbage_in_it')),
    ("stack/cargo-rattle/cargo-rattle", '    if not (done.stdout + done.stderr).strip():\n        return "error", "Compiler runs", "exit 0, but it printed nothing", again\n', '',
     'test_doctor_real', 'test_a_compiler_that_prints_nothing'),
    ("stack/cargo-rattle/cargo-rattle", '        if remedy and status != "ok":\n            lines.append', '        if remedy and status in ("error", "warning"):\n            lines.append',
     'test_doctor_real', 'test_a_skip_with_a_note_shows_it_as_a_note'),
    ("stack/cargo-rattle/cargo-rattle", '        if remedy and status != "ok":\n            entry["remedy"] = remedy', '        if remedy and status in ("error", "warning"):\n            entry["remedy"] = remedy',
     'test_doctor', 'test_no_remedy_key_for_ok'),
    ("stack/cargo-rattle/cargo-rattle", '_MIN_FREE_MEMORY = 1536 << 20', '_MIN_FREE_MEMORY = 0',
     'test_doctor_real', ('test_less_than_the_smallest_proof_needs', 'test_a_limit_of_the_container_counts')),
    ("stack/cargo-rattle/cargo-rattle", '                    used -= int(stat.get("inactive_file", 0)) + int(stat.get("active_file", 0))\n', '                    pass\n',
     'test_doctor_real', 'test_the_file_cache_of_a_container_is_not_used_memory'),
    ("stack/cargo-rattle/cargo-rattle", '            if limit.isdigit() and int(limit) < total:', '            if False:',
     'test_doctor_real', ('test_a_limit_of_the_container_counts', 'test_the_file_cache_of_a_container_is_not_used_memory')),
    ("stack/cargo-rattle/cargo-rattle", '            if status == 0 and args[0] == "run" and "42" not in out:', '            if False:',
     'test_doctor_real', 'test_a_program_that_prints_garbage_is_no_pass'),
    ("stack/cargo-rattle/cargo-rattle", '        if IS_WINDOWS:\n            return [build, ("skip", "Trial proof", "proofs need Linux (see Proof kit)", None)]', '        if False:\n            return []',
     'test_doctor_real', 'test_on_windows_the_proof_is_left_out'),
    ("stack/cargo-rattle/cargo-rattle", '        fix = (_LOW_MEMORY if status in (-9, 137) or "SIGKILL" in said else\n               "run `cargo rattle new hello` and `cargo rattle prove`', '        fix = (_LOW_MEMORY if status in (-9, 137) else\n               "run `cargo rattle new hello` and `cargo rattle prove`',
     'test_doctor_real', 'test_a_killed_proof_is_a_lack_of_memory'),
    ("stack/cargo-rattle/cargo-rattle", '            os.killpg(proc.pid, 9)  # it has a process group of its own (start_new_session)', '            pass',
     'test_doctor_real', 'test_a_compiler_that_hangs_is_stopped_with_what_it_started'),
    ("stack/cargo-rattle/cargo-rattle", '        return "error", "Standard library", "missing: %s" % ", ".join(missing), again', '        return "error", "Standard library", "missing: %s" % ", ".join(missing), None',
     'test_doctor_real', 'test_each_error_and_warning_has_a_remedy'),
    ("stack/cargo-rattle/cargo-rattle", '    working = compiler is not None and all(', '    working = compiler is not None or all(',
     'test_doctor_real', 'test_a_broken_compiler_gets_no_trial'),
    ("stack/cargo-rattle/cargo-rattle", '    if IS_WINDOWS:\n        return "skip", "Proof kit", "proofs need Linux", _WSL_FIX\n    if compiler is None:\n        return "skip", "Proof kit", "no compiler", None\n', '    if compiler is None:\n        return "skip", "Proof kit", "no compiler", None\n    if IS_WINDOWS:\n        return "skip", "Proof kit", "proofs need Linux", _WSL_FIX\n',
     'test_doctor_real', 'test_windows_says_where_proofs_run_even_without_a_compiler'),
    # --- stack/cargo-rattle: `cargo rattle check` and `cargo rattle watch`
    ('stack/cargo-rattle/cargo-rattle', '        if mode == "check":\n            print(not_checked_note(), file=sys.stderr)\n        sys.exit(FAILED)', '        sys.exit(FAILED)',
     'test_check_watch', 'test_a_failed_check_ends_with_that_line_too_and_exits_101'),
    ('stack/cargo-rattle/cargo-rattle', '"verdict": res.verdict, "proved": False,', '"verdict": res.verdict, "proved": res.ok,',
     'test_check_watch', ('test_json_of_a_good_package_is_only_the_end', 'test_json_has_the_lines_of_a_check_for_each_cycle_and_a_last_line')),
    ('stack/cargo-rattle/cargo-rattle', ' or (x[3] is not None and y[3] is not None and x[3] != y[3])', '',
     'test_check_watch', 'test_a_save_with_the_same_size_in_the_same_second_is_seen'),
    ('stack/cargo-rattle/cargo-rattle', 'moved = result.before is not None and snapshots_differ(now, result.before)', 'moved = False',
     'test_check_watch', ('test_a_save_during_the_check_is_still_checked_again', 'test_a_save_while_the_check_runs_is_checked_at_once_and_only_the_last_state_is_shown')),
    ('stack/cargo-rattle/cargo-rattle', '        if self.proc is not None:\n            _kill_tree(self.proc)\n        if self.thread is not None:', '        if self.thread is not None:',
     'test_check_watch', 'test_a_command_beside_the_watch_is_ended_by_cancel_with_its_children'),
    ('stack/cargo-rattle/cargo-rattle', 'text = p("warn", "proof  NOT PROVED")', 'text = p("warn", "proof  PROVED")',
     'test_check_watch', ('test_a_proof_line_never_calls_a_check_a_proof', 'test_the_first_screen_says_check_and_never_says_proved', 'test_the_proof_line_says_not_proved_for_a_package_that_was_never_proved')),
    ('stack/cargo-rattle/cargo-rattle', 'if contract and self.proved_hashes.get(n, (None,))[0] != h)', 'if self.proved_hashes.get(n, (None,))[0] != h)',
     'test_check_watch', 'test_a_function_that_changed_since_the_proof_is_named_and_one_without_a_contract_is_not'),
    ('stack/cargo-rattle/cargo-rattle', '    for package in project.packages:\n        files.append(Path(package.folder) / MANIFEST)\n    files.append(Path(project.folder) / MANIFEST)\n', '',
     'test_check_watch', ('test_a_broken_manifest_is_shown_and_the_session_goes_on', 'test_a_new_dependency_in_rattle_json_is_checked_and_then_watched')),
    ('stack/cargo-rattle/cargo-rattle', 'self.color = want == "always" or (want == "auto" and self.clear and "NO_COLOR" not in os.environ)', 'self.color = want == "always" or (want == "auto" and "NO_COLOR" not in os.environ)',
     'test_check_watch', ('test_without_a_terminal_there_are_no_colors_and_no_clearing', 'test_a_dumb_terminal_gets_no_escape_sequences_even_if_it_is_a_terminal')),
    ('stack/cargo-rattle/cargo-rattle', '            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)', '            pass',
     'test_check_watch', 'test_a_second_watch_in_the_same_package_is_refused_and_a_first_that_ended_leaves_no_lock'),
    ('stack/cargo-rattle/cargo-rattle', 'room = max(0, self.height() - 1 - len(head) - len(foot) - 2)', 'room = 10 ** 6',
     'test_check_watch', 'test_the_screen_is_never_higher_than_the_terminal'),
    ('stack/cargo-rattle/cargo-rattle', 'self.out.write("\\x1b[H" + "".join(l + "\\x1b[K\\n" for l in lines) + "\\x1b[J")', 'self.out.write("\\x1b[H\\x1b[2J" + "\\n".join(lines) + "\\n")',
     'test_check_watch', 'test_each_draw_goes_over_the_old_screen_and_never_blanks_it'),
    ('stack/cargo-rattle/cargo-rattle', 'start = max(0, column - room // 2) if column + 4 > room else 0', 'start = 0',
     'test_check_watch', 'test_a_narrow_window_keeps_the_words_and_the_mark_that_points_at_the_error'),
    # --- stack/cargo-rattle/starter.py: what it keeps of the program counts for these very bytes, made by this Python, and lies beside it
    ("stack/cargo-rattle/starter.py", 'head = MAGIC_NUMBER + (3).to_bytes(4, "little") + source_hash(source)', 'head = MAGIC_NUMBER + (3).to_bytes(4, "little") + len(source).to_bytes(8, "little")',
     'test_starter', ('test_another_program_with_the_old_size_and_time_is_run', 'test_its_bytecode_is_kept_and_used')),
    ("stack/cargo-rattle/starter.py", 'if data.startswith(head):', 'if data[4:16] == head[4:]:',
     'test_starter', 'test_what_another_python_kept_is_not_used'),
    ("stack/cargo-rattle/starter.py", 'except (OSError, ValueError, EOFError, TypeError):', 'except (OSError, ValueError):',
     'test_starter', 'test_a_kept_file_that_was_cut_off_is_made_again'),
    ("stack/cargo-rattle/cargo-rattle", 'bisect, difflib, fnmatch, lzma, random = (_Later(name) for name in ("bisect", "difflib", "fnmatch", "lzma", "random"))', 'import bisect, difflib, fnmatch, lzma, random',
     'test_starter', 'test_a_command_that_needs_no_network_and_no_archive_imports_nothing_for_them'),
    # --- stack/cargo-rattle: `prove` and the seal of its proof kit, the review's decisions
    ("stack/cargo-rattle/cargo-rattle", 'return (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_dev)', 'return (st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev)',
     'test_prove_floor', ('test_a_flipped_byte_with_the_old_size_and_time_is_found', 'test_another_compiler_with_the_old_size_and_time_is_found')),
    ("stack/cargo-rattle/cargo-rattle", '        if not self.kit.still_whole():', '        if False:',
     'test_prove_floor', ('test_a_kit_that_changes_while_the_proof_runs_gets_no_yes', 'test_a_proof_that_ends_with_a_changed_kit_leaves_no_program')),
    ("stack/cargo-rattle/cargo-rattle", 'max(st.st_mtime_ns, st.st_ctime_ns) < listed - _KIT_SEAL_AGE_NS', 'True',
     'test_prove_floor', 'test_a_file_of_the_kit_that_was_written_a_moment_ago_keeps_the_kit_from_being_sealed'),
    ("stack/cargo-rattle/cargo-rattle", '        prctl(1, kill, 0, 0, 0)  # PR_SET_PDEATHSIG', '        pass',
     'test_prove_floor', 'test_a_step_does_not_outlive_a_prove_that_is_killed'),
    ("stack/cargo-rattle/cargo-rattle", 'n = max(1, -(-quota // period))', 'n = max(1, quota // period)',
     'test_prove_floor', ('test_a_quota_of_a_cgroup_2_group_is_rounded_up', 'test_a_quota_of_cgroup_1')),
    ("stack/cargo-rattle/cargo-rattle", 'if known_index(name) is not None and path != own and index != known_index(name):', 'if False:',
     'test_known_indexes', 'test_a_project_may_name_a_new_index_but_not_point_a_known_name_elsewhere'),
    ("stack/cargo-rattle/cargo-rattle", 'if source is not None and not _is_on_release_page(source):', 'if False:',
     'test_toolchain', ('test_a_pin_with_a_url_that_is_not_our_release_page_downloads_nothing_and_says_the_command',
                        'test_a_pin_that_leaves_our_release_page_by_dots_downloads_nothing')),
    ("stack/cargo-rattle/cargo-rattle", 'return url.startswith(RELEASES + "/") and "%" not in path and not {".", ".."} & set(re.split(r"[/?#;]", path))', 'return url.startswith(RELEASES + "/")',
     'test_toolchain', 'test_a_pin_that_leaves_our_release_page_by_dots_downloads_nothing'),
    ("stack/cargo-rattle/cargo-rattle", '            if not self.unchecked:\n                feats += ["--checks", name]\n', '            if False:\n                feats += ["--checks", name]\n',
     'test_build', 'test_the_steps_of_a_library_check_as_build_does'),
    ("stack/cargo-rattle/cargo-rattle", 'print(UNCHECKED_NOTE if self.unchecked else PLAIN_DIALECT_NOTE, file=sys.stderr)', 'print(PLAIN_DIALECT_NOTE, file=sys.stderr)',
     'test_build', 'test_an_unchecked_build_never_says_that_it_checks'),

    # --- stack/cargo-rattle: `cargo rattle try` (what it sets aside, and what it counts)
    ("stack/cargo-rattle/cargo-rattle", 'c if c in "\\r\\n" else " "', '" "',
     "test_try", 'test_blanking_keeps_every_newline_and_the_length'),
    ("stack/cargo-rattle/cargo-rattle", '                return not values[0] if values else True', '                return values[0] if values else True',
     "test_try", ('test_cfg_attr_path_moves_a_module', 'test_cfg_conditions')),
    ("stack/cargo-rattle/cargo-rattle", '            if _try_off(file, chain, crate.holds):', '            if False:',
     "test_try", 'test_an_item_that_the_parser_refuses_but_cfg_leaves_out_does_not_count'),
    ("stack/cargo-rattle/cargo-rattle", '        elif "default" in self.features and not no_default:', '        elif "default" in self.features:',
     "test_try", ('test_a_manifest_chooses_features_as_cargo_does', 'test_default_features_are_on_unless_refused')),
    ("stack/cargo-rattle/cargo-rattle", '                if name == "cfg" and args is not None and not _try_cfg(args, self.holds):\n                    off = True', '                if False:\n                    off = True',
     "test_try", ('test_a_feature_that_is_asked_for_turns_them_on', 'test_a_feature_that_is_off_leaves_its_functions_out')),
    ("stack/cargo-rattle/cargo-rattle", 'key=lambda c: (-len(c.fns), -c.sites, c.key))', 'key=lambda c: (len(c.fns), -c.sites, c.key))',
     "test_try", 'test_causes_are_grouped_counted_and_the_most_frequent_comes_first'),
    ("stack/cargo-rattle/cargo-rattle", '        if best is not None:\n            lost[fn.key] = best["cause"]', '        if best is not None and False:\n            lost[fn.key] = best["cause"]',
     "test_try", ('test_a_function_that_did_not_build_is_never_offered', 'test_a_member_that_went_with_an_item_that_was_set_aside_is_no_cause_of_its_own', 'test_a_name_that_is_not_found_is_named', 'test_a_name_that_went_with_a_part_of_a_use_is_no_cause_of_its_own', 'test_a_type_that_is_set_aside_takes_its_users_with_it_and_they_are_counted_as_following', 'test_causes_are_grouped_counted_and_the_most_frequent_comes_first')),

    ("stack/cargo-rattle/cargo-rattle", '    return name == "target" and ((parent / "Cargo.toml").is_file() or (parent / name / "CACHEDIR.TAG").is_file())', '    return name == "target"',
     "test_try", 'test_a_module_called_target_is_copied_and_the_folder_where_cargo_builds_is_not'),
    ("stack/cargo-rattle/cargo-rattle", '    _try_modules_with_no_file(run, tgt, ranges)\n', '',
     "test_try", 'test_a_module_with_no_file_is_set_aside_and_the_rest_is_still_tried'),
    ("stack/cargo-rattle/cargo-rattle", '    if len(members) > _TRY_MOST_PACKAGES:', '    if False:',
     "test_try", 'test_a_workspace_with_more_packages_than_are_tried_says_so'),
    ("stack/cargo-rattle/cargo-rattle", '            return Path(os.path.relpath(path, self.env.workspace)).as_posix()', '            return rel',
     "test_try", ('test_the_files_of_a_workspace_are_named_from_its_folder', 'test_a_file_of_a_dependency_beside_the_folder_is_named_from_the_folder')),
    ("stack/cargo-rattle/cargo-rattle", '            status, out, err = run_compiler(command, cwd, left)', '            status, out, err = run_compiler(command, cwd)',
     "test_try", ('test_a_long_step_is_cut_off_at_the_time_limit', 'test_no_compiler_step_may_run_past_the_time_limit')),
    ("stack/cargo-rattle/cargo-rattle", '        if time.monotonic() > env.deadline:  # the step was cut off, or its answer comes too late to act on\n', '        if False:\n',
     "test_try", 'test_a_long_step_is_cut_off_at_the_time_limit'),
    ("stack/cargo-rattle/cargo-rattle", '        return "name:" + name, "name", "the name `%s`, which is not found" % name, _TRY_HINTS["other"], None\n    if re.match', '        return "name:" + name, "name", "a name that is not found", _TRY_HINTS["other"], None\n    if re.match',
     "test_try", 'test_a_name_that_is_not_found_is_named'),
    ("stack/cargo-rattle/cargo-rattle", '            lost = tgt.removed_methods.get(tok) or tgt.removed_impls.get(owner)\n', '            lost = None\n',
     "test_try", 'test_a_member_that_went_with_an_item_that_was_set_aside_is_no_cause_of_its_own'),
    ("stack/cargo-rattle/cargo-rattle", '        if it.kind in ("macro", "macro-call", "other"):  # `krate::name! { .. }` is an "other"\n', '        if False:\n',
     "test_try", 'test_a_member_that_went_with_an_item_that_was_set_aside_is_no_cause_of_its_own'),
    ("stack/cargo-rattle/cargo-rattle", 'or not owner[:1].isupper() or owner in tgt.crate.defined:', 'or True:',
     "test_try", 'test_a_member_that_the_library_lacks_stays_a_cause_even_if_one_of_that_name_was_set_aside'),
    ("stack/cargo-rattle/cargo-rattle", 'for n in [toks[k][0]] + _try_leaves(toks, first - 1, last):', 'for n in [toks[k][0]]:',
     "test_try", 'test_a_name_that_went_with_a_part_of_a_use_is_no_cause_of_its_own'),
    ("stack/cargo-rattle/cargo-rattle", '            if added and err["message"].startswith(_TRY_FOLLOWS):\n', '            if False:\n',
     "test_try", 'test_an_error_that_only_follows_waits_for_the_next_round'),
    ("stack/cargo-rattle/cargo-rattle", 'if tgt.run.edition == "2015" and k is not None', 'if False and k is not None',
     "test_try", 'test_a_path_of_edition_2015_says_to_write_crate'),
    ("stack/cargo-rattle/cargo-rattle", '            path = path[1:]  # `self::std::..`, below an `extern crate std;`\n', '            pass\n',
     "test_try", 'test_a_library_path_below_self_is_named_as_the_library_has_it'),
    ("stack/cargo-rattle/cargo-rattle", 'if len(c.said) == 1 and "`_`" in c.title else c.title', 'if False else c.title',
     "test_try", 'test_a_message_of_one_kind_is_the_title_and_of_two_kinds_leaves_the_names_out'),
    ("stack/cargo-rattle/cargo-rattle", 'if getattr(args, "target_dir", None) else "target/rattle-try"\n', 'if False else "target/rattle-try"\n',
     "test_try", 'test_the_text_names_the_folder_of_the_copy'),
    ("stack/cargo-rattle/cargo-rattle", '                if t["status"] == "did not end":\n', '                if False:\n',
     "test_try", ('test_a_limit_on_the_rounds_leaves_the_rest_undecided_and_says_so', 'test_an_error_that_names_no_place_ends_the_rounds_without_a_claim')),

    # --- stack/cargo-rattle: a shared object with no checks is not taken for one that has them
    ("stack/cargo-rattle/cargo-rattle", 'self.key(order, ["shared", crate.name] + (["unchecked"] if self.unchecked else []))', 'self.key(order, ["shared", crate.name])',
     "test_shared", 'test_unchecked_and_checked_are_two_builds_and_the_note_says_which_one_it_is'),

    # --- stack/cargo-rattle: the numbers that `prove` says under a refused goal (broken by)
    ('stack/cargo-rattle/cargo-rattle', '            left = self.number(left) + right if op == "+" else max(self.number(left) - right, 0)  # ℕ stops at 0', '            left = self.number(left) + right if op == "+" else self.number(left) - right',
     'test_broken_by', 'test_arithmetic_stops_at_zero_and_binds_as_written'),
    ('stack/cargo-rattle/cargo-rattle', '        if goal["name"] != "returns" and not goal["name"].startswith("returns-"):\n            return None\n', '',
     'test_broken_by', ('test_a_clause_that_holds_for_the_run_says_that_the_values_are_no_run_of_the_program', 'test_a_goal_has_its_values_by_name_and_the_line_that_human_prints', 'test_a_line_stands_under_the_place_of_the_function_and_the_compilers_text_is_kept', 'test_a_loop_goal_is_never_run', 'test_if_a_fits_line_said_counterexample_the_test_for_the_word_would_see_it', 'test_the_values_are_the_users_names_in_the_order_of_the_parameters')),
    ('stack/cargo-rattle/cargo-rattle', '                if clause is None or _bb_holds(clause, env) is not True:\n                    return None', '                if False:\n                    return None',
     'test_broken_by', 'test_nothing_is_run_where_the_requires_is_not_known_to_hold'),
    ('stack/cargo-rattle/cargo-rattle', '            if not low <= number <= high:\n                return None\n', '',
     'test_broken_by', 'test_a_value_out_of_the_range_of_its_type_is_not_run'),
    ('stack/cargo-rattle/cargo-rattle', '        return -int(found.group(1)) - 1\n', '        return -int(found.group(1))\n',
     'test_broken_by', ('test_numbers_that_are_not_whole_numbers_are_dropped_and_signed_ones_are_read', 'test_the_values_of_each_recorded_goal_are_read_in_the_users_names')),
    ('stack/cargo-rattle/cargo-rattle', '        if how.startswith("proofs/") or any(_LIMIT_WORDS.search(n) for n in notes):\n            return None', '        if how.startswith("proofs/"):\n            return None',
     'test_broken_by', 'test_a_goal_that_a_tactic_gave_up_on_says_nothing'),
    ('stack/cargo-rattle/cargo-rattle', '_BB_RUNS_MOST = 4 ', '_BB_RUNS_MOST = 400 ',
     'test_broken_by', 'test_only_a_few_different_calls_are_built'),
    ('stack/cargo-rattle/cargo-rattle', '        if _BBParser(message, env).top() is not False:\n            return None', '        if _BBParser(message, env).top() is not True:\n            return None',
     'test_broken_by', ('test_a_goal_has_its_values_by_name_and_the_line_that_human_prints', 'test_the_values_are_the_users_names_in_the_order_of_the_parameters')),
    ('stack/cargo-rattle/cargo-rattle', '            where = a + 1\n            if _BLOCK_PLACE.match', '            where = a + 1\n            if False and _BLOCK_PLACE.match',
     'test_broken_by', 'test_a_line_stands_under_the_place_of_the_function_and_the_compilers_text_is_kept'),
    ('stack/cargo-rattle/cargo-rattle', '        if entry["caveat"]:\n            text += " (%s)" % entry["caveat"]', '        if False:\n            pass',
     'test_broken_by', 'test_what_the_tactic_left_out_is_said_in_the_line'),
    ('stack/cargo-rattle/cargo-rattle', '            elif ran["holds"] is True:', '            elif ran["holds"] is None:',
     'test_broken_by', ('test_a_clause_that_cannot_be_computed_is_not_called_false', 'test_a_clause_that_holds_for_the_run_says_that_the_values_are_no_run_of_the_program', 'test_if_a_clause_always_held_a_wrong_run_would_be_called_right')),
    ('stack/cargo-rattle/cargo-rattle', '    if len(parts) == 2 and parts[0].startswith("loop-") and not parts[1].endswith("-initial"):', '    if len(parts) == 2 and parts[0].startswith("loop-"):',
     'test_broken_by', 'test_names_that_have_no_name_of_the_users_are_dropped'),

    # A link that another link's path goes through is not kept.
    ('tools/ci/unread.py', '                        steps.add(head)\n', '                        pass\n',
     'test_unread', ('test_a_chain_of_folders_reads_every_link_on_the_way',
                       'test_a_link_to_a_folder_in_the_middle_of_a_link_path_is_read',
                       'test_the_same_when_the_change_removes_the_link_to_the_folder')),
    # A glob that is not a list of strings is taken for known.
    ('tools/ci/unread.py', 'all(GLOB_ARGUMENT.fullmatch(a) for a in args)', 'True',
     'test_unread', ('test_a_glob_that_is_not_a_list_of_strings_is_in_doubt',
                       'test_a_glob_that_may_return_folders_is_in_doubt',
                       'test_anything_in_doubt_is_read')),
    # A glob that also returns folders is judged by its patterns alone.
    ('tools/ci/unread.py', '|include|exclude|allow_empty)*")', '|\\d|include|exclude_directories|exclude|allow_empty)*")',
     'test_unread', 'test_a_glob_that_may_return_folders_is_in_doubt'),
    # A file named BUILD below the top is not searched for labels.
    ('tools/ci/unread.py', '"BUILD", "*/BUILD", flags', '"BUILD", flags',
     'test_unread', 'test_a_label_in_a_file_named_just_build_is_read'),
    # Arithmetic, macros and comprehensions are taken for plain names.
    ('tools/ci/unread.py', 'if code is None or DOUBT.search(code) or ', 'if code is None or ',
     'test_unread', ('test_anything_in_doubt_is_read',
                       'test_what_computes_a_name_leaves_the_file_in_doubt')),
    # A change that edits a file Bazel loads skips files all the same.
    ('tools/ci/unread.py', 'tree.config_changed or tree.linked(path)', 'tree.linked(path)',
     'test_unread', 'test_a_change_that_edits_a_file_bazel_loads_skips_no_file'),
    # A label built from a variable is taken for a plain name.
    # A label built from a variable is taken for a plain name.
    ('tools/ci/unread.py', '                return False                       # `"//:" + name`', '                pass                       # `"//:" + name`',
     'test_unread', ('test_a_label_built_out_of_a_variable_makes_every_file_read',
                       'test_a_label_put_together_in_a_build_file_makes_every_file_read',
                       'test_a_label_put_together_in_a_bzl_file_makes_every_file_read',
                       'test_a_literal_that_is_assigned_or_given_to_a_call_that_is_not_listed_is_in_doubt',
                       'test_the_sites_of_the_tree_that_were_read_are_not_in_doubt_and_a_new_one_is',
                       'test_what_a_random_spelling_reads_is_never_called_unread')),
    ('tools/ci/unread.py', '            if in_doubt(text, path):', '            if False:',
     'test_unread', ('test_a_label_built_out_of_a_variable_makes_every_file_read',
                       'test_a_label_put_together_in_a_build_file_makes_every_file_read',
                       'test_a_label_put_together_in_a_bzl_file_makes_every_file_read',
                       'test_a_literal_that_is_assigned_or_given_to_a_call_that_is_not_listed_is_in_doubt',
                       'test_the_sites_of_the_tree_that_were_read_are_not_in_doubt_and_a_new_one_is',
                       'test_what_a_random_spelling_reads_is_never_called_unread')),
    # A string that is assigned, returned, or given to a call that is not listed is taken for a plain label.
    ('tools/ci/unread.py', '(joined or not known) and piece(value)', 'joined and piece(value)',
     'test_unread', ('test_a_label_put_together_in_a_build_file_makes_every_file_read',
                       'test_a_label_put_together_in_a_bzl_file_makes_every_file_read',
                       'test_a_literal_that_is_assigned_or_given_to_a_call_that_is_not_listed_is_in_doubt',
                       'test_what_a_random_spelling_reads_is_never_called_unread')),
    ('tools/ci/unread.py', 'call is not None and (call[1] in LABEL_CALLS or call[2] in LABEL_ATTRS)', 'True',
     'test_unread', ('test_a_literal_that_is_assigned_or_given_to_a_call_that_is_not_listed_is_in_doubt',
                       'test_what_a_random_spelling_reads_is_never_called_unread')),
    # A label that is followed by `+`, `%`, `.format` or an index is taken for a complete one.
    ('tools/ci/unread.py', 'joined = after in ("+", "%", ".", "[", "*") or ', 'joined = ',
     'test_unread', ('test_a_label_put_together_in_a_build_file_makes_every_file_read',
                       'test_a_label_put_together_in_a_bzl_file_makes_every_file_read',
                       'test_what_a_random_spelling_reads_is_never_called_unread')),
    # The brackets that close behind a literal hide what follows them.
    ('tools/ci/unread.py', 'after = _next(text, i, ")")', 'after = _next(text, i)',
     'test_unread', ('test_a_label_put_together_in_a_build_file_makes_every_file_read',
                       'test_a_label_put_together_in_a_bzl_file_makes_every_file_read')),
    # A label that reaches other text by a detour is taken for a complete one: it is put into a format, it is one itself, it stands behind
    # the `for` of a comprehension, or in a bracket that is indexed. And a new statement on the next line is no index.
    ('tools/ci/unread.py', 'or last == "%" or', 'or',
     'test_unread', 'test_a_label_that_reaches_other_text_by_a_detour_is_in_doubt'),
    ('tools/ci/unread.py', ' or "%" in value or "{" in value', '',
     'test_unread', 'test_a_format_that_is_given_plainly_is_in_doubt'),
    ('tools/ci/unread.py', '                        detours.append((behind_for, len(out)))', '                        pass',
     'test_unread', 'test_a_label_that_reaches_other_text_by_a_detour_is_in_doubt'),
    ('tools/ci/unread.py', '                        detours.append((first, len(out)))', '                        pass',
     'test_unread', ('test_a_label_that_reaches_other_text_by_a_detour_is_in_doubt',
                       'test_what_a_random_spelling_reads_is_never_called_unread')),
    ('tools/ci/unread.py', 'end="" if frames else "\\n"', 'end=""',
     'test_unread', 'test_a_complete_label_beside_a_comprehension_or_an_index_reads_its_own_file_only'),
    # A site of the tree that was read is no longer exempt, or every repository name counts as a piece of a label of the root package.
    ('tools/ci/unread.py', 'if line in EXEMPT.get(path, ()):', 'if False:',
     'test_unread', ('test_the_sites_of_the_tree_that_were_read_are_not_in_doubt_and_a_new_one_is')),
    ('tools/ci/unread.py', '"rattle".startswith(m.group("repo") or "")', 'True',
     'test_unread', ('test_a_joined_string_that_cannot_become_a_label_of_the_root_package_does_not_matter')),
    ('tools/ci/unread.py', 'value not in ("", "/") and', 'value != "" and',
     'test_unread', ('test_a_joined_string_that_cannot_become_a_label_of_the_root_package_does_not_matter')),
    # The path of a local override of a module is not read.
    ('tools/ci/unread.py', '                if where.startswith("rattle/"):', '                if False:',
     'test_unread', 'test_a_local_path_override_reads_the_folder_it_points_to'),
    # A link through `..` after a link is taken for a plain one.
    ('tools/ci/unread.py', '                    self.wild = True\n', '                    pass\n',
     'test_unread', 'test_a_link_through_dot_dot_after_a_link_is_in_doubt'),
    # A name that differs in case is not read.
    ('tools/ci/unread.py', '        low = name.lower()\n        return any(low ==', '        low = name\n        return any(low ==',
     'test_unread', 'test_a_label_with_a_space_or_in_a_capital_is_read'),
    # plan.py forgets that the change edits a file Bazel loads.
    ('tools/ci/plan.py', '    p.tree.config_changed = any(unread.BAZEL_FILE.search(f) for f in files)\n', '',
     'test_plan', 'test_a_new_folder_with_no_build_file_under_rattle_selects_no_bazel_target'),
    # bazel_select.py forgets the same.
    ('tools/ci/bazel_select.py', '    tree.config_changed = any(unread.BAZEL_FILE.search(p) for p in changed)    # see plan.build\n', '',
     'test_bazel_select', 'test_a_change_that_also_edits_a_bzl_file_skips_no_file'),
    # A repository rule that writes a path outside its folder is taken for one that reads only its own files.
    ('tools/ci/unread.py', '            if path in rules and literal.startswith("../"):', '            if False:',
     'test_unread', 'test_a_repository_rule_that_writes_a_path_outside_its_folder_makes_every_file_read'),
    # A folder named as a source is not read.
    ('tools/ci/unread.py', 'low.startswith(s + "/") or ', '',
     'test_unread', 'test_a_folder_named_as_a_source_reads_what_is_in_it'),
    # The words of .bazelrc are not read.
    ('tools/ci/unread.py', '                    names.add(_names(word.replace("%workspace%", "")))', '                    pass',
     'test_unread', 'test_a_word_of_bazelrc_names_what_is_read'),
    # A link that loops is taken for a link that ends.
    ('tools/ci/unread.py', '            steps.add("\\0loop")', '            pass',
     'test_unread', 'test_a_link_that_loops_is_in_doubt'),
    # a night that gives way only above the limit
    (CI + "free_night.py", "return count is not None and count >= limit", "return count is not None and count > limit",
     "test_free_night", ("test_the_night_gives_way_at_the_limit_and_not_below",)),
    # every shard of every night gets the same seeds
    (CI + "free_night.py", "return (day * SHARDS + shard) * STRIDE", "return (day * SHARDS) * STRIDE",
     "test_free_night", "test_each_date_and_shard_has_a_range_of_its_own"),
    # the night's own runs count as a queue
    (CI + "free_night.py", 'if not str(p).endswith(tuple("/" + f for f in own))', "if True",
     "test_free_night", "test_the_nights_own_runs_do_not_count"),
    # a draft is taken for the release
    (CI + "free_night.py", 'done = [r for r in releases if not r.get("draft") and r.get("published_at")]',
     'done = [r for r in releases if r.get("published_at")]', "test_free_night",
     "test_the_newest_published_release_wins_and_a_draft_is_never_taken"),
    # a package that does not match its sum is installed
    (CI + "free_night.py", "    if got != sha256:", "    if False:", "test_free_night", "test_a_package_is_checked_against_its_sum_and_unpacked"),
    # an archive may leave its folder
    (CI + "free_night.py", ' or ".." in name.split("/")', "", "test_free_night", "test_names_that_leave_the_folder_are_refused"),
    # no -O3 build at all
    (CI + "free_night.py", '"--o3-every", str(O3_EVERY)', '"--o3-every", "0"', "test_free_night", ("test_every_fourth_program_is_built_with_o3", "test_the_command_that_the_shard_gives_run_py_is_one_that_run_py_takes")),
    # a shard that compared nothing is green
    (CI + "free_night.py", "    if not compared(result):\n", "    if False:\n", "test_free_night", "test_a_run_that_compared_nothing_is_not_green"),
    # an untrusted chunk hides a difference
    (CI + "free_night.py", "    return 1 if 1 in (a, b) else max(a, b)", "    return max(a, b)", "test_free_night",
     "test_a_difference_stays_red_among_chunks_that_were_only_untrusted"),
    # a program that rustc refused turns the night red every night
    (CI + "free_night.py", "        if status == 2 and compared_in(got) and", "        if False and", "test_free_night",
     "test_a_program_that_rustc_refuses_is_told_and_not_red_but_a_slow_build_is"),
    # the folders are kept in the order of their names as text: seed-10 before seed-2
    (CI + "free_night.py", 'key=lambda p: int(p.name.split("-")[1]))', "key=lambda p: p.name)", "test_free_night",
     "test_a_fault_that_hits_every_program_keeps_only_the_first_few"),
    # the queue is never asked while the shard runs
    (CI + "free_night.py", "        if queue is not None and result[\"chunks\"]", "        if False and result[\"chunks\"]", "test_free_night",
     "test_a_long_queue_stops_the_shard_politely_and_it_is_green"),
    # a difference does not make the night red
    (CI + "free_night.py", 'or kinds["differs"] > 0 or kinds["crashed"] > 0', 'or kinds["crashed"] > 0', "test_free_night",
     ("test_a_difference_is_red_names_its_seeds_and_keeps_no_program", "test_every_level_that_run_py_can_name_is_read_and_counted")),
    # a level that run.py names with a space or with another word than `baseline` is not read: the night counts nothing for it
    (CI + "free_night.py", 'LINE = re.compile(r"^\\s+(\\S.*?)\\s+(same|differs|crashed|refused|slow|generator)\\s+(\\d+)\\s*$", re.M)',
     'LINE = re.compile(r"^\\s+(baseline|-O3)\\s+(\\w+)\\s+(\\d+)\\s*$", re.M)',
     "test_free_night", "test_every_level_that_run_py_can_name_is_read_and_counted"),
    # the kind is the first word after the level, and a level with a space gives the wrong word
    (CI + "free_night.py", 'if key.rsplit(" ", 1)[1] in ("same", "differs"))', 'if key.split()[1] in ("same", "differs"))',
     "test_free_night", "test_every_level_that_run_py_can_name_is_read_and_counted"),
    (CI + "free_night.py", 'kinds[key.rsplit(" ", 1)[1]] += n', "kinds[key.split()[1]] += n",
     "test_free_night", "test_every_level_that_run_py_can_name_is_read_and_counted"),
    (CI + "free_night.py", 'c[key.rsplit(" ", 1)[1]] += n', "c[key.split()[1]] += n",
     "test_free_night", "test_every_level_that_run_py_can_name_is_read_and_counted"),
    # a fourth Windows job
    (".github/workflows/nightly-fuzz.yml", "index: [12, 13, 14]", "index: [12, 13, 14, 15]", "test_free_night",
     "test_it_has_at_most_12_jobs_on_linux_and_3_on_windows_and_one_hour_each"),
    # the queue and release job also starts on a pull request
    (".github/workflows/nightly-fuzz.yml", "    name: the queue and the release\n    if: ${{ github.event_name != 'pull_request' }}\n",
     "    name: the queue and the release\n", "test_free_night", "test_nothing_but_the_selftest_starts_on_a_pull_request_and_it_takes_five_minutes"),
    # --- the nights on free runners: free_night.py, the two workflows, tools/packages
    # the part jobs get a token
    (".github/workflows/nightly-packages.yml", "    timeout-minutes: 120\n    permissions: {}\n",
     "    timeout-minutes: 120\n    permissions:\n      contents: read\n", "test_free_packages",
     "test_foreign_code_runs_only_in_the_part_jobs_and_they_hold_no_permission_no_token_and_no_artifact_of_another_run"),
    # a package that passed is not noticed when it fails
    ("tools/packages/weekly.py", 'if old and old["verdict"] == "ok" and row["verdict"] != "ok"', 'if old and old["verdict"] != "ok" and row["verdict"] != "ok"',
     "test_weekly", ("test_only_a_package_that_passed_and_does_not_now_newly_fails",
                     "test_a_name_with_an_underscore_stays_as_it_is_and_a_hash_failure_says_so")),
    # text of a package can mention somebody
    ("tools/packages/crater.py", '[`<>|\\[\\]()@*~#!]', '[`<>|\\[\\]()*~#!]', "test_weekly",
     "test_text_from_a_package_cannot_make_markup_or_a_mention"),
    # a shard that died is not noticed
    ("tools/packages/weekly.py", 'and e["name"] not in have)', 'and e["name"] in have)', "test_weekly",
     ("test_a_package_without_a_row_is_found", "test_the_command_says_one_when_a_shard_is_missing")),
    # the name of a requirement is used as a path and as an address without a look at it
    ("tools/packages/crater.py", "            if not isinstance(dep, str) or not NAME.fullmatch(dep):", "            if False:", "test_crater",
     "test_a_requirement_that_is_not_a_name_is_unmet_and_nothing_is_asked_or_written_for_it"),
    # --- model_declaration.py: the label of the field and the line that a refusal shows
    # only the label `Model(s):` is read, so a box with `Model:` is taken for one that is not ticked
    (".github/scripts/model_declaration.py", 'Models?(?:\\(s\\))?\\s*\\**\\s*:', 'Model\\(s\\)\\s*\\**\\s*:',
     "test_model_declaration", ("test_a_label_with_a_final_dot_and_no_what_it_did_is_read",
                                         "test_every_form_of_the_label_is_read",
                                         "test_the_three_texts_that_stopped_contributors_pass")),
    # a label in capitals is not read
    (".github/scripts/model_declaration.py", "LABEL = re.compile(r\"^[\\s.:,;-]*\\**\\s*Models?(?:\\(s\\))?\\s*\\**\\s*:\\s*\\**\", re.I)",
     "LABEL = re.compile(r\"^[\\s.:,;-]*\\**\\s*Models?(?:\\(s\\))?\\s*\\**\\s*:\\s*\\**\")",
     "test_model_declaration", "test_every_form_of_the_label_is_read"),
    # the refusal shows an example and not the models of the commits
    (".github/scripts/model_declaration.py", 'named = ", ".join(dict.fromkeys(models)) or EXAMPLE.split(" or ")[0]',
     'named = EXAMPLE.split(" or ")[0]', "test_model_declaration",
     ("test_a_ticked_box_with_no_label_is_refused_and_shows_the_line", "test_the_refusal_shows_the_models_of_the_commits_ready_to_copy")),
    # a declaration that is refused does not come with the line to write
    (".github/scripts/model_declaration.py", '        return [f"PR description: {p}" for p in bad] + [hint(models)]', '        return [f"PR description: {p}" for p in bad]',
     "test_model_declaration", ("test_the_refusal_shows_the_models_of_the_commits_ready_to_copy",
                                         "test_what_is_refused_stays_refused")),
    # the words `and what it did` do not end the text that is read, so what was done can be refused
    ('.github/scripts/model_declaration.py', '    field = re.split(r"\\b(?:and\\s+)?what\\s+it\\s+did\\b", field, maxsplit=1, flags=re.I)[0]\n', '',
     "test_model_declaration", ("test_only_what_stands_before_and_what_it_did_is_read",
                                "test_what_it_did_ends_the_part_that_is_read_with_or_without_and")),
    # the words are found only with an `and` in front
    ('.github/scripts/model_declaration.py', '(?:and\\s+)?what', 'and\\s+what',
     "test_model_declaration", "test_what_it_did_ends_the_part_that_is_read_with_or_without_and"),
    # the words `and what it did` are found in lower case only
    ('.github/scripts/model_declaration.py', 'field, maxsplit=1, flags=re.I)[0]', 'field, maxsplit=1)[0]',
     "test_model_declaration", ("test_only_what_stands_before_and_what_it_did_is_read",
                                "test_what_it_did_ends_the_part_that_is_read_with_or_without_and")),
    # the field takes what the trailer check refuses
    ('.github/scripts/model_declaration.py', '            if problem is None:', '            if True:',
     "test_model_declaration", ("test_a_tool_with_a_version_of_its_own_is_read_as_the_tool",
                                         "test_a_vague_model_is_refused_for_a_tool_in_lower_case_and_beside_a_valid_one",
                                         "test_the_placeholder_of_the_template_is_no_declaration_and_no_problem",
                                         "test_ticked_needs_every_declaration_exact",
                                         "test_what_is_refused_stays_refused")),
    # a vague model for a tool is not refused (`opencode (auto)`)
    ('.github/scripts/model_declaration.py', '            elif known and part.lower() in FAMILY:', '            elif False:',
     "test_model_declaration", ("test_a_vague_model_is_refused_for_a_tool_in_lower_case_and_beside_a_valid_one",
                                         "test_ticked_needs_every_declaration_exact", "test_what_is_refused_stays_refused")),
    # a tool named alone before the words is passed over
    ('.github/scripts/model_declaration.py', '        if words & TOOLS and words <= TOOLS | {"code", "cli"}:', '        if False:',
     "test_model_declaration", "test_a_tool_named_alone_before_the_words_is_refused_and_a_word_in_a_sentence_is_not"),
    # a model with a comma in it, as a trailer may have, is cut at the comma
    ('.github/scripts/model_declaration.py', '[whole] if not declaration_problem(f"{harness} ({whole})") else ', '',
     "test_model_declaration", "test_a_model_in_the_field_is_what_the_trailer_check_takes"),
    # the harness is taken as one word, so `Claude Code (...)` is read as `Code (...)`
    ('.github/scripts/model_declaration.py', '        if not ok or (words and not w[0].isupper()) or len(words) == 3:\n            break\n', '        if not ok or words:\n            break\n',
     "test_model_declaration", ("test_a_list_in_one_parenthesis_passes",
                                         "test_a_model_in_the_field_is_what_the_trailer_check_takes",
                                         "test_a_tool_with_a_version_of_its_own_is_read_as_the_tool",
                                         "test_a_vague_model_is_refused_for_a_tool_in_lower_case_and_beside_a_valid_one",
                                         "test_the_harness_is_the_words_in_front_of_the_parenthesis_and_no_more")),
    # the version of a tool (`Claude Code 2.1 (claude-opus-5-6)`) stays in the harness, and the trailer's model is then refused
    ('.github/scripts/model_declaration.py', '    text = re.sub(r"\\s+v?\\d+(\\.\\d+)*\\s*$", "", text)  # the tool\'s own version (PrivacyOnion)\n', '',
     "test_model_declaration", "test_a_tool_with_a_version_of_its_own_is_read_as_the_tool"),
    # the parts overlap or leave packages out
    ("tools/packages/crater.py", "entries = entries[shard[0]::shard[1]]", "entries = entries[shard[0]:shard[1]]", "test_crater",
     "test_shards_are_every_package_exactly_once"),
    # --- BuildBuddy (tools/ci/remote.py): the run may stand in for the Rattle jobs of GitHub only by a pass that it says itself
    # a "pass" that is not `pass`: any other answer excuses the skipped jobs
    # the client writes results into the action cache
    (CI + "buildbuddy.bazelrc", "build:buildbuddy --noremote_upload_local_results\n", "", "test_remote",
     "test_the_rc_file_for_bazel_holds_no_key_and_no_header"),
    # the nightly run, the check that does not trust BuildBuddy, starts to use it
    (".github/workflows/nightly.yml", "name: nightly\n\non:", "name: nightly\nenv:\n  BUILDBUDDY_API_KEY: ${{ secrets.BUILDBUDDY_API_KEY }}\n\non:",
     "test_workflow_rules", "test_only_ci_yml_and_the_files_of_the_remote_run_name_it"),
    # the nightly run stops running every test and proof
    (".github/workflows/nightly.yml", "--kind proofs --index", "--kind proofs-none --index", "test_workflow_rules",
     "test_the_night_runs_the_shards_of_github_for_every_test_and_proof"),
    (CI + "gate.py", 'and out.get("outcome") == "pass" and', 'and out.get("outcome") != "unavailable" and',
     "test_gate", "test_every_answer_but_pass_leaves_the_skipped_jobs_red"),
    # the result of the run itself is not read
    (CI + "gate.py", 'if not isinstance(info, dict) or info.get("result") != PASSED:', "if not isinstance(info, dict):",
     "test_gate", "test_the_run_itself_must_have_succeeded"),
    # a pass with no count of the targets it ran
    (CI + "gate.py", ' and str(out.get("checked", "")).strip().isdigit()', "",
     "test_gate", "test_a_pass_with_no_count_or_no_outputs_is_not_a_pass"),
    # targets that did not fit a shard are forgotten whether or not the run covered them
    (CI + "gate.py", 'if "rattle-select" in required and not remote_passed(needs):', 'if "rattle-select" in required and False:',
     "test_gate", ("test_a_select_job_that_does_not_say_how_many_were_left_out_is_red", "test_targets_that_did_not_fit_the_shards_make_it_red")),
    # a skipped Rattle job is excused with no run on BuildBuddy at all
    (CI + "gate.py", 'elif job in COVERED and job in required and result == "skipped" and remote_passed(needs):',
     'elif job in COVERED and job in required and result == "skipped":',
     "test_gate", ("test_a_pass_with_no_count_or_no_outputs_is_not_a_pass", "test_a_remote_run_that_is_not_in_the_gates_needs_excuses_nothing",
                   "test_every_answer_but_pass_leaves_the_skipped_jobs_red", "test_skipped_jobs_with_no_remote_run_are_red",
                   "test_the_run_itself_must_have_succeeded")),
    # the GitHub jobs stay away after an answer that is not a pass (so nothing runs and ci-ok is red instead of a fallback)
    (WF, "    name: Rattle tests, shard ${{ matrix.index }} of ${{ matrix.of }}\n    needs: [plan, rattle-select, rattle-compiler, rattle-stamp, rattle-remote]\n    if: ${{ !cancelled() && "
     + "(needs.rattle-remote.result != 'success' || needs.rattle-remote.outputs.outcome != 'pass' || vars.BUILDBUDDY_COMPARE == 'on')" + " && ", "    name: Rattle tests, shard ${{ matrix.index }} of ${{ matrix.of }}\n    needs: [plan, rattle-select, rattle-compiler, rattle-stamp, rattle-remote]\n    if: ${{ !cancelled() && needs.rattle-remote.outputs.outcome == 'failed' && ",
     "test_plan", "test_every_github_job_that_it_stands_in_for_runs_unless_the_run_succeeded_and_said_pass"),
    # the run on BuildBuddy starts for a fork's pull request, or without the switch, or a death of the run stops the jobs below
    (WF, "github.event.pull_request.head.repo.full_name == github.repository && contains(format(',on,{0},', github.event.pull_request.number), format(',{0},', vars.BUILDBUDDY)) && needs.rattle-select",
     "contains(format(',on,{0},', github.event.pull_request.number), format(',{0},', vars.BUILDBUDDY)) && needs.rattle-select", "test_plan", "test_the_buildbuddy_job_runs_only_for_our_own_pull_requests_and_when_the_switch_is_on"),
    (WF, "github.event.pull_request.head.repo.full_name == github.repository && contains(format(',on,{0},', github.event.pull_request.number), format(',{0},', vars.BUILDBUDDY)) && needs.rattle-select",
     "github.event.pull_request.head.repo.full_name == github.repository && needs.rattle-select",
     "test_plan", ("test_the_buildbuddy_job_runs_only_for_our_own_pull_requests_and_when_the_switch_is_on",
                 "test_the_switch_of_the_buildbuddy_job_is_on_for_all_or_one_number_and_nothing_else")),
    (WF, "    continue-on-error: true\n", "", "test_plan", "test_the_buildbuddy_job_runs_only_for_our_own_pull_requests_and_when_the_switch_is_on"),
    # the guards of the one job that reads the key
    (CI + "workflow_rules.py", "    for want in REMOTE_TERMS:", "    for want in ():", "test_workflow_rules",
     ("test_an_or_in_the_condition_undoes_the_guards", "test_each_guard_is_needed",
      "test_guards_under_a_not_or_inside_brackets_are_refused")),
    (CI + "workflow_rules.py", '    if re.search(r"!\\s*\\(", text) or not all(balanced(term) for term in terms):\n        terms = []\n', "",
     "test_workflow_rules", "test_guards_under_a_not_or_inside_brackets_are_refused"),
    # remote.py: a failed target is a pass; the key left in a file is not noticed; two compilers that differ are taken;
    # a command line may open a stream with the key; a selection with errors or in another workspace passes; no key runs on
    (CI + "remote.py", '    if status == 0:\n        return "pass"', '    if status in (0, 3):\n        return "pass"',
     "test_remote", "test_a_failing_target_is_not_a_pass"),
    (CI + "remote.py", '    if status == 0 and WARNED.search(output or ""):', "    if False:", "test_remote",
     "test_exit_zero_after_a_warning_from_the_service_is_not_a_pass"),
    (CI + "remote.py", "        if found:\n", "        if False:\n", "test_remote",
     ("test_java_log_is_removed_and_a_file_that_still_has_the_key_makes_the_run_fail",
      "test_after_a_timeout_the_server_is_stopped_and_the_log_removed_and_searched")),
    (CI + "remote.py", "        if any(a.startswith(f) for f in FORBIDDEN_FLAGS):", "        if False:",
     "test_remote", "test_the_flags_that_write_the_key_into_a_file_are_refused"),
    # a test that reads the whole source tree runs remotely, where it reads a part of it and passes; after a timeout `shutdown`
    # has no time left; a cleanup that nothing confirms is a pass all the same
    (CI + "remote.py", "    if whole:\n", "    if False:\n", "test_remote", "test_a_test_that_reads_the_whole_tree_is_never_run_or_counted_here"),
    (CI + "remote.py", 'CLEANUP_SECONDS if command[-1] == "shutdown" else ', "", "test_remote",
     "test_after_a_timeout_the_server_is_stopped_and_the_log_removed_and_searched"),
    (CI + "remote.py", '            if state["outcome"] == "pass":\n                state["outcome"], state["reason"] = "unavailable"',
     '            if False:\n                state["outcome"], state["reason"] = "unavailable"', "test_remote",
     "test_a_cleanup_that_can_not_be_confirmed_is_not_a_pass"),
    # status 4 from a selection of proof libraries is a failure, or any status 4 is handed to a build
    (CI + "remote.py", "        if status == NO_TESTS and not any(", "        if False and not any(", "test_remote",
     "test_proof_targets_with_no_test_among_them_are_decided_by_a_build"),
    # what the first call printed is thrown away when a build follows it
    (CI + "remote.py", "            text += more\n", "            text = more\n", "test_remote",
     "test_exit_zero_after_a_warning_from_the_service_is_not_a_pass"),
    (CI + "remote.py", ' and not any(s.get("labels") for s in shards.get("tests", []) if s.get("ws") == WORKSPACE):', ":",
     "test_remote", "test_status_four_for_a_selection_with_tests_is_not_a_pass"),
    (CI + "remote.py", '    if shards.get("errors"):', "    if False:", "test_remote", "test_a_selection_with_errors_or_in_other_workspaces_is_skipped_never_passed"),
    (CI + "remote.py", "    if others:\n", "    if False:\n", "test_remote", "test_a_selection_with_errors_or_in_other_workspaces_is_skipped_never_passed"),
    (CI + "remote.py", '    if not key:\n        state["outcome"]', '    if False:\n        state["outcome"]', "test_remote", "test_no_key_is_unavailable_and_runs_nothing"),
    (CI + "remote.py", '    if status in UNAVAILABLE_CODES or REFUSED.search(output or ""):', "    if False:", "test_remote",
     ("test_a_refusal_or_a_limit_is_unavailable_not_failed", "test_skipped_and_unavailable_say_so_in_the_summary_and_that_github_gives_the_answer")),
    # --- the workflow that runs `cargo-rattle prove` from the published package (prove-package.yml) and its script
    # A refusal with another exit status than 101 passes.
    (".github/scripts/prove_package.py", "        if status != 101:\n            problems.append(f\"the exit status is {status}, not 101\")",
     "        if False:\n            problems.append(f\"the exit status is {status}, not 101\")",
     "test_prove_package", ("test_a_refusal_with_another_status_is_a_problem", "test_a_refusal_with_the_wrong_status_fails_the_check")),
    # A refusal that says `Proved` passes.
    (".github/scripts/prove_package.py", "        if proved:\n            problems.append(\"the output says `Proved`\")",
     "        if False:\n            problems.append(\"the output says `Proved`\")",
     "test_prove_package", ("test_a_refusal_that_also_says_proved_is_a_problem", "test_a_refusal_that_says_proved_fails_the_check")),
    # A true package with no `Proved` in its output passes.
    (".github/scripts/prove_package.py", "        if not proved:\n            problems.append(\"the output has no `Proved`\")",
     "        if False:\n            problems.append(\"the output has no `Proved`\")",
     "test_prove_package", "test_a_true_package_with_status_0_and_no_proved_is_a_problem"),
    # A refusal that does not say nothing is proved passes.
    (".github/scripts/prove_package.py", '        if "nothing is proved" not in text:', "        if False:",
     "test_prove_package", "test_a_refusal_that_does_not_say_nothing_is_proved_is_a_problem"),
    # One refusal is taken for the other.
    (".github/scripts/prove_package.py", "        if other in text:", "        if False:",
     "test_prove_package", "test_one_refusal_taken_for_the_other_is_a_problem"),
    # The refusal does not have to name the goal.
    (".github/scripts/prove_package.py", "        if named not in text:", "        if False:",
     "test_prove_package", "test_a_refusal_that_does_not_name_the_goal_is_a_problem"),
    # The download is not compared with the sums.
    (".github/scripts/prove_package.py", "        if value != got:", "        if False:",
     "test_prove_package", ("test_a_download_that_differs_from_SHA256SUMS_is_refused",
                            "test_a_download_that_differs_from_the_digest_of_the_asset_is_refused")),
    # Anything unpacks, whatever its top folder.
    (".github/scripts/prove_package.py", '        if tops != {"rattle-x86_64-linux"}:', "        if False:",
     "test_prove_package", "test_an_archive_with_another_folder_at_the_top_is_refused"),
    # A draft release is taken.
    (".github/scripts/prove_package.py", 'if not r.get("draft") and', "if True and",
     "test_prove_package", "test_the_newest_published_release_with_a_linux_package_is_taken"),
    # The planted hole is always written.
    (".github/scripts/prove_package.py", '            if case == "hole" and args.plant != "hole-closed":', '            if case == "hole":',
     "test_prove_package", "test_each_planted_fault_fails_the_check_and_names_its_package"),
    # A download with no sum to compare against is taken.
    (".github/scripts/prove_package.py", "    if not wanted:\n        fail(", "    if False:\n        fail(",
     "test_prove_package", "test_a_release_that_names_no_sum_is_refused"),
    # A schedule that runs every day.
    (".github/workflows/prove-package.yml", '    - cron: "17 3 * * 0"\n', '    - cron: "17 3 * * *"\n',
     "test_prove_package_workflow", "test_it_runs_by_hand_and_once_a_week_and_for_nothing_else"),
    # The planted faults are not run on Linux.
    (".github/workflows/prove-package.yml", ' --plant "$plant" >', " >",
     "test_prove_package_workflow", "test_it_runs_the_real_check_and_then_each_planted_fault"),
    # A job gets a permission beyond reading the repository.
    (".github/workflows/prove-package.yml", "    permissions:\n      contents: read\n", "    permissions:\n      contents: read\n      actions: read\n",
     "test_prove_package_workflow", "test_it_starts_with_no_permission_and_each_job_reads_the_repository_only"),
    # --- the test of the Windows package: a step that was not tried is a failure of nothing and is said on the last line
    ("rattle/tests/windows/build/build_check.ps1", "return 'SKIP: needs -Other DIR", "return 'needs -Other DIR",
     "test_windows_package_workflow", "test_a_step_that_was_not_tried_is_said_on_the_last_line_and_never_fails_the_weekly_run"),
    (".github/scripts/windows_package_test.ps1", 'but not tried: $(', 'and: $(',
     "test_windows_package_workflow", "test_a_step_that_was_not_tried_is_said_on_the_last_line_and_never_fails_the_weekly_run"),
    # --- stack/cargo-rattle: what a verdict says, and the programs that are started by their full path
    ("stack/cargo-rattle/cargo-rattle", 'subprocess.run([system_program("taskkill.exe"), "/PID", str(proc.pid), "/T", "/F"], capture_output=True)',
     'subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)',
     'test_windows_programs', 'test_both_places_that_end_a_tree_use_it'),
    ("stack/cargo-rattle/cargo-rattle", '        kit = Kit.load(compiler, sealed=quick)\n    except SystemExit as e:  # die() has the reason', '        kit = Kit.load(compiler)\n    except SystemExit as e:  # die() has the reason',
     'test_prove_floor', 'test_doctor_reads_every_file_and_does_not_trust_the_seal'),
    ("stack/cargo-rattle/cargo-rattle", 'proof = {"state": "proved", "functions": held, "up_to": summary["proved-up-to"]}', 'proof = {"state": "proved", "functions": held}',
     'test_check_watch', 'test_a_count_that_has_functions_up_to_assumptions_says_so'),
    ("stack/cargo-rattle/cargo-rattle", '_prove_json_end(job, wants_json, "proved", 0, assumed=job.assumed, may_lack', '_prove_json_end(job, wants_json, "proved", 0, may_lack',
     'test_prove_json', 'test_a_proof_of_a_program_with_foreign_functions_says_that_it_rests_on_them'),
    ("stack/cargo-rattle/cargo-rattle", '        if os.path.isfile(candidate):  # not `candidate.is_file()`', '        if candidate.is_file():  # not `candidate.is_file()`',
     'test_which_unreadable', 'test_a_folder_that_cannot_be_searched_is_passed_over'),
    ("stack/cargo-rattle/cargo-rattle", '            refuse_foreign_target(doomed, "cargo rattle clean")', '            pass',
     'test_delete_only_ours', ('test_a_debug_folder_of_the_person_without_our_sign_is_not_deleted', 'test_clean_of_a_named_folder_with_a_file_of_the_person_deletes_nothing',
                               'test_folders_of_those_names_with_anything_else_in_them_stay')),
    ("stack/cargo-rattle/cargo-rattle", '            refuse_foreign_target(doomed.parent, "cargo rattle clean --release", only="release")', '            pass',
     'test_delete_only_ours', ('test_clean_release_of_a_named_folder_with_a_release_folder_of_the_person_deletes_nothing', 'test_a_release_folder_that_cargo_made_is_not_deleted')),
    ("stack/cargo-rattle/cargo-rattle", '            refuse_foreign_folder(self.out, _PROVE_FOLDER_NAMES, _TARGET_SIGNS["prove"], "cargo rattle prove")', '            pass',
     'test_delete_only_ours', ('test_prove_with_a_prove_folder_of_the_person_deletes_nothing', 'test_a_refused_prove_deletes_nothing_from_a_bin_folder_of_the_person_either')),
    # a `prove` that was refused deletes `prove/bin` of the person on its way out
    ("stack/cargo-rattle/cargo-rattle", '        if getattr(self.args, "target_dir", None) and not self.out.is_symlink():', '        self.owns_out = True\n        if getattr(self.args, "target_dir", None) and not self.out.is_symlink():',
     'test_delete_only_ours', 'test_a_refused_prove_deletes_nothing_from_a_bin_folder_of_the_person_either'),
    # a folder `prove` with only a `bin` in it is taken for ours
    ("stack/cargo-rattle/cargo-rattle", ' or not any(sign in names for sign in signs)', '',
     'test_delete_only_ours', 'test_a_refused_prove_deletes_nothing_from_a_bin_folder_of_the_person_either'),
    # `clean` does not know the packages that a build unpacked and the copies of `try`, or takes everything beside them too
    ("stack/cargo-rattle/cargo-rattle", '        elif name in _TARGET_NAMES and os.path.isdir(path):', '        elif False:',
     'test_delete_only_ours', 'test_clean_takes_the_packages_and_the_copies_that_cargo_rattle_put_there'),
    ("stack/cargo-rattle/cargo-rattle", 'all(_TARGET_NAMES[name].fullmatch(entry) for entry in os.listdir(path))', 'True',
     'test_delete_only_ours', 'test_folders_of_those_names_with_anything_else_in_them_stay'),
    # a folder that Cargo built in is taken for ours
    ("stack/cargo-rattle/cargo-rattle", ' and ".cargo-lock" not in inside)', ')',
     'test_delete_only_ours', 'test_a_release_folder_that_cargo_made_is_not_deleted'),
    # a shared object that was there already says nothing of what it does not promise
    ("stack/cargo-rattle/cargo-rattle", '            self.shared_note(final)\n            return True\n', '            return True\n',
     'test_shared', 'test_a_second_build_says_again_what_the_shared_object_does_not_promise'),
    # a pattern in a Cargo workspace's `members` that this Python can't search for ends `try` with a traceback
    ("stack/cargo-rattle/cargo-rattle", '            except (ValueError, NotImplementedError):  # `a**`, `C:/x`', '            except ZeroDivisionError:  # `a**`, `C:/x`',
     'test_try', 'test_a_pattern_that_python_refuses_is_passed_over'),
    ("stack/cargo-rattle/cargo-rattle", '            ours = not inside or (any(sign in inside for sign in _TARGET_SIGNS[name]) and ".cargo-lock" not in inside)', '            ours = True',
     'test_delete_only_ours', ('test_a_debug_folder_of_the_person_without_our_sign_is_not_deleted', 'test_clean_release_of_a_named_folder_with_a_release_folder_of_the_person_deletes_nothing',
                               'test_a_release_folder_that_cargo_made_is_not_deleted')),
    # shards that all ended well and left no result make a green night
    (CI + "free_night.py", ', red or "skipped" not in results', ', red', "test_free_night", "test_no_shard_without_a_reason_is_red"),
    # the rows of the twenty parts land on one file, and one part is all that the week reads
    (".github/workflows/nightly-packages.yml", 'path: ${{ runner.temp }}/rows-${{ matrix.index }}.jsonl\n', 'path: ${{ runner.temp }}/rows.jsonl\n',
     "test_free_packages", "test_the_rows_of_every_part_reach_the_report_under_a_name_of_their_own"),
    # a part with no package asks tar for an empty archive, which it refuses
    ("tools/packages/crater.py", "    if not entries:", "    if False:",
     "test_crater", "test_a_part_with_no_package_starts_no_container_and_leaves_an_empty_file"),
    # --- the launcher makes everything below it ignore Ctrl+C, as a null handler does
    ("stack/cargo-rattle/windows/launcher.rs", "SetConsoleCtrlHandler(Some(stay), 1);", "SetConsoleCtrlHandler(None, 1);",
     "test_windows_ctrl_c", "test_the_launcher_never_asks_windows_to_ignore_ctrl_c"),
    # --- every reparse point is a link: a project under OneDrive refuses its own target
    ("stack/cargo-rattle/cargo-rattle", "stat.FILE_ATTRIBUTE_REPARSE_POINT and info.st_reparse_tag & 0x20000000)", "stat.FILE_ATTRIBUTE_REPARSE_POINT)",
     "test_reparse_points", "test_a_junction_leads_elsewhere_and_what_onedrive_keeps_does_not"),
    # --- a library that no proved program uses is called proved with no more words, when a program is beside it
    ("stack/cargo-rattle/cargo-rattle", "        self.alone = [name for name in order if name not in used]\n", "        self.alone = [name for name in order if not programs]\n",
     "test_prove_alone", ("test_a_library_beside_a_proved_program_that_does_not_use_it_is_named", "test_the_last_line_of_the_json_names_them",
                          "test_the_last_line_keeps_the_three_kinds_of_less_apart")),
    # --- prove waits for ever for the reader of a pipe that lies in the place of its lock file
    ("stack/cargo-rattle/cargo-rattle", "os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)", "os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)",
     "test_prove_lock_pipe", "test_prove_does_not_wait_for_a_pipe_in_the_place_of_its_lock"),
    # --- the toolchain that a project names becomes the default of every other
    ("stack/cargo-rattle/cargo-rattle", "args.force, may_be_default=args.name is not None)", "args.force)",
     "test_toolchain", "test_it_is_used_in_the_project_and_is_no_default"),
    # --- a server that sends a byte now and then holds the command for ever
    ("stack/cargo-rattle/cargo-rattle", "    asking.join(_ANSWER_SECONDS)", "    asking.join()",
     "test_download_limits", "test_a_head_that_comes_byte_by_byte_is_given_up"),
    ("stack/cargo-rattle/cargo-rattle", "            if size < _SLOW_BYTES:", "            if False:",
     "test_download_limits", ("test_a_body_that_comes_byte_by_byte_is_given_up", "test_a_package_is_fetched_with_the_same_limits")),
    # --- the note on ignored files is lost, or the folder's own settings choose a program that Git starts
    ("stack/cargo-rattle/cargo-rattle", "    if hidden:  # a file with a password", "    if False:  # a file with a password",
     "test_pack_ignored", ("test_the_note_names_the_files_that_git_ignores_and_only_them", "test_no_program_that_the_folder_s_settings_name_is_started")),
    ("stack/cargo-rattle/cargo-rattle", '"-c", "core.fsmonitor=false", ', "",
     "test_pack_ignored", "test_no_program_that_the_folder_s_settings_name_is_started"),
    ("stack/cargo-rattle/cargo-rattle", ', "GIT_ALLOW_PROTOCOL": "none"}', "}",
     "test_pack_ignored", "test_git_fetches_nothing_that_is_missing_in_the_folder"),
    # --- a Rattle.json that PowerShell wrote is not readable
    ("stack/cargo-rattle/cargo-rattle", 'raw.decode("utf-8-sig")', 'raw.decode("utf-8")',
     "test_text_encodings", "test_a_manifest_that_powershell_wrote_is_read"),
    # --- a file of an unpacked package is read without a look at what it is and how long
    ("stack/cargo-rattle/cargo-rattle", "all(read_regular(p, len(want[k])) == want[k] for k, p in have.items())", "all(not p.is_symlink() and p.read_bytes() == want[k] for k, p in have.items())",
     "test_unpacked_package", ("test_a_pipe_in_the_place_of_a_file_does_not_stop_the_build", "test_a_file_is_read_no_further_than_the_one_of_the_archive_is_long")),
    # --- the search for doc tests goes round a circle of module lines for ever
    ("stack/cargo-rattle/cargo-rattle", "        if real in seen:\n            continue\n        seen.add(real)\n", "        seen.add(real)\n",
     "test_doc_tests", "test_a_module_line_that_leads_back_to_a_file_does_not_read_it_again"),
    # --- a header in a tar decides how much is read into memory
    ("stack/cargo-rattle/cargo-rattle", "tarfile.open(archive, \"r:*\", tarinfo=_tar_entry())", "tarfile.open(archive, \"r:*\")",
     "test_toolchain_headers", "test_a_header_of_two_mebibytes"),
    # --- a manifest that is no plain file or has no end is read all the same; JSON that nests too deeply ends in a traceback
    ("stack/cargo-rattle/cargo-rattle", "    if stat.S_ISREG(os.stat(path).st_mode):\n        with open(path, \"rb\") as f:\n            data = f.read(MOST_MANIFEST + 1)", "    if True:\n        with open(path, \"rb\") as f:\n            data = f.read(MOST_MANIFEST + 1)",
     "test_manifest_reading", ("test_a_pipe_in_place_of_a_manifest_is_not_read", "test_a_pipe_in_place_of_a_dependencys_manifest_is_a_problem_of_that_package", "test_proof_status_does_not_wait_for_a_pipe")),
    ("stack/cargo-rattle/cargo-rattle", "        if len(data) <= MOST_MANIFEST:\n            return data", "        return data",
     "test_manifest_reading", "test_a_manifest_over_the_limit_is_not_read"),
    ("stack/cargo-rattle/cargo-rattle", "    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:", "    except (urllib.error.URLError, OSError, ValueError) as error:",
     "test_broken_input", "test_a_server_that_breaks_off_or_does_not_speak_http"),
    # one odd record of the index ends the whole weekly fetch
    ("tools/packages/crater.py", "        if wrong:\n", "        if False:\n",
     "test_crater", "test_an_odd_record_costs_one_package_and_not_the_run"),
    # the words of a package reach the public summary as they are
    ("tools/packages/crater.py", '(len(v), clean(k), ', '(len(v), k, ',
     "test_crater", "test_the_words_of_a_package_make_no_markup_in_the_report"),
    ("tools/packages/crater.py", '(clean(cx), clean(cy))', '(cx, cy)',
     "test_crater", "test_the_words_of_a_package_make_no_markup_in_the_report"),
    # a run of a pull request, or one by hand with a few names, becomes the baseline of the week
    (".github/workflows/nightly-packages.yml", "--event schedule ", "",
     "test_free_packages", "test_the_week_compares_with_the_last_run_and_keeps_numbers_only_of_a_whole_run"),
    # tee hides what the sum of the night answers
    (".github/workflows/nightly-fuzz.yml", "        shell: bash    # with pipefail", "        # with pipefail",
     "test_free_night", "test_a_command_whose_answer_goes_through_a_pipe_runs_with_pipefail"),
    # the summary of a night names the seeds of a difference
    ("tools/ci/free_night.py", "seeds {r['first_seed']} to {int(r['first_seed']) + r['seeds'] - 1}\" for r in rows", "seeds\" for r in rows",
     "test_free_night", "test_a_difference_is_red_names_its_seeds_and_keeps_no_program"),
    # the program of a difference stays on the runner
    (".github/workflows/nightly-fuzz.yml", "        if-no-files-found: ignore\n\n  # The summary of the night",
     "        if-no-files-found: ignore\n      - uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2\n        with:\n          name: fuzz-found-${{ matrix.index }}\n          path: ${{ runner.temp }}/out/found\n\n  # The summary of the night",
     "test_free_night", "test_no_program_of_a_difference_leaves_the_runner"),
    ("stack/cargo-rattle/cargo-rattle", "self.exe, self.std = Path(os.path.abspath(exe)), Path(os.path.abspath(std))", "self.exe, self.std = Path(exe), Path(std)",
     'test_compiler_path', ('test_a_relative_compiler_option_is_the_file_that_was_named', 'test_a_relative_rattle_compiler_is_the_file_that_was_named', 'test_a_relative_rattle_std_is_the_folder_that_was_named')),
    # --- a proof keeps the target folder until its record is written: the lock is the file that has the name, it is looked at again, and `clean` waits for it
    ("stack/cargo-rattle/cargo-rattle", "        return (there.st_ino, there.st_dev) == (held.st_ino, held.st_dev)\n", "        return True\n",
     "test_prove_two_runs", ("test_a_run_that_lost_its_folder_to_another_says_no", "test_a_second_run_is_refused_also_once_the_lock_file_is_gone",
      "test_another_project_at_the_same_path_is_not_kept_out", "test_the_first_run_never_says_proved_over_the_program_of_another_text",
      "test_without_a_second_lock_other_numbers_end_the_run_with_a_sentence_that_names_the_way_out")),
    ("stack/cargo-rattle/cargo-rattle", "            if self.holds_lock():\n                return\n", "            if True:\n                return\n",
     "test_prove_two_runs", ("test_a_file_that_loses_its_name_before_it_is_locked_is_replaced_by_one_that_is_locked", "test_a_name_that_is_taken_every_time_ends_the_run_with_a_sentence",
      "test_a_file_system_with_other_numbers_for_the_name_rests_on_the_second_lock", "test_a_run_that_rests_on_the_second_lock_keeps_another_run_out",
      "test_without_a_second_lock_other_numbers_end_the_run_with_a_sentence_that_names_the_way_out")),
    ("stack/cargo-rattle/cargo-rattle", "        self.check_lock()  # the last look: all that the record says was read before it\n", "",
     "test_prove_two_runs", "test_a_run_whose_lock_was_removed_says_no_even_if_it_is_alone"),
    ("stack/cargo-rattle/cargo-rattle", "    if not all(map(_lock_alone, held)):\n", "    if False:\n",
     "test_prove_two_runs", ("test_clean_takes_no_folder_from_a_proof", "test_a_run_that_rests_on_the_second_lock_keeps_another_run_out")),
    ("stack/cargo-rattle/cargo-rattle", "        self.check_own()\n", "        pass\n",
     "test_prove_two_runs", ("test_a_run_whose_lock_was_removed_says_no_even_if_it_is_alone", "test_a_run_whose_theorem_an_older_one_has_written_over_says_no",
      "test_a_run_with_a_file_of_an_older_one_in_its_folder_says_no")),
    ("stack/cargo-rattle/cargo-rattle", '        if self.holds_lock():\n            shutil.rmtree(self.out / "bin"', '        if True:\n            shutil.rmtree(self.out / "bin"',
     "test_prove_two_runs", "test_a_run_that_lost_its_folder_to_another_says_no"),
    ("stack/cargo-rattle/cargo-rattle", "                if not _lock_alone(self.outer_lock):\n                    raise BlockingIOError\n", "                if False:\n                    raise BlockingIOError\n",
     "test_prove_two_runs", ("test_a_home_whose_file_system_has_no_locks_keeps_nobody_from_proving", "test_a_second_run_is_refused_also_once_the_lock_file_is_gone",
      "test_clean_takes_no_folder_from_a_proof")),
    # --- where the numbers of a file name are not those of the open file, the run rests on the second lock, and without one it says how to go on
    ("stack/cargo-rattle/cargo-rattle", "                self.names_unreliable = True\n                return\n", "                return\n",
     "test_prove_two_runs", ("test_a_file_system_with_other_numbers_for_the_name_rests_on_the_second_lock", "test_a_run_that_rests_on_the_second_lock_keeps_another_run_out")),
    ("stack/cargo-rattle/cargo-rattle", "        if self.lock is None or self.names_unreliable:\n", "        if self.lock is None:\n",
     "test_prove_two_runs", ("test_a_file_system_with_other_numbers_for_the_name_rests_on_the_second_lock", "test_a_run_that_rests_on_the_second_lock_keeps_another_run_out")),
    ("stack/cargo-rattle/cargo-rattle", "            if self.outer_lock is not None and tries == _LOCK_TRIES:\n", "            if tries == _LOCK_TRIES:\n",
     "test_prove_two_runs", ("test_a_name_that_is_taken_every_time_ends_the_run_with_a_sentence", "test_without_a_second_lock_other_numbers_end_the_run_with_a_sentence_that_names_the_way_out")),
    ("stack/cargo-rattle/cargo-rattle", 'or name a folder on a local disk with --target-dir" % (self.target', 'or name a folder on a local disk" % (self.target',
     "test_prove_two_runs", ("test_a_name_that_is_taken_every_time_ends_the_run_with_a_sentence", "test_without_a_second_lock_other_numbers_end_the_run_with_a_sentence_that_names_the_way_out")),
    # --- `prove` gives a crate the crates that `build` gives it: the crates of its kind first, then its deps, each once
    ('stack/cargo-rattle/cargo-rattle', 'for name in (at, place):', 'for name in (at,):', 'test_project_links', ('test_folders_of_links_that_change_places_give_another_hash', 'test_folders_that_link_to_each_other_are_walked_once', 'test_links_that_change_places_give_another_hash')),
    ('stack/cargo-rattle/cargo-rattle', 'while at.as_posix() not in told:', 'while at.as_posix() != ".":', 'test_project_links', 'test_a_deep_folder_is_looked_at_once'),
    ('.github/scripts/contracts.py', 'CLAUSES = ORDERED + ("canceled", "panics_only_if", "spec", "total_if")', 'CLAUSES = ORDERED', 'test_contracts', ('test_a_clause_under_another_name_is_a_row', 'test_a_weakening_in_each_form_is_risky')),
    ('.github/scripts/contracts.py', 'return toks[i][0] in CLAUSES and (after in ("{", "*") or is_word(after[:1] or " "))', 'return toks[i][0] in CLAUSES', 'test_contracts', 'test_the_words_of_clauses_in_other_places_say_nothing'),
    ('.github/scripts/contracts.py', 'marks = result.items.setdefault("scope " + qualified("the whole file"), {})', 'marks = pending', 'test_contracts', ('test_a_mark_or_a_ghost_does_not_leave_with_its_file', 'test_a_weakening_in_each_form_is_risky')),
    ('.github/scripts/contracts.py', '        if o and n and o[0] != n[0]:\n            before, after = first_difference(list(o[0]), list(n[0]))', '        if False:\n            before, after = first_difference(list(o[0]), list(n[0]))', 'test_contracts', ('test_a_ghost_with_a_plain_value_is_compared_as_a_note', 'test_a_weakening_in_each_form_is_risky')),
    ('.github/scripts/contracts.py', '        elif o and not n and (key[1], o[0]) not in moved_ghosts:', '        elif False:', 'test_contracts', ('test_a_mark_or_a_ghost_does_not_leave_with_its_file', 'test_a_weakening_in_each_form_is_risky')),
    ('.github/scripts/contracts.py', '                self.links.append(path)  #', '                pass  #', 'test_contracts', 'test_a_symbolic_link_is_not_read'),
    ('.github/scripts/contracts.py', '                if hits or row.path.endswith(READ_SPECS):', '                if hits:', 'test_contracts', 'test_what_the_compiler_itself_reads_needs_no_citation'),
    ('.github/scripts/contracts.py', '        if any(sum(1 for a, c in group if c is it) >= MAX_ATOMS', '        if False and any(sum(1 for a, c in group if c is it) >= MAX_ATOMS', 'test_contracts', 'test_a_weakening_in_each_form_is_risky'),
    ('.github/scripts/contracts.py', '        if kind.rstrip("*") not in ORDERED and len(rows) == first and len(olds)', '        if False and kind.rstrip("*") not in ORDERED and len(rows) == first and len(olds)', 'test_contracts', 'test_a_clause_under_another_name_is_a_row'),
    ('.github/scripts/contracts.py', 'elif key[1].startswith("scope ") and set(fn.marks) & STRONG_MARKS:', 'elif False:', 'test_contracts', 'test_a_mark_or_a_ghost_does_not_leave_with_its_file'),
    ('.github/scripts/contracts.py', '            while j < n and (starts_clause(toks, j) or other_clause(toks, j)):\n                kind = toks[j][0]', '            while j < n and toks[j][0] in ORDERED:\n                kind = toks[j][0]', 'test_contracts', ('test_a_clause_under_another_name_is_a_row', 'test_a_weakening_in_each_form_is_risky',
      'test_a_ghost_clause_first_in_the_list', 'test_the_clauses_after_a_ghost_or_a_for_clause_are_read')),
    ('.github/scripts/contracts.py', '                    elif toks[m][0] == ">" and toks[m - 1][0] not in ("-", "="):', '                    elif toks[m][0] == ">":', 'test_contracts', 'test_a_weakening_in_each_form_is_risky'),
    ('.github/scripts/contracts.py', '            elif k < n and toks[k][0] == "=":  # `ghost x = value;`', '            elif False:  # `ghost x = value;`', 'test_contracts', 'test_a_ghost_with_a_plain_value_is_compared_as_a_note'),
    ('.github/scripts/contracts.py', '        if movable[(name, toks)] > 0:\n            movable[(name, toks)] -= 1\n            continue', '        if any(n == name for (n, _) in movable):\n            continue', 'test_contracts', ('test_a_moved_axiom_shows_nothing_unless_it_says_something_else', 'test_an_allowed_axiom_with_another_statement_is_a_new_axiom', 'test_an_axiom_named_as_one_of_another_crate_is_added')),
    ('.github/scripts/contracts.py', '        kind = "axiom changed" if before else "axiom added"', '        kind = "axiom added"', 'test_contracts', 'test_an_allowed_axiom_with_another_statement_is_a_new_axiom'),
    ("stack/cargo-rattle/cargo-rattle", '        names = first + [d for d in crate.deps if d not in first]', '        names = ["core"] + [d for d in crate.deps if d != "core"]',
     "test_prove_neighbors test_prove", ("test_a_crate_that_names_a_crate_of_the_kit_beyond_them_sees_it_after_them", "test_a_crate_that_names_them_sees_each_once_and_in_the_same_order", "test_a_library_sees_alloc_and_a_program_does_not_name_it", "test_a_library_that_names_only_core_sees_core_std_and_alloc_as_in_a_build", "test_a_program_sees_core_and_std_and_what_it_names", "test_the_theorems_and_the_contracts_get_the_codegen_interfaces_of_the_kit_and_of_the_package", "test_the_two_give_the_same_crates_for_every_kind_and_for_deps_that_name_none_some_or_all_of_them")),
    ("stack/cargo-rattle/cargo-rattle", '        first = ["core"] + [c for c in reversed(self.kit.library) if c in usual and c != "core"]', '        first = ["core"] + [c for c in reversed(self.kit.library) if c in _STD_PROGRAM and c != "core"]',
     "test_prove_neighbors test_prove", ("test_a_crate_that_names_a_crate_of_the_kit_beyond_them_sees_it_after_them", "test_a_library_sees_alloc_and_a_program_does_not_name_it", "test_a_library_that_names_only_core_sees_core_std_and_alloc_as_in_a_build", "test_the_theorems_and_the_contracts_get_the_codegen_interfaces_of_the_kit_and_of_the_package", "test_the_two_give_the_same_crates_for_every_kind_and_for_deps_that_name_none_some_or_all_of_them")),
    ("stack/cargo-rattle/cargo-rattle", '        first = ["core"] + [c for c in reversed(self.kit.library) if c in usual and c != "core"]', '        first = ["core"] + [c for c in reversed(self.kit.library) if c in _STD_NEEDED and c != "core"]',
     "test_prove_neighbors test_prove", ("test_a_crate_that_names_them_sees_each_once_and_in_the_same_order", "test_a_library_sees_alloc_and_a_program_does_not_name_it", "test_a_program_gets_them_in_both_of_its_theorems_and_in_its_bodies", "test_a_program_sees_core_and_std_and_what_it_names", "test_the_two_give_the_same_crates_for_every_kind_and_for_deps_that_name_none_some_or_all_of_them")),
    ("stack/cargo-rattle/cargo-rattle", '        names = first + [d for d in crate.deps if d not in first]', '        names = [d for d in crate.deps if d not in first] + first',
     "test_prove_neighbors test_prove", ("test_a_crate_that_names_a_crate_of_the_kit_beyond_them_sees_it_after_them", "test_a_crate_that_names_them_sees_each_once_and_in_the_same_order", "test_a_program_sees_core_and_std_and_what_it_names", "test_the_theorems_and_the_contracts_get_the_codegen_interfaces_of_the_kit_and_of_the_package")),
    ("stack/cargo-rattle/cargo-rattle", '        names = first + [d for d in crate.deps if d not in first]', '        names = first + list(crate.deps)',
     "test_prove_neighbors test_prove", ("test_a_crate_that_names_them_sees_each_once_and_in_the_same_order", "test_a_library_that_names_only_core_sees_core_std_and_alloc_as_in_a_build", "test_a_program_gets_them_in_both_of_its_theorems_and_in_its_bodies", "test_the_theorems_and_the_contracts_get_the_codegen_interfaces_of_the_kit_and_of_the_package", "test_the_two_give_the_same_crates_for_every_kind_and_for_deps_that_name_none_some_or_all_of_them")),
    ("stack/cargo-rattle/cargo-rattle", '        wanted = list(self.libraries()) if self.compiler.windows else list(usual)', '        wanted = list(self.libraries()) if self.compiler.windows else list(usual) + ["heap"]',
     "test_prove_neighbors test_prove", ("test_the_two_give_the_same_crates_for_every_kind_and_for_deps_that_name_none_some_or_all_of_them")),
    ("stack/cargo-rattle/cargo-rattle", '        names = first + [d for d in crate.deps if d not in first]', '        names = first + ["heap"] + [d for d in crate.deps if d not in first]',
     "test_prove_neighbors test_prove", ("test_a_crate_that_names_a_crate_of_the_kit_beyond_them_sees_it_after_them", "test_a_crate_that_names_them_sees_each_once_and_in_the_same_order", "test_a_library_sees_alloc_and_a_program_does_not_name_it", "test_a_library_that_names_only_core_sees_core_std_and_alloc_as_in_a_build", "test_a_program_gets_them_in_both_of_its_theorems_and_in_its_bodies", "test_a_program_sees_core_and_std_and_what_it_names", "test_the_theorems_and_the_contracts_get_the_codegen_interfaces_of_the_kit_and_of_the_package", "test_the_two_give_the_same_crates_for_every_kind_and_for_deps_that_name_none_some_or_all_of_them")),
    ("stack/cargo-rattle/cargo-rattle", '        first = ["core"] + [c for c in reversed(self.kit.library) if c in usual and c != "core"]', '        first = ["core"] + [c for c in self.kit.library if c in usual and c != "core"]',
     "test_prove_neighbors test_prove", ("test_a_crate_that_names_a_crate_of_the_kit_beyond_them_sees_it_after_them", "test_a_crate_that_names_another_gets_its_contracts_and_comes_after_it", "test_a_crate_that_names_them_sees_each_once_and_in_the_same_order", "test_a_library_runs_the_steps_of_the_rules_in_order", "test_a_library_that_names_only_core_sees_core_std_and_alloc_as_in_a_build", "test_the_theorems_and_the_contracts_get_the_codegen_interfaces_of_the_kit_and_of_the_package")),
    # --- the key of a build holds what the compiler is (its sums and its version line), not only its path, size and time
    ("stack/cargo-rattle/cargo-rattle", '        parts.append("version %s" % facts["version"])\n', '        pass\n',
     'test_compiler_identity', ('test_a_compiler_that_tells_another_version_or_commit_builds_again',)),
    ("stack/cargo-rattle/cargo-rattle", '        parts.append("sha256 %s %s" % (facts["exe"], facts["std"]))\n', '        parts.append("sha256 %s %s" % ("", facts["std"]))\n',
     'test_compiler_identity', ('test_a_compiler_of_the_same_path_size_and_time_but_other_bytes_builds_again',)),
    ("stack/cargo-rattle/cargo-rattle", '        parts.append("sha256 %s %s" % (facts["exe"], facts["std"]))\n', '        parts.append("sha256 %s %s" % (facts["exe"], ""))\n',
     'test_compiler_identity', ('test_a_library_of_the_same_path_size_and_time_but_other_bytes_builds_again',)),
    ("stack/cargo-rattle/cargo-rattle", '        if key[3] == 0 or max(key[1:3]) >= time.time_ns() - _COMPILER_FACTS_AGE_NS:\n', '        if key[3] == 0:\n',
     'test_compiler_identity', ('test_a_compiler_that_tells_another_version_or_commit_builds_again', 'test_a_young_compiler_is_not_kept')),
    ("stack/cargo-rattle/cargo-rattle", 'and data["keys"] == keys\n', 'and True\n',
     'test_compiler_identity', ('test_the_sums_are_kept_for_an_old_compiler_and_read_anew_when_it_changes',)),
    ("stack/cargo-rattle/cargo-rattle", '    facts = {"version": _compiler_version(exe)}\n', '    facts = {"version": ""}\n',
     'test_compiler_identity', ('test_a_compiler_that_tells_another_version_or_commit_builds_again',)),
    # --- contracts.py: a line of a spec is filed under the definition that it is part of
    (".github/scripts/contracts.py", 'words[0] != "unfolding" or current is None', "True",
     "test_contracts", "test_an_unfolding_line_starts_no_definition"),
    (".github/scripts/contracts.py", 'return words[-1] == "mutual" and all(w in MODIFIERS or w == "pattern" for w in words[:-1])', 'return words == ["mutual"]',
     "test_contracts", ("test_a_marked_mutual_block_is_a_block_too", "test_no_line_of_a_block_without_a_known_definition_is_lost")),
    (".github/scripts/contracts.py", '            block["lines"].extend(words)  # the block\'s own `unfolding` line\n', '            current and items[current][1].extend(words)\n',
     "test_contracts", ("test_the_lines_of_a_mutual_block_are_its_definitions_not_the_one_before", "test_no_line_of_a_block_without_a_known_definition_is_lost")),
    (".github/scripts/contracts.py", "            if depth <= 0:\n", "            if True:\n",
     "test_contracts", "test_level_names_written_in_several_words"),
    (".github/scripts/contracts.py", '        if block and not block["members"]:  #', '        if block and not block["members"] and current is not None:  #',
     "test_contracts", "test_no_line_of_a_block_without_a_known_definition_is_lost"),
    (".github/scripts/contracts.py", " and header_goes_on(items[current][1], words):\n", " and False:\n",
     "test_contracts", "test_the_definitions_under_a_mod_header_of_several_lines"),
    (".github/scripts/contracts.py", 'return words[k + 1 : k + 2] in (["abbrev"], ["unfoldable"], ["pub"])', "return False",
     "test_contracts", "test_a_pattern_needs_no_pub"),
    (".github/scripts/contracts.py", '    if words[k] in ("ruleset", "instances"):', '    if words[k] in ():',
     "test_contracts", "test_a_set_of_lemmas_is_an_item_of_its_name"),
    (".github/scripts/contracts.py", "    if starts_signature(words[k:]):\n", "    if False:\n",
     "test_contracts", "test_a_definition_named_like_a_mark"),
    (".github/scripts/contracts.py", " or starts_signature(words)\n", "\n",
     "test_contracts", ("test_a_definition_with_no_keyword_is_an_item", "test_a_marked_mutual_block_is_a_block_too", "test_level_names_written_in_several_words",
                        "test_the_definitions_under_a_mod_header_of_several_lines", "test_the_lines_of_a_mutual_block_are_its_definitions_not_the_one_before",
                        "test_no_line_of_a_block_without_a_known_definition_is_lost")),
    # --- contracts.py: the clauses after `ghost NAME: {..}` and `for ".." {..}` are read
    (".github/scripts/contracts.py", "while j < n and (starts_clause(toks, j) or other_clause(toks, j)):", "while j < n and starts_clause(toks, j):",
     "test_contracts", ("test_the_clauses_after_a_ghost_or_a_for_clause_are_read", "test_a_ghost_clause_first_in_the_list")),
    # --- step_cache.sh goes on beside an old cache that it could not remove
    ("rattle/bazel/step_cache.sh", 'rm -rf -- "$cache" || {', 'rm -rf -- "$cache" || true || {',
     "test_step_cache", "test_the_cases_of_step_cache"),
    # --- no_secrets.py: a name that git quotes is taken as it stands, a file that git takes for binary shows no line,
    # and what a merge or a commit's own text adds is not read
    (".github/scripts/no_secrets.py", "    if name.startswith('\"'):\n", "    if False:\n",
     "test_no_secrets", ("test_a_file_whose_name_git_quotes_is_still_read", "test_a_key_file_under_a_name_git_quotes_or_ends_with_a_tab_is_refused",
                         "test_an_empty_key_file_is_refused")),
    (".github/scripts/no_secrets.py", '"--no-renames", "--text", ', '"--no-renames", ',
     "test_no_secrets", ("test_a_key_in_a_message_a_name_or_wide_letters_is_refused", "test_an_attribute_hides_no_key",
                         "test_no_name_or_text_of_a_file_hides_a_key")),
    (".github/scripts/no_secrets.py", '"log", "-p", "--remerge-diff", ', '"log", "-p", ',
     "test_no_secrets", "test_a_key_that_only_a_merge_commit_adds_is_refused"),
    (".github/scripts/no_secrets.py", "        more = scan_messages(span) + scan_wide_merges(span, base)\n", "        more = scan_wide_merges(span, base)\n",
     "test_no_secrets", "test_a_key_in_a_message_a_name_or_wide_letters_is_refused"),
    # --- devloop.sh: a lane run one at a time fails when a step in its middle fails
    ("antt/devloop.sh", '    wait "$pid" || status=$?\n    LANE_STATUS[$1]=$status\n', '    wait "$pid" || true\n    LANE_STATUS[$1]=0\n',
     "test_serial_lane", ("test_a_step_that_fails_in_the_middle_of_a_lane_fails_the_lane", "test_the_status_of_the_failing_step_is_kept")),
    # --- source_check.py and stage0.sh --check: what a build from source can't translate
    (CI + "source_check.py", "if status == 0 and not found:", "if not found:",
     "test_source_check", "test_a_script_that_failed_in_another_way_is_red"),
    (CI + "source_check.py", "if status == 0 and not found:", "if status == 0:",
     "test_source_check", "test_a_refusal_is_red_even_if_the_script_ended_well"),
    (CI + "source_check.py", "    if any(EVERYWHERE.match(path) for path in changed):", "    if False:",
     "test_source_check", ("test_a_change_of_the_front_end_selects_every_crate",
                           "test_a_change_of_what_the_front_end_mounts_selects_every_crate",
                           "test_a_link_stands_for_its_target")),
    # the reference's mounts and links, a deleted module, the generated listings and the check's own files
    (CI + "source_check.py", 'r"logic/(semantics|guarantees/typecheck|triples)/|"', 'r""',
     "test_source_check", ("test_a_change_of_what_the_front_end_mounts_selects_every_crate",
                           "test_every_mount_and_link_of_the_front_end_is_covered")),
    (CI + "source_check.py", 'path.startswith(folder + "/src/") and path.endswith(".rt")',
     'path.startswith(folder + "/src/") and path.endswith("lib.rt")',
     "test_source_check", ("test_a_deleted_module_selects_its_crate", "test_a_link_stands_for_its_target")),
    (CI + "source_check.py", "listings/line\\.rt$|", "",
     "test_source_check", "test_the_listing_header_selects_the_generated_crate"),
    (CI + "source_check.py", "if itself and label in GENERATED or ", "if ",
     "test_source_check", "test_a_change_of_the_check_or_of_the_generator_selects_the_generated_crates"),
    (CI + "source_check.py", "    changed = with_links(changed, root)\n", "    changed = set(changed)\n",
     "test_source_check", "test_a_link_stands_for_its_target"),
    (CI + "source_check.py", "target = Path(os.path.realpath(link))",
     "target = Path(os.path.normpath(link.parent / os.readlink(link)))",
     "test_source_check", "test_a_link_stands_for_its_target"),
    (".github/workflows/source-build.yml", "      - antt/lib/**\n", "",
     "test_source_check", "test_the_workflow_starts_for_what_selects_a_crate"),
    ("rattle/reference/stage0/stage0.sh", """  grep -q " $name\\$" batches || {""", """  true || {""",
     "test_source_check", "test_a_crate_with_nothing_to_translate_stops_the_check"),
    ("rattle/reference/stage0/stage0.sh", "for name in $check; do\n  grep", "for name in $checked; do\n  grep",
     "test_source_check", "test_a_crate_with_nothing_to_translate_stops_the_check"),
    # a target of a generated crate is renamed in its BUILD file, and GENERATED no longer names it
    ("rattle/compiler/backend/abi/tables/listings/BUILD.bazel", 'name = "table_listings",', 'name = "table_listings_new",',
     "test_source_check", "test_the_generated_crates_are_crates_of_the_build"),
    ("rattle/reference/stage0/stage0.sh", '{ echo "$refused" >&2; exit 1; }', '{ echo "$refused" >&2; }',
     "test_source_check", "test_the_check_fails_on_an_unlisted_refusal"),
]

COPY = [CI.rstrip("/"), "rattle/reference/stage0/stage0.sh", "rattle/reference/antt-project.json", "rattle/reference/stage0/antt-project.json", "tools/fuzz", "rattle/bootstrap.sh", "rattle/bootstrap/steps.sh", "tools/proofs", ".github/workflows", ".github/actions", ".github/scripts", "tools/check.py", "stack/test.sh", "stack/controls.py", "antt/devloop.sh", "stack/cargo-rattle", "tools/packages", ".github/rulesets", "rattle/tests/packages", "rattle/bazel/crates.bzl", "rattle/bazel/step_cache.sh", "rattle/bazel/step_cache_test.sh", "rattle/bazel/test_step_cache.py", "rattle/tests/windows/build", "rattle/compiler/syntax/tests/roundtrip/BUILD.bazel",
        "rattle/compiler/backend/abi/tables/listings/BUILD.bazel", "rattle/compiler/cli/source-hash/BUILD.bazel"] + ["rattle/library/%s/BUILD.bazel" % crate for crate in ("core", "os", "access", "global", "alloc", "heap", "std")]




def apply(base, rel, old, new):
    path = base / rel
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"ci-controls: the text of a control on {rel} occurs {text.count(old)} times, not once; repair the control")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


RESULT = re.compile(r"^(FAIL|ERROR): (\w+) \(", re.M)
SKIPPED = re.compile(r"^(\w+) \(.*\) \.\.\. skipped (.*)$", re.M)


def run(control):
    rel, old, new, module, test = control
    with tempfile.TemporaryDirectory(prefix="ci-controls-") as tmp:
        base = pathlib.Path(tmp)
        for item in COPY:
            src = ROOT / item
            if not src.exists():
                continue
            dst = base / item
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(src, dst)
        (base / "docs" / "project").mkdir(parents=True, exist_ok=True)
        apply(base, rel, old, new)
        where = next((base / d for d in (".github/scripts", "tools/packages", "rattle/bazel") if (base / d / f"{module}.py").is_file()), base / "tools" / "ci")
        if rel.startswith("stack/cargo-rattle/"):
            where = base / "stack" / "cargo-rattle" / "tests"
        out = subprocess.run([sys.executable, "-B", "-m", "unittest", "-v", *module.split()], cwd=where,
                             capture_output=True, text=True, timeout=600)
    found = RESULT.findall(out.stderr)
    fails = {name for what, name in found if what == "FAIL"}
    errors = {name for what, name in found if what == "ERROR"}
    if out.returncode != 0 and not found:
        errors = {"(the module did not run: " + (out.stderr.strip().splitlines() or ["?"])[-1] + ")"}
    return fails, errors, dict(SKIPPED.findall(out.stderr))


def verdict(want, fails, errors, skipped, platform):
    """("caught" | "skipped" | "missed", why). A test that cannot run on this system (a step in bash, a link that the account may not
    make) is no catch; it is told apart from a miss only on Windows, where those tests are skipped for a reason that they print. On
    any other system a skip is a miss: the machine that runs the whole set must run every test."""
    if fails == want and not errors:
        return "caught", ""
    if platform == "win32" and not fails and not errors and want <= set(skipped):
        return "skipped", "; ".join(sorted({skipped[t] for t in want}))
    return "missed", "no test failed" if not fails and not errors else f"failed {sorted(fails)}, errored {sorted(errors)}"


def names(test):
    return "+".join(test) if isinstance(test, tuple) else test


def main(argv):
    only = [a for a in argv if not a.startswith("--")]  # words: only the rows whose file or module has one
    controls = [c for c in CONTROLS if not only or any(o in c[0] or o in c[3] for o in only)]
    if not controls:  # a word that picks no row is a typo, not a pass
        print(f"ci-controls: no control matches {only}: nothing was run", file=sys.stderr)
        return 2
    if "--list" in argv:
        for rel, _, _, module, test in controls:
            print(f"{rel}: {module}.{names(test)}")
        return 0
    bad = not_run = 0
    # Each control runs in a copy of its own; the report keeps the order of the list.
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        for control, (fails, errors, skipped) in zip(controls, pool.map(run, controls)):
            rel, _, _, module, test = control
            want = set(test) if isinstance(test, tuple) else {test}
            if rel.startswith("stack/cargo-rattle/") and not any(e.startswith("(") for e in errors):
                fails, errors = fails | errors, set()  # a test that raises is a test that notices
            state, why = verdict(want, fails, errors, skipped, sys.platform)
            if state == "caught":
                print(f"caught  {module}.{names(test)}")
                continue
            if state == "skipped":
                not_run += 1
                print(f"SKIPPED {module}.{names(test)} ({rel}): the test does not run on this system: {why}")
                continue
            bad += 1
            print(f"MISSED  {module}.{names(test)} ({rel}): {why}")
    print(f"ci-controls: {len(controls) - bad - not_run} of {len(controls)} caught" + (f", {not_run} cannot run on this system" if not_run else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

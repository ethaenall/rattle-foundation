# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""workflow_rules.py: one planted fault for each rule, and the real workflows pass."""
import sys
import subprocess
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow_rules as W  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"
GOOD = f"""name: t
on:
  pull_request:
permissions: {{}}
concurrency:
  group: t
  cancel-in-progress: true
jobs:
  a:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@{SHA} # v7.0.1
        with:
          persist-credentials: false
      - run: echo hi
"""


def problems(text, name="t.yml"):
    return W.problems(name, text)


class Rules(unittest.TestCase):
    def test_a_clean_workflow_passes(self):
        self.assertEqual(problems(GOOD), [])

    def test_an_action_pinned_to_a_tag_is_refused(self):
        bad = GOOD.replace(f"@{SHA} # v7.0.1", "@v4")
        self.assertTrue(any("not pinned" in p for p in problems(bad)))

    def test_an_action_pinned_to_a_short_commit_is_refused(self):
        self.assertTrue(any("not pinned" in p for p in problems(GOOD.replace(SHA, SHA[:7]))))

    def test_a_pin_with_no_version_comment_is_refused(self):
        self.assertTrue(any("no version comment" in p for p in problems(GOOD.replace(" # v7.0.1", ""))))

    def test_a_local_action_needs_no_pin(self):
        self.assertEqual(problems(GOOD.replace("      - run: echo hi", "      - uses: ./.github/actions/x")), [])

    def test_a_missing_top_level_permissions_is_refused(self):
        self.assertTrue(any("permissions: {}" in p for p in problems(GOOD.replace("permissions: {}\n", ""))))

    def test_read_all_at_the_top_is_refused(self):
        self.assertTrue(any("permissions: {}" in p for p in problems(GOOD.replace("permissions: {}", "permissions: read-all"))))

    def test_a_write_permission_outside_the_allowed_list_is_refused(self):
        bad = GOOD.replace("      contents: read", "      contents: write")
        self.assertTrue(any("write permission contents" in p for p in problems(bad)))
        ok = GOOD.replace("      contents: read", "      security-events: write").replace("pull_request:", "push:")
        self.assertEqual([p for p in problems(ok, "codeql.yml") if "write" in p], [])
        # a workflow that does not exist yet has no write permission to spare; it is added with the workflow
        self.assertTrue(any("write" in p for p in problems(ok, "provenance.yml")))

    def test_pull_request_target_is_refused(self):
        self.assertTrue(any("pull_request_target" in p for p in problems(GOOD.replace("pull_request:", "pull_request_target:"))))

    def test_workflow_run_is_refused(self):
        self.assertTrue(any("workflow_run" in p for p in problems(GOOD.replace("pull_request:", "workflow_run:\n    workflows: [x]"))))

    def test_a_trigger_named_in_a_flow_list_is_seen(self):
        self.assertTrue(any("pull_request_target" in p for p in problems(GOOD.replace("on:\n  pull_request:", "on: [pull_request_target]"))))

    def test_a_secret_in_a_pull_request_workflow_is_refused(self):
        bad = GOOD.replace("      - run: echo hi", "      - run: echo\n        env:\n          K: ${{ secrets.KEY }}")
        self.assertTrue(any("secret" in p for p in problems(bad)))
        self.assertEqual([p for p in problems(bad.replace("pull_request:", "push:")) if "secret" in p], [])

    def test_the_github_token_is_not_a_secret_for_this_rule(self):
        self.assertEqual(problems(GOOD.replace("      - run: echo hi", "      - run: echo ${{ secrets.GITHUB_TOKEN }}")), [])

    def test_a_self_hosted_runner_in_a_pull_request_workflow_is_refused(self):
        self.assertTrue(any("self-hosted" in p for p in problems(GOOD.replace("ubuntu-latest", "self-hosted"))))

    def test_a_job_without_a_time_limit_is_refused(self):
        self.assertTrue(any("no timeout-minutes" in p for p in problems(GOOD.replace("    timeout-minutes: 5\n", ""))))

    def test_a_workflow_without_a_concurrency_group_is_refused(self):
        self.assertTrue(any("concurrency" in p for p in problems(GOOD.replace("concurrency:\n  group: t\n  cancel-in-progress: true\n", ""))))

    def test_a_checkout_that_keeps_the_token_is_refused(self):
        bad = GOOD.replace("        with:\n          persist-credentials: false\n", "")
        self.assertTrue(any("persist-credentials" in p for p in problems(bad)))

    def test_text_a_pull_request_author_chose_must_not_sit_in_a_script(self):
        for expr in ("github.event.pull_request.title", "github.head_ref", "github.event.issue.body"):
            bad = GOOD.replace("echo hi", "echo ${{ " + expr + " }}")
            self.assertTrue(any("env:" in p for p in problems(bad)), expr)

    def test_the_same_text_through_env_is_fine(self):
        ok = GOOD.replace("      - run: echo hi", "      - env:\n          T: ${{ github.event.pull_request.title }}\n        run: echo \"$T\"")
        self.assertEqual(problems(ok), [])

    def test_a_multiline_script_is_read_to_its_end(self):
        bad = GOOD.replace("      - run: echo hi", "      - run: |\n          echo a\n          echo ${{ github.head_ref }}")
        self.assertTrue(any("env:" in p for p in problems(bad)))

    def test_the_real_workflows_pass(self):
        files = sorted((ROOT / ".github/workflows").glob("*.yml"))
        self.assertTrue(files)
        for f in files:
            self.assertEqual(W.problems(f.name, f.read_text(encoding="utf-8")), [], f.name)


ACTION = f"""name: x
description: y
inputs:
  a:
    default: ""
runs:
  using: composite
  steps:
    - uses: actions/setup-python@{SHA} # v7.1.0
    - shell: bash
      env:
        A: ${{{{ inputs.a }}}}
      run: echo "$A"
"""


def action_problems(text):
    return W.action_problems("actions/x", text)


class Actions(unittest.TestCase):
    def test_a_good_composite_action_passes(self):
        self.assertEqual(action_problems(ACTION), [])

    def test_an_action_pinned_to_a_tag_is_refused(self):
        self.assertTrue(any("not pinned" in p for p in action_problems(ACTION.replace(f"@{SHA} # v7.1.0", "@v7"))))

    def test_a_pin_without_a_version_comment_is_refused(self):
        self.assertTrue(any("no version comment" in p for p in action_problems(ACTION.replace(" # v7.1.0", ""))))

    def test_a_run_step_without_a_shell_is_refused(self):
        self.assertTrue(any("no shell" in p for p in action_problems(ACTION.replace("    - shell: bash\n", "    - name: z\n"))))

    def test_an_input_inside_a_script_is_refused(self):
        self.assertTrue(any("env:" in p for p in action_problems(ACTION.replace('echo "$A"', "echo ${{ inputs.a }}"))))

    def test_an_input_spelled_with_brackets_or_through_format_is_refused(self):
        for text in ("${{ inputs['a'] }}", "${{ format('{0}', inputs.a) }}", "${{ format('x') }}", "${{ toJSON(inputs) }}", "${{ fromJSON('{}').a || inputs.a }}"):
            self.assertTrue(any("env:" in p for p in action_problems(ACTION.replace('echo "$A"', "echo " + text))), text)

    def test_a_test_for_the_executable_bit_is_refused(self):
        bad = ACTION.replace('echo "$A"', 'if [ -x "$RUNNER_TEMP/compiler/rattle" ]; then echo "$A"; fi')
        self.assertTrue(any("-x" in p for p in action_problems(bad)))
        self.assertEqual(action_problems(ACTION.replace('echo "$A"', 'if [ -f "$RUNNER_TEMP/compiler/rattle" ]; then echo "$A"; fi')), [])

    def test_a_checkout_that_keeps_the_token_is_refused(self):
        bad = ACTION.replace("    - uses: actions/setup-python", f"    - uses: actions/checkout@{SHA} # v7.0.1\n    - uses: actions/setup-python")
        self.assertTrue(any("persist-credentials" in p for p in action_problems(bad)))

    def test_a_file_that_is_not_a_composite_action_is_refused(self):
        self.assertTrue(any("not a composite" in p for p in action_problems(ACTION.replace("composite", "node20"))))

    def test_every_local_action_a_workflow_uses_exists(self):
        used = set()
        for f in list((ROOT / ".github/workflows").glob("*.yml")) + list((ROOT / ".github/actions").glob("*/action.yml")):
            used |= set(__import__("re").findall(r"uses:\s*\./(\.github/actions/[\w-]+)", f.read_text(encoding="utf-8")))
        for d in used:
            self.assertTrue((ROOT / d / "action.yml").is_file(), d)

    def test_the_proofs_do_not_wait_for_the_tests_and_every_shard_has_its_own_limit(self):
        """Red tests must not hide the proofs, and the proofs that need the whole compiler take hours: they start at once, and the
        limit of a shard is the one that `select` wrote for it."""
        for name in ("ci.yml", "nightly.yml"):
            text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
            if "bazel_select.py" not in text:
                self.skipTest("this tree has no Bazel jobs")
            first, second = ("rattle-tests", "rattle-proofs") if name == "ci.yml" else ("tests", "proofs")
            for which in (first, second):
                job = text[text.index(f"\n  {which}:\n"):]
                job = job[:job.index("\n\n", 5)] if "\n\n" in job[5:] else job
                head = job[:job.index("steps:")]
                self.assertIn("timeout-minutes: ${{ matrix.limit }}", head, f"{name} {which}")
                self.assertIn("LIMIT: ${{ matrix.limit }}", job, f"{name} {which}")
                self.assertIn('--limit-minutes "$LIMIT"', job, f"{name} {which}")
            job = text[text.index(f"\n  {second}:\n"):]
            self.assertNotIn(first, job[:job.index("steps:")].split("needs:")[1].split("\n")[0], name)

    def test_tests_run_only_against_the_compiler_of_the_tree_they_judge(self):
        """Fresh: main's compiler of the base's trees, by its exact key. Stale or seed only: no such entry, so the run builds one.
        Never the newest entry of main's, which is how a pull request was once judged by a compiler of other sources."""
        text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        if "rattle-stamp:" not in text:
            self.skipTest("this tree has no stamp job")
        for name in ("rattle-tests", "rattle-proofs"):
            job = text[text.index(f"\n  {name}:\n"):]
            job = job[:job.index("\n\n", 5)] if "\n\n" in job[5:] else job
            self.assertIn("compiler-key: ${{ needs.rattle-stamp.outputs.key }}", job, name)
            self.assertIn("rattle-stamp", job[:job.index("steps:")], name)
            self.assertIn("needs.rattle-stamp.result == 'success'", job[:job.index("steps:")], name)
        stamp = text[text.index("\n  rattle-stamp:\n"):]
        stamp = stamp[:stamp.index("\n  rattle-compiler:")]
        self.assertIn("lookup-only: true", stamp)
        self.assertIn("compiler.py key", stamp)
        self.assertNotIn("restore-keys", stamp)
        build = text[text.index("\n  rattle-compiler:\n"):]
        cond = build[build.index("    if:"):build.index("runs-on")]
        self.assertIn("needs.rattle-stamp.outputs.fresh != 'true'", cond)
        action = (ROOT / ".github/actions/bazel/action.yml").read_text(encoding="utf-8")
        self.assertIn("inputs.compiler-key == ''", action.split("restore-keys:")[1].split("\n")[0])
        self.assertIn("steps.restore.outputs.cache-hit != 'true'", action)
        self.assertIn("exit 1", action.split("steps.restore.outputs.cache-hit != 'true'")[1].split("- name:")[0])

    def test_main_stores_the_compiler_under_the_key_of_its_trees(self):
        text = (ROOT / ".github/workflows/compiler.yml").read_text(encoding="utf-8")
        self.assertIn("branches: [main]", text)
        self.assertIn("compiler.py key", text)
        self.assertIn("save: \"true\"", text)
        action = (ROOT / ".github/actions/compiler/action.yml").read_text(encoding="utf-8")
        self.assertIn("compiler.py\" key --rev HEAD", action)
        self.assertIn("key: ${{ steps.key.outputs.key }}", action)
        self.assertNotIn("github.sha }}\n", action.split("actions/cache/save")[1].split("key:")[1][:80] + "\n")

    def test_neither_rattle_job_waits_for_the_other_kind_to_have_targets(self):
        """A change that selects only proofs (or only tests) must not skip the other job: it starts with one empty shard and passes."""
        text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        if "rattle-proofs:" not in text:
            self.skipTest("this tree has no Bazel jobs")
        for name in ("rattle-tests", "rattle-proofs"):
            job = text[text.index(f"\n  {name}:\n"):]
            head = job[:job.index("steps:")]
            cond = head[head.index("    if:"):head.index("runs-on")]
            self.assertNotIn("outputs.tests", cond, name)
            self.assertNotIn("outputs.proofs", cond, name)
            self.assertNotIn("not_run", cond, name)

    def test_the_bazel_action_looks_for_the_checkout_at_the_root_unless_told_otherwise(self):
        """Every job of ci.yml checks the change out at the workspace root; `subject/` exists nowhere."""
        path = ROOT / ".github/actions/bazel/action.yml"
        if not path.is_file():
            self.skipTest("this tree has no bazel action")
        import re
        text = path.read_text(encoding="utf-8")
        default = re.search(r"\n  root:\n(?:    [^\n]*\n)*?    default:\s*(\S+)", text)
        self.assertIsNotNone(default)
        self.assertEqual(default.group(1), ".")

    def test_a_run_of_ci_started_by_hand_selects_everything_because_it_has_no_base(self):
        path = ROOT / ".github/workflows/ci.yml"
        text = path.read_text(encoding="utf-8")
        if "bazel_select.py" not in text:
            self.skipTest("this tree has no Bazel jobs")
        self.assertIn('if [ "$EVENT" = pull_request ]; then range=(--base "$(git rev-parse HEAD^1)" --head HEAD); else range=(--all); fi', text)
        self.assertNotIn("pull_request.base.sha }}\n          TOOLS", text)

    def test_every_cache_entry_is_restored_from_the_path_it_is_saved_from(self):
        """actions/cache makes the path a part of the version of an entry: another path is always a miss."""
        import re
        saved, restored = set(), {}
        files = sorted((ROOT / ".github/actions").glob("*/action.yml")) + sorted((ROOT / ".github/workflows").glob("*.yml"))
        for f in files:
            text = f.read_text(encoding="utf-8")
            for kind, path in re.findall(r"actions/cache/(save|restore)@\S+[^\n]*\n(?:[^\n]*\n)*?\s+path:\s*([^\n]+)", text):
                path = path.strip()
                (saved.add(path) if kind == "save" else restored.setdefault(path, f.name))
        if not saved:
            self.skipTest("this tree stores no cache entry")
        for path, name in restored.items():
            self.assertIn(path, saved, f"{name} restores {path}, which nothing saves")

    def test_the_real_actions_pass(self):
        files = sorted((ROOT / ".github/actions").glob("*/action.yml"))
        if not files:
            self.skipTest("this tree has no composite action yet")
        for f in files:
            self.assertEqual(W.action_problems(f.parent.name, f.read_text(encoding="utf-8")), [], f.name)


class BaseChange(unittest.TestCase):
    """`ci-ok` must not stay valid when the base branch of a pull request changes: the plan is made from the base."""

    def text(self):
        return (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    def job(self, name):
        text = self.text()
        job = text[text.index(f"\n  {name}:\n") + 1:]
        end = job.find("\n  stage1-", 5) if False else -1
        import re
        m = re.search(r"\n  [a-z0-9-]+:\n", job[3:])
        return job[:m.start() + 3] if m else job

    def test_a_change_of_the_base_starts_the_checks_again(self):
        text = self.text()
        self.assertRegex(text, r"\n  pull_request:\n(?:    #[^\n]*\n)*    types: \[[^\]]*\bedited\b[^\]]*\]")
        plan = self.job("plan")
        self.assertIn("github.event.action != 'edited' || github.event.changes.base != null", plan.split("runs-on:")[0])

    def test_an_edit_of_the_title_cancels_no_run_and_a_change_of_the_base_replaces_the_older_one(self):
        text = self.text()
        conc = text[text.index("\nconcurrency:\n"):text.index("\nenv:\n")]
        quick = "(github.event.action != 'edited' || github.event.changes.base != null)"
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' && " + quick + " }}", conc)
        self.assertIn(quick + " && format('pr-{0}', github.event.pull_request.number)", conc)
        self.assertIn("format('edit-{0}', github.run_id)", conc)

    def test_a_job_that_runs_when_another_was_skipped_still_needs_the_plan_to_have_run(self):
        import re
        text = self.text()
        for m in re.finditer(r"\n  ([a-z0-9-]+):\n(?:    [^\n]*\n)*?    if: (\$\{\{[^\n]*\}\})\n", text):
            name, cond = m.groups()
            if "!failure()" in cond or "!cancelled()" in cond:
                # or the job waits for one that does (the stamp), which a skipped plan skips
                self.assertTrue("needs.plan.result == 'success'" in cond or "needs.rattle-stamp.result == 'success'" in cond, name)

    def test_the_gate_is_not_made_by_an_edit_of_the_text_and_is_red_for_a_base_that_is_not_the_default(self):
        job = self.job("ci-ok")
        head = job[:job.index("runs-on:")]
        self.assertIn("github.event.action == 'edited' && github.event.changes.base == null && 'ci-edit' || 'ci-ok'", head)
        self.assertIn("always() && (github.event.action != 'edited' || github.event.changes.base != null)", head)
        guard = job[job.index("A run against another base"):job.index("- id: pick")]
        self.assertIn("github.event.pull_request.base.ref != github.event.repository.default_branch", guard)
        self.assertIn("exit 1", guard)
        self.assertLess(job.index("A run against another base"), job.index("gate.py"))


class RequiredChecks(unittest.TestCase):
    """A required check must report for every pull request and every merge group, or a change waits for it for ever."""

    def test_every_required_check_has_a_workflow_that_runs_for_both_events_and_for_every_path(self):
        import json
        ruleset = json.loads((ROOT / ".github/rulesets/main.json").read_text(encoding="utf-8"))
        rule = next(r for r in ruleset["rules"] if r["type"] == "required_status_checks")
        contexts = [c["context"] for c in rule["parameters"]["required_status_checks"]]
        self.assertEqual(sorted(contexts), ["ci-ok", "contracts", "description"])
        for context in contexts:
            name = "ci" if context == "ci-ok" else context
            text = (ROOT / ".github/workflows" / f"{name}.yml").read_text(encoding="utf-8")
            on = text[text.index("\non:\n"):text.index("\npermissions:")]
            self.assertIn("  pull_request:", on, context)
            self.assertIn("  merge_group:", on, context)
            self.assertNotIn("paths", on, context)
            self.assertNotIn("branches", on, context)

    def test_the_contracts_job_does_nothing_in_the_merge_queue_and_reads_the_change_only_for_a_pull_request(self):
        text = (ROOT / ".github/workflows/contracts.yml").read_text(encoding="utf-8")
        steps = text[text.index("    steps:\n"):]
        self.assertIn("if: ${{ github.event_name == 'merge_group' }}", steps)
        self.assertEqual(steps.count("if: ${{ github.event_name == 'pull_request' }}"), 4)


class CompilerCache(unittest.TestCase):
    """A compiler out of the cache is used only if main published its sum: the cache may hold an entry that a pull request stored."""

    def read(self, name):
        return (ROOT / name).read_text(encoding="utf-8")

    def test_the_stamp_calls_an_entry_fresh_only_if_main_published_a_sum_for_it(self):
        text = self.read(".github/workflows/ci.yml")
        stamp = text[text.index("\n  rattle-stamp:\n"):text.index("\n  rattle-compiler:")]
        self.assertIn("fresh: ${{ steps.said.outputs.fresh }}", stamp)
        said = stamp[stamp.index("- id: said"):stamp.index("- name: Say which")]
        self.assertIn('elif python3 -B trusted/tools/ci/compiler.py main-sums --key "$KEY" --repo "$REPO"', said)
        self.assertIn("[ \"$HIT\" = true ]", said)

    def test_the_jobs_that_ask_what_main_published_may_read_the_runs_of_the_repository(self):
        text = self.read(".github/workflows/ci.yml")
        for name in ("rattle-stamp", "rattle-select", "rattle-compiler", "rattle-tests", "rattle-proofs"):
            job = text[text.index(f"\n  {name}:\n"):]
            head = job[:job.index("steps:")]
            self.assertIn("      actions: read\n", head, name)
        self.assertIn("      actions: read\n", self.read(".github/workflows/compiler.yml"))

    def test_the_bazel_action_compares_what_it_restored_with_what_main_published_before_it_uses_it(self):
        action = self.read(".github/actions/bazel/action.yml")
        verify = action[action.index("- name: A compiler from the cache is used only if main published it"):action.index("- name: The seed, kept without its archive")]
        self.assertIn("github.event_name == 'pull_request' || github.event_name == 'merge_group'", verify)
        self.assertIn('if ! python3 -B "$TOOLS/tools/ci/compiler.py" verify --key "$KEY" --repo "$REPO" --file "$RUNNER_TEMP/compiler/rattle"; then', verify)
        self.assertIn('if [ "$EXACT" = true ]; then', verify)
        self.assertIn("exit 1", verify.split('if [ "$EXACT" = true ]; then')[1].split("fi")[0])
        self.assertIn('rm -rf "$RUNNER_TEMP/compiler"', verify)
        self.assertIn("steps.restore.outputs.cache-matched-key", verify)
        self.assertLess(action.index("compiler.py\" verify"), action.index("- name: Put the compiler in place"))

    def test_the_compiler_action_builds_only_with_a_compiler_that_main_published(self):
        action = self.read(".github/actions/compiler/action.yml")
        verify = action[action.index("- name: Only a compiler that main published is given to the build"):action.index("- name: The seed, kept without its archive")]
        self.assertIn('compiler.py" verify --key "$KEY" --repo "$REPO" --file "$RUNNER_TEMP/compiler/rattle"', verify)
        self.assertIn('rm -rf "$RUNNER_TEMP/compiler"', verify)
        self.assertLess(action.index("compiler.py\" verify"), action.index("Build the compiler (stages 1 to 5"))

    def test_only_a_push_to_main_publishes_and_both_places_that_store_a_compiler_do(self):
        publish = self.read(".github/actions/publish/action.yml")
        self.assertIn("github.event_name == 'push' && github.ref == 'refs/heads/main'", publish)
        self.assertIn("name: main-compiler-${{ steps.sum.outputs.stamp }}\n", publish)
        self.assertIn("name: main-compiler-sha-${{ steps.sum.outputs.stamp }}-${{ steps.sum.outputs.sum }}\n", publish)
        self.assertIn("uses: ./.github/actions/publish", self.read(".github/actions/compiler/action.yml"))
        workflow = self.read(".github/workflows/compiler.yml")
        self.assertIn("uses: ./.github/actions/publish", workflow)
        self.assertEqual(workflow.count("if: ${{ steps.said.outputs.published == 'false' }}"), 2, "both the restore and the publishing wait for the answer")


class CommandLine(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(Path(W.__file__).resolve()), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

    def test_help_options_print_usage_and_exit_successfully(self):
        for option in ("--help", "-h"):
            with self.subTest(option=option):
                result = self.run_script(option)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("workflow_rules.py", result.stdout)
                self.assertNotIn("Traceback", result.stderr)

    def test_a_missing_file_is_a_one_line_usage_error(self):
        result = self.run_script("missing-workflow-for-cli-test.yml")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertEqual(len((result.stdout + result.stderr).splitlines()), 1)


class WritePermission(unittest.TestCase):
    ISSUE = GOOD.replace("      contents: read", "      issues: write").replace("    runs-on: ubuntu-latest\n", "    runs-on: ubuntu-latest\n    if: ${{ github.event_name != 'pull_request' }}\n")

    def test_a_write_job_that_a_pull_request_can_start_is_refused(self):
        bad = self.ISSUE.replace("    if: ${{ github.event_name != 'pull_request' }}\n", "")
        self.assertTrue(any("can run for a pull request" in p for p in problems(bad, "nightly.yml")))

    def test_the_same_job_guarded_against_pull_requests_is_fine(self):
        self.assertEqual([p for p in problems(self.ISSUE, "nightly.yml") if "pull request" in p], [])

    def test_a_guard_that_only_looks_like_one_is_refused(self):
        bad = self.ISSUE.replace("github.event_name != 'pull_request'", "github.event_name == 'pull_request'")
        self.assertTrue(any("can run for a pull request" in p for p in problems(bad, "nightly.yml")))

    def refused(self, condition):
        bad = self.ISSUE.replace("${{ github.event_name != 'pull_request' }}", condition)
        return any("can run for a pull request" in p for p in problems(bad, "nightly.yml"))

    def test_a_guard_with_an_or_beside_it_is_refused(self):
        self.assertTrue(self.refused("${{ github.event_name != 'pull_request' || always() }}"))

    def test_a_guard_under_a_not_is_refused(self):
        self.assertTrue(self.refused("${{ !(github.event_name != 'pull_request') }}"))

    def test_a_guard_in_a_comment_is_refused(self):
        self.assertTrue(self.refused("${{ true # github.event_name != 'pull_request' }}"))

    def test_a_guard_that_is_part_of_another_term_is_refused(self):
        self.assertTrue(self.refused("${{ github.event_name != 'pull_request' == false }}"))

    def test_a_guard_beside_other_terms_with_and_is_fine(self):
        self.assertFalse(self.refused("${{ always() && github.ref == 'refs/heads/main' && github.event_name != 'pull_request' }}"))

    def test_the_five_forms_that_the_review_found_are_refused(self):
        guard = "github.event_name != 'pull_request'"
        for condition in (f"${{{{ (always() && {guard} && always()) == false }}}}", f"${{{{ ! (always() && {guard} && always()) }}}}",
                          f"${{{{ always() }}}} && {guard}", f"x ${{{{ always() && {guard} && always() }}}}",
                          f"|\n      ${{{{ always() && {guard} && always() }}}}"):
            self.assertTrue(self.refused(condition), condition)

    def test_brackets_that_do_not_balance_are_refused_and_balanced_ones_are_fine(self):
        self.assertTrue(self.refused("${{ (always() && github.event_name != 'pull_request' }}"))
        self.assertFalse(self.refused("${{ always() && github.event_name != 'pull_request' && contains(fromJSON('[\"a\", \"b\"]'), needs.x.result) }}"))

    def test_write_all_and_an_inline_map_are_refused(self):
        for value in ("write-all", "{ issues: write }", "'write-all'"):
            bad = GOOD.replace("    permissions:\n      contents: read\n", f"    permissions: {value}\n")
            self.assertTrue(any("must be `{}` or a block" in p for p in problems(bad)), value)

    def test_an_empty_map_and_a_block_are_fine(self):
        self.assertEqual([p for p in problems(GOOD) if "must be" in p], [])
        ok = GOOD.replace("    permissions:\n      contents: read\n", "    permissions: {}\n")
        self.assertEqual([p for p in problems(ok) if "must be" in p], [])

    def test_a_quoted_write_is_still_a_write(self):
        bad = GOOD.replace("      contents: read", '      issues: "write"')
        self.assertTrue(any("write permission issues" in p for p in problems(bad, "ci.yml")))

    def test_issues_write_is_allowed_only_to_the_lanes_that_report(self):
        self.assertTrue(any("write permission issues" in p for p in problems(self.ISSUE, "ci.yml")))


if __name__ == "__main__":
    unittest.main()

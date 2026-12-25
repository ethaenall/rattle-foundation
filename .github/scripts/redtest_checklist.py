#!/usr/bin/env python3
"""Write or check REDTEST-CHECKLIST.yaml, the redtest checklist for this repository.

    python3 -B .github/scripts/redtest_checklist.py           # rewrite it
    python3 -B .github/scripts/redtest_checklist.py --check   # exit 1 if it is out of date

The checklist is generated from the tracked files and from CHECKS below, so it
never drifts from the tree: every tracked file lands in exactly one class, every
module is either covered by a check or listed as a gap, and every check's status
comes from evidence, never from a hand-set green flag. No check has a receipt
recorded yet, so each implemented check reads Not tested until one is.

The schema is skills/redtest/references/checklist-contract.yaml.
"""

import collections
import fnmatch
import functools
import pathlib
import re
import subprocess
import sys

from project_dir import PROJECT

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / PROJECT / "REDTEST-CHECKLIST.yaml"
COMMAND = "python3 -B .github/scripts/redtest_checklist.py"

# Production modules, by path prefix; the longest prefix wins.
MODULES = {
    "antt-crate-{}": "antt/crates/",  # one module per crate, filled in below
    "antt-kernels": "antt/kernels/",
    "antt-lib": "antt/lib/",
    "antt-mathlib": "antt/mathlib/",
    "antt-port": "antt/port/",
    "rattle-compiler": "rattle/compiler/",
    "rattle-library": "rattle/library/",
    "rattle-logic": "rattle/logic/",
    "rattle-bootstrap": "rattle/bootstrap/",
    "rattle-reference": "rattle/reference/",
    "rattle-examples": "rattle/examples/",
    "rattle-antt": "rattle/antt/",
    "build-manifests": "",  # Cargo.toml and Bazel files outside a module
    "x86-model": "x86-model/",
    "stack": "stack/",
}

# The CI automation that decides which runs live and when main is green is
# product behavior, not tooling: a bug in it stalls every contributor's pull
# request (#793). Its files form the ci-automation module.
CI_AUTOMATION = {
    ".github/scripts/ci_controls.py",
    ".github/workflows/ci.yml",
}

# The checks that run today, one per CI job or step that asserts behavior.
CHECKS = [
    {
        "id": "antt-landing-gate",
        "label": "devloop --landing builds antt and runs every crate's tests and the fixture suites",
        "owners": ["antt-crate-*", "antt-kernels", "antt-lib", "antt-mathlib", "antt-port", "patched-vendored"],
        "entry": "antt/devloop.sh --landing (CI job: devloop --landing (Linux x86-64))",
        "environment": "linux_host",
        "control": "not yet: no mutation has been run against the landing gate",
    },
    {
        "id": "antt-release-macos",
        "label": "release build on macOS arm64 checks the standard library, twice (cold and cached)",
        "owners": ["antt-crate-antt", "antt-crate-antt-cli", "rattle-library"],
        "entry": "CI job: release build (macOS arm64)",
        "environment": "host",
        "control": "not yet: no mutation has been run against the std check",
    },
    {
        "id": "first-proof-tutorial",
        "label": "the first-proof tutorial shows what antt really prints",
        "owners": ["antt-crate-antt-cli"],
        "entry": "python3 .github/scripts/first_proof.py (CI job: release build (macOS arm64))",
        "environment": "host",
        "control": "not yet",
    },
    {
        "id": "ui-library",
        "label": "the stack libraries' own tests (ui, ui-state, http, json, server, notes)",
        "owners": ["stack"],
        "entry": "stack/test.sh (CI job: stack library tests)",
        "environment": "host",
        "control": "automatic: stack/controls.py plants each bug in a copy of stack/ and requires exactly its named test to fail (CI job: stack library tests)",
    },
    {
        "id": "stack-cloud",
        "label": "the notes container builds, runs read-only as nobody, answers its API, stays under 5 MB",
        "owners": ["stack"],
        "entry": "stack/cloud/smoke.sh (CI workflow: stack cloud, Linux x86-64 and arm64)",
        "environment": "linux_host",
        "control": "by hand: an image built without its USER line fails with 'the image does not run as nobody'",
    },
    {
        "id": "repo-checks",
        "label": "workflows lint clean, every path checks out on Windows, FORK-CHANGES lists every upstream edit",
        "owners": [],
        "entry": "CI job: repo checks",
        "environment": "linux_host",
        "control": "not yet",
    },
]

TEST_PART = re.compile(r"(^|/)(tests?|fixtures|testdata|test-data)(/|$)")
TEST_NAME = re.compile(r"(^|/)(test_[^/]*\.py|[^/]*_test\.(py|rs|go)|[^/]*\.test\.[jt]s|tests\.rs)$")
DOC_NAME = re.compile(r"(\.md|\.txt|\.rst|\.adoc|(^|/)(LICENSE|NOTICE|MAINTAINERS)[^/]*)$")
TOOLING = re.compile(
    r"^(\.github/|skills/|site/|rfcs/|\.gitignore$|[A-Z-]+\.yaml$)"
    r"|(^|/)(tools|bench|editors|bazel|docs)/"
    r"|(^|/)(devloop\.sh|bootstrap\.sh|Cargo\.lock|MODULE\.bazel\.lock|rust-toolchain\.toml|rustfmt\.toml"
    r"|\.bazelrc|\.bazelversion|\.gitignore)$"
)


def tracked():
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"], check=True, capture_output=True
    ).stdout
    return sorted(p.decode() for p in out.split(b"\0") if p)


def patched():
    """Paths FORK-CHANGES.yaml says we edit; a patched vendored file is ours."""
    text = (ROOT / "FORK-CHANGES.yaml").read_text()
    return re.findall(r'^  - \{"path": "([^"]+)"', text, re.M)


PATCHED = patched()


@functools.lru_cache(maxsize=1)
def any_of(patterns):
    """One pattern for all of FORK-CHANGES.yaml's: trying a thousand of them for each vendored file takes seconds."""
    return re.compile("|".join(fnmatch.translate(pattern) for pattern in patterns) or r"(?!)")


def is_patched(path):
    return any_of(tuple(PATCHED)).match(path) is not None


def classify(path):
    """Exactly one class per tracked file; the order of the tests is the precedence."""
    if ("/third_party/" in path or path.startswith("third_party/")) and not is_patched(path):
        return "vendored"
    if TEST_PART.search(path) or TEST_NAME.search(path):
        return "test"
    if path == f"{PROJECT}/{OUT.name}":
        return "tooling"
    if path in CI_AUTOMATION:
        return "production"
    if TOOLING.search(path):
        return "tooling"
    if DOC_NAME.search(path):
        return "docs"
    return "production"


def module_of(path):
    if "/third_party/" in path:
        return "patched-vendored"
    if path.startswith("antt/crates/"):
        return "antt-crate-" + path.split("/")[2]
    if path in CI_AUTOMATION:
        return "ci-automation"
    best = None
    for name, prefix in MODULES.items():
        if "{}" not in name and prefix and path.startswith(prefix):
            if best is None or len(prefix) > len(MODULES[best]):
                best = name
    return best or "build-manifests"


def harness_of(path):
    if path.endswith(".rs"):
        return "rust (cargo test / rustc --test)"
    if path.endswith(".py"):
        return "python (unittest and self-tests)"
    if path.endswith((".ts", ".js", ".mjs")):
        return "javascript (bun test)"
    if path.endswith(".rt"):
        return "rattle system tests (.rt with expected .txt)"
    if path.endswith(".antt"):
        return "antt fixtures (.antt)"
    return "data and expected outputs"


RUST_TEST = re.compile(rb"#\[(?:test|tokio::test)\]")


def rust_test_count(paths):
    n = 0
    for p in paths:
        if p.endswith(".rs"):
            try:
                n += len(RUST_TEST.findall((ROOT / p).read_bytes()))
            except OSError:
                pass
    return n


def q(text):
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def owners_match(pattern, module):
    return module == pattern or (pattern.endswith("*") and module.startswith(pattern[:-1]))


def render():
    files = tracked()
    classes = collections.Counter()
    prod = collections.defaultdict(list)
    tests = collections.defaultdict(list)
    for p in files:
        c = classify(p)
        classes[c] += 1
        if c == "production":
            prod[module_of(p)].append(p)
        elif c == "test":
            tests[harness_of(p)].append(p)

    covered = collections.defaultdict(list)
    for check in CHECKS:
        for pattern in check["owners"]:
            for m in prod:
                if owners_match(pattern, m):
                    covered[m].append(check["id"])

    rust_prod = [p for ps in prod.values() for p in ps if p.endswith(".rs")]
    lines = [
        "# Generated by " + COMMAND + "; do not edit by hand.",
        "# Regenerate after adding, moving or deleting files, or after changing CHECKS in the generator.",
        "schema: redtest-checklist-v1",
        "project:",
        "  name: rattle-foundation/rattle",
        "  scope: AnTT (proof checker), Rattle (compiler, logic, standard library), x86-model, ui",
        "generator:",
        "  path: .github/scripts/redtest_checklist.py",
        "  regenerate: " + q(COMMAND),
        "  check: " + q(COMMAND + " --check"),
        "inventory:",
        "  discovery: git ls-files",
        "  tracked_files: %d" % len(files),
        "  classes:",
    ]
    for c in ("production", "test", "vendored", "tooling", "docs"):
        lines.append("    %s: %d" % (c, classes[c]))
    lines += [
        "  exclusions:",
        "    vendored:",
        "      reason: third_party/ trees are upstream copies; each records its producer in its own README or NOTICE",
        "      review_trigger: a FORK-CHANGES.yaml entry names a third_party path; that file is then production (module patched-vendored)",
        "test_inventory:",
        "  note: Counts are files per harness, discovered from paths; test identities are listed by each runner, not here.",
        "  harnesses:",
    ]
    for h in sorted(tests):
        lines.append("    - harness: " + q(h))
        lines.append("      files: %d" % len(tests[h]))
    lines += [
        "  rust_test_functions_in_production_files: %d" % rust_test_count(rust_prod),
        "  gaps:",
        "    - Test identities are not enumerated per runner yet (cargo test -- --list, bun test, rattle system tests).",
        "modules:",
    ]
    for m in sorted(prod):
        lines.append("  - id: " + m)
        lines.append("    production_files: %d" % len(prod[m]))
        if covered[m]:
            lines.append("    check_ids: [" + ", ".join(sorted(set(covered[m]))) + "]")
        else:
            lines.append("    check_ids: []")
            lines.append("    gaps: [no check covers this module yet]")
    lines.append("checks:")
    for check in CHECKS:
        lines += [
            "  - id: " + check["id"],
            "    labels:",
            "      en: " + q(check["label"]),
            "    production_refs: [" + ", ".join(check["owners"]) + "]",
            "    automatic_entry: " + q(check["entry"]),
            "    implementation: {product: implemented, test: implemented}",
            "    execution: {state: not_run, evidence: null, blocked_reason: null}",
            "    environment: {minimum: %s}" % check["environment"],
            "    negative_control: {required: true, detection: null, note: %s}" % q(check["control"]),
            "    freshness: {state: missing}",
            "    status: Not tested",
        ]
    unmapped = sorted(m for m in prod if not covered[m])
    lines += [
        "summary:",
        "  checks: %d" % len(CHECKS),
        "  status: {pass: 0, fail: 0, not_coded: 0, not_tested: %d, needs_device: 0}" % len(CHECKS),
        "  modules: %d" % len(prod),
        "  modules_without_a_check: %d" % len(unmapped),
        "  unmapped: [" + ", ".join(unmapped) + "]",
        "  limits: Mapped is not tested; a module with a check but no current receipt is untested.",
    ]
    return "\n".join(lines) + "\n"


def main(argv):
    text = render()
    if argv[1:] == ["--check"]:
        if not OUT.exists() or OUT.read_text() != text:
            print(
                f"::warning file={PROJECT}/{OUT.name}::out of date; run " + COMMAND,
                file=sys.stderr,
            )
            return 1
        print("redtest-checklist: up to date")
        return 0
    if argv[1:]:
        print(__doc__, file=sys.stderr)
        return 2
    OUT.write_text(text)
    print("wrote " + OUT.name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

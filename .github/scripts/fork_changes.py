#!/usr/bin/env python3
"""Check FORK-CHANGES.yaml against the real diff from upstream.

Every upstream file this fork edits or deletes must have an entry under
`files:` in FORK-CHANGES.yaml (one line of JSON each), and every entry must
name such a file. A rename counts as a
delete of the upstream name (the new name is a file the fork adds, which
needs no entry). Each entry needs a reason (`why`), and its `change` must match the
diff: `edited` for a changed file, `deleted` or `renamed to ...` for one
that is gone.

Usage: fork_changes.py UPSTREAM_REV (for example FETCH_HEAD after
`git fetch https://github.com/anthropics/rattle.git main`).
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIST = "FORK-CHANGES.yaml"


def cut_off(upstream):
    """True when a shallow clone ends before the commit that HEAD and upstream share."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    # merge-base exits with 1 for "no common commit" and 128 for an error, such as an unknown revision.
    return git("merge-base", upstream, "HEAD").returncode == 1 and \
        git("rev-parse", "--is-shallow-repository").stdout.strip() == "true"


def changed_files(upstream, cwd=ROOT):
    """Upstream paths the fork changed, each with M, T or D."""
    out = subprocess.run(
        ["git", "diff", "--name-status", "-z", "--no-renames", "--diff-filter=MDT", f"{upstream}...HEAD"],
        cwd=cwd, check=True, capture_output=True).stdout.decode()
    fields = [f for f in out.split("\0") if f]
    return {fields[i + 1]: fields[i] for i in range(0, len(fields), 2)}


def rows(text):
    """The entries under `files:`: path -> (change, why)."""
    out, inside = {}, False
    for line in text.splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            inside = line.rstrip() == "files:"
            continue
        if inside and line.strip().startswith("- {"):
            entry = json.loads(line.strip()[2:])
            out[entry["path"]] = (entry.get("change", "").strip(), entry.get("why", "").strip())
    return out


def problems(changed, listed):
    """Each way the list disagrees with the diff, as one message per problem."""
    out = []
    for path in sorted(changed.keys() - listed.keys()):
        out.append(f"{path} differs from upstream but has no row")
    for path in sorted(listed.keys() - changed.keys()):
        out.append(f"{path} has a row but no longer differs from upstream: remove the row")
    for path in sorted(changed.keys() & listed.keys()):
        change, why = listed[path]
        if not why:
            out.append(f"{path} has no reason in its why")
        gone = changed[path] == "D"
        if gone and not re.match(r"(deleted|renamed to)\b", change):
            out.append(f"{path} is gone from the fork, so its change must be 'deleted' or 'renamed to ...', not {change!r}")
        if not gone and change != "edited":
            out.append(f"{path} is changed, so its change must be 'edited', not {change!r}")
    return out


def main(argv):
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    if cut_off(argv[0]):
        print("fork-changes: this clone is shallow, so it has no history in common with upstream: "
              "run `git fetch --unshallow` and try again")
        return 1
    changed = changed_files(argv[0])
    listed = rows((ROOT / LIST).read_text(encoding="utf-8"))
    found = problems(changed, listed)
    for message in found:
        print(f"::error file={LIST}::{message}")
    print(f"fork-changes: {len(changed)} upstream files changed, {len(listed)} rows")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

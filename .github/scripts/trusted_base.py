#!/usr/bin/env python3
"""Fail a PR that touches the trusted base without saying why the change is sound.

The trusted paths are the patterns in .github/CODEOWNERS that name an owner, other than `*`.
A PR that changes a file under one of them must have a `## Soundness`
section in its description with some text that is not a template comment.

CI runs this from the base branch's checkout, so a PR is judged by the
script and the CODEOWNERS list it would change, never by its own copies.

Every owned path belongs to a team, never to one person (GOVERNANCE.md), so the
author is never consulted: a PR is judged by what it changes.

Usage: trusted_base.py BASE_REV HEAD_REV   (PR body in $PR_BODY)
       trusted_base.py --paths FILE...     (print the trusted ones; for tests)
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# The only pattern forms trusted() understands. Anything else would match
# nothing and silently leave its paths untrusted, so it is refused.
FORMS = (
    re.compile(r"^/[^*?\[\]]+/$"),      # /dir/
    re.compile(r"^/[^*?\[\]]*[^/]$"),   # /file
    re.compile(r"^\*\*/[^*?\[\]/]+/?$"),  # **/name or **/dir/
)


class BadPattern(ValueError):
    pass


def patterns(text=None):
    """The trusted patterns: every CODEOWNERS line with an owner, other than `*`
    and the prose lines (comment `# prose`), which the core team may merge but
    which need no `## Soundness` section.

    A line with no owner clears ownership (the auto-merge list). It must come
    before every owned line: GitHub takes the last matching line, so an
    ownerless line after a trusted one would silently untrust its paths.
    """
    if text is None:
        text = (ROOT / ".github/CODEOWNERS").read_text()
    out = []
    seen_owned = False
    for n, line in enumerate(text.splitlines(), 1):
        parts = line.split("#", 1)[0].split()
        if not parts:
            continue
        pat = parts[0]
        if pat == "*":
            if seen_owned or out:
                raise BadPattern(f"CODEOWNERS line {n}: `*` must be the first line")
            continue
        if not any(form.match(pat) for form in FORMS):
            raise BadPattern(f"CODEOWNERS line {n}: {pat!r} is not /dir/, /file or **/name")
        if len(parts) == 1:
            if seen_owned:
                raise BadPattern(f"CODEOWNERS line {n}: ownerless {pat!r} after an owned line "
                                 "would clear the owner of trusted paths under it")
            continue
        seen_owned = True
        if line.split("#", 1)[1:] == [" prose"]:
            continue
        out.append(pat)
    return out


def trusted(path, pats):
    for pat in pats:
        if pat.startswith("**/"):
            part = pat[3:]
            if part.endswith("/"):
                if ("/" + path).find("/" + part) >= 0:
                    return True
            elif path == part or path.endswith("/" + part):
                return True
        elif pat.endswith("/"):
            if path.startswith(pat[1:]):
                return True
        elif path == pat[1:]:
            return True
    return False


def looks_trusted(path, pats):
    """As `trusted`, but `antt/.Cargo` is `antt/.cargo` too, as it is on a disk that sees no difference. And so is a
    link or a file with the name of a trusted folder: a link `antt/.cargo` brings a folder from anywhere."""
    pats = [pat.casefold() for pat in pats]
    return any(trusted(it, pats) for it in (path.casefold(), path.casefold() + "/"))


def owners(path, text=None):
    """The owners GitHub gives path: those of the last CODEOWNERS line matching it."""
    if text is None:
        text = (ROOT / ".github/CODEOWNERS").read_text()
    found = []
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if parts and (parts[0] == "*" or trusted(path, [parts[0]])):
            found = parts[1:]
    return found


def soundness_text(body):
    body = re.sub(r"<!--.*?-->", "", body or "", flags=re.S)
    m = re.search(r"^##\s+Soundness\s*$(.*?)(?=^##\s|\Z)", body, flags=re.M | re.S | re.I)
    return m.group(1).strip() if m else ""


def changed_files(base, head, cwd=ROOT):
    """The files merging head into base changes, or None on a merge conflict.

    Judge the merge itself: a three-dot diff reads from one merge base and,
    with two (a criss-cross history), can hide a file the real merge changes.
    """
    tree = subprocess.run(["git", "merge-tree", "--write-tree", "--no-messages", base, head],
                          cwd=cwd, capture_output=True, text=True)
    if tree.returncode:
        return None
    diff = subprocess.run(["git", "diff", "--name-only", "-z", "--no-renames", base, tree.stdout.split()[0]],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout
    return [f for f in diff.split("\0") if f]


def main(argv):
    try:
        pats = patterns()
    except BadPattern as e:
        print(f"::error file=.github/CODEOWNERS::{e}")
        return 2
    if argv[:1] == ["--paths"]:
        for p in argv[1:]:
            if looks_trusted(p, pats):
                print(p)
        return 0
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    files = changed_files(argv[0], argv[1])
    if files is None:
        print("trusted-base: the PR does not merge cleanly into its base; merge main into it first")
        return 1
    hit = [f for f in files if looks_trusted(f, pats)]
    print(f"trusted-base: {len(files)} files changed, {len(hit)} in the trusted base")
    if not hit:
        return 0
    for f in hit[:50]:
        print(f"  {f}")
    if len(hit) > 50:
        print(f"  ... and {len(hit) - 50} more")
    if soundness_text(os.environ.get("PR_BODY", "")):
        print("trusted-base: the PR explains why the change is sound")
        return 0
    print("::error::This PR changes the trusted base. Add a `## Soundness` section to the PR "
          "description saying why the change is sound (see CONTRIBUTING.md, The trusted base).")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

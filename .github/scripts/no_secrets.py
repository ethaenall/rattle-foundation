#!/usr/bin/env python3
"""Refuse a change that adds a key, token, password or private key file.

Every line a change adds is checked, in every commit of it, not only the
final diff: a key added in one commit and deleted in the next still sits in
the history of the PR. Of a merge commit, what the merge itself would not give
is checked. So are the messages and headers of the commits and the names of new files. Removed lines are never checked, so cleaning up an old
mistake is always allowed.

Two kinds of rule:
  * provider patterns: the shapes of real tokens (GitHub, AWS, Anthropic,
    OpenAI, Google, Slack, Stripe, Discord, npm, Oracle Cloud, private keys);
  * an assignment rule: a name such as API_TOKEN, secret, password or
    account_id given a long literal value mixing letters and digits.
    A value read from the environment (`$X`, `${{ secrets.X }}`) is fine.
    A line that really holds no secret can say so with `not-a-secret`;
    that marker never silences a provider pattern.

A file whose name is a key or an environment file (.env, .dev.vars, *.pem,
id_ed25519, credentials.json, ...) may not be added at all.

CI runs this from the base branch's checkout (trusted-base.yml), so a PR is
judged by the rules it would change, never by its own copy.

Usage: no_secrets.py BASE_REV HEAD_REV   (each commit in BASE..HEAD)
       no_secrets.py --staged            (the index, for tools/hooks/pre-commit)
Exit 1 and a list of FILE:LINE  RULE on a find; the value itself is never printed.
"""
import math
import re
import subprocess
import sys
from pathlib import PurePosixPath

# (`_` is a letter to `\b`, so MY_ghp_... would pass; what may not touch a token is a letter or a digit, except the
# last of an escape: in a string, such as \n, \x20 or \u0022, with the color that a terminal reads after it; in an
# address or a format, such as %3D or %s; in a mail, =3D; in PowerShell, `n)
START = (r"(?:(?<![A-Za-z0-9])|(?P<escape>(?:\\(?:[xu]\{[0-9A-Fa-f]{1,6}\}|N\{[A-Z ]{1,40}\}|x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}"
         r"|[0-7]{1,3}|[A-Za-z])|\x1b|\^\[|%(?:u[0-9A-Fa-f]{4}|[0-9A-Fa-f]{2}|-?[0-9]{0,3}[a-z])|=[0-9A-F]{2}|`[a-z0])"
         r"(?:\[[0-9;:]*[A-Za-z])?))")
PROVIDERS = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY( BLOCK)?-----")),
    ("GitHub token", re.compile(START + r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}(?![A-Za-z0-9])")),
    ("GitHub token", re.compile(START + r"github_pat_[A-Za-z0-9_]{60,}")),
    ("AWS access key", re.compile(START + r"(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])")),
    ("Anthropic key", re.compile(START + r"sk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI key", re.compile(START + r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{40,}")),
    ("Google API key", re.compile(START + r"AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9])")),
    ("Slack token", re.compile(START + r"xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Stripe key", re.compile(START + r"(?:sk|rk)_live_[A-Za-z0-9]{20,}")),
    ("npm token", re.compile(START + r"npm_[A-Za-z0-9]{36}(?![A-Za-z0-9])")),
    ("npm token", re.compile(r"_authToken\s*=\s*[^\s$]{10,}")),
    ("Oracle Cloud user id", re.compile(START + r"ocid1\.(?:user|tenancy|credential)\.oc1\.[a-z0-9-]*\.[a-z0-9]{40,}")),
    ("Discord token", re.compile(START + r"[MNO][A-Za-z0-9_-]{23,25}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,38}(?![A-Za-z0-9])")),
]

NAME = (r"(?:api[_-]?key|api[_-]?token|auth[_-]?token|auth[_-]?key|access[_-]?key|access[_-]?token|"
        r"secret|password|passwd|private[_-]?key|client[_-]?secret|account[_-]?id|bearer)")
ASSIGN = re.compile(r"(?i)" + NAME + r"[A-Za-z0-9_]{0,64}[\"']?\s*(?::=|=|:)\s*[\"']?([A-Za-z0-9_\-+/=.]{20,})")
PLACEHOLDER = re.compile(r"(?i)example|placeholder|changeme|your|dummy|redacted|xxxx|0000|1234|abcd")
ALLOW = "not-a-secret"

KEY_FILES = {".dev.vars", ".netrc", ".pypirc", "credentials.json", "service-account.json",
             "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}
KEY_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".ppk", ".tfvars", ".asc")
ENV_OK = (".example", ".sample", ".template")


def entropy(s):
    return -sum(c / len(s) * math.log2(c / len(s)) for c in (s.count(ch) for ch in set(s)))


def discord_shaped(m):
    """The Discord shape also fits dotted names (Foo.LieHom.to_bar): a real token has digits."""
    a, _, c = m.group(0)[len(m["escape"] or ""):].split(".")
    return any(ch.isdigit() for ch in a) and any(ch.isdigit() for ch in c)


def line_finds(text):
    """The rule names a single added line breaks."""
    if "\0" in text:
        # Of UTF-16, which some editors on Windows write, the first leaves the letters; the second parts a key from
        # a letter beyond a NUL. The others take the letters of one byte order alone: next to them, a half of a letter
        # of another script can look like one of the key.
        ways = [text.replace("\0", ""), text.replace("\0", " ")]
        for pair in ("[\t -~]\0", "\0[\t -~]"):
            ways.append(" ".join(run.replace("\0", "") for run in re.findall(f"(?:{pair}){{8,}}", text)))
        return sorted({rule for way in ways for rule in line_finds(way)})
    found = []
    for name, pat in PROVIDERS:
        for m in pat.finditer(text):
            if name == "Discord token" and not discord_shaped(m):
                continue
            # C:\ask-somebody-who-knows... is a path and not \a with a key: 40 letters of a key are of all three kinds.
            if name == "OpenAI key" and m["escape"] and not all(re.search(k, m[0][len(m["escape"]) + 3:]) for k in ("[0-9]", "[a-z]", "[A-Z]")):
                continue
            found.append(name)
            break
    if ALLOW not in text:
        for m in ASSIGN.finditer(text):
            v = m.group(1)
            if (any(c.isdigit() for c in v) and any(c.isalpha() for c in v)
                    and not PLACEHOLDER.search(v) and entropy(v) >= 3.5):
                found.append("secret assigned a literal")
                break
    return found


def file_find(path):
    """Why a newly added path may not be added, or None."""
    p = PurePosixPath(path)
    name = p.name.lower()
    if ".oci" in p.parts or ".wrangler" in p.parts or ".ssh" in p.parts:
        return "key folder"
    if name in KEY_FILES:
        return "key file"
    if name.startswith(".env") and not name.endswith(ENV_OK):
        return "environment file"
    if name.endswith(KEY_SUFFIXES):
        return "key file"
    return None


def named(header):
    """The path in what follows `diff --git `: the same name twice, quoted as in C if a character is odd."""
    name = header[(len(header) + 1) // 2:]
    if name.startswith('"'):
        name = re.sub(rb"\\([0-7]{3}|.)", lambda m: bytes([int(m[1], 8)]) if len(m[1]) == 3 else
                      {b"t": b"\t", b"n": b"\n", b"r": b"\r"}.get(m[1], m[1]), name[1:-1].encode()).decode("utf-8", "replace")
    return name.removeprefix("b/")


def scan_patch(patch):
    """[(commit, path, line, rule)] for a `git log -p`/`git diff` text with -U0. How many lines a hunk has is
    in its first line, so nothing that a file holds can pass for a line of git's own."""
    out = []
    commit, path, new, lineno, removed, added = "", None, False, 0, 0, 0
    for raw in patch.split("\n"):
        if removed and raw.startswith("-"):
            removed -= 1
        elif added and raw.startswith("+"):
            for rule in line_finds(raw[1:]):
                out.append((commit, path, lineno, rule))
            lineno, added = lineno + 1, added - 1
        elif raw.startswith("commit:"):
            commit = raw[7:15]
        elif raw.startswith("diff --git "):
            path = named(raw[11:])
        elif raw.startswith("new file mode"):
            if why := file_find(path):
                out.append((commit, path, 0, why))
            for rule in line_finds(path):
                out.append((commit, path, 0, rule))
        elif m := re.match(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", raw):
            removed, lineno, added = int(m[1] or 1), int(m[2]), int(m[3] or 1)
    return out


def scan_messages(span):
    """[(commit, where, line, rule)] for all that each commit of `span` says besides its files: the author, the
    committer, any other header, and the message, also after a NUL, where `git log` stops."""
    out = []
    names = git("rev-list", "--reverse", span)
    raw = subprocess.run(["git", "cat-file", "--batch"], check=True, capture_output=True, input=names.encode()).stdout
    at = 0
    while at < len(raw):
        end = raw.index(b"\n", at)
        commit, _, size = raw[at:end].decode().split()
        text = raw[end + 1:end + 1 + int(size)].decode("utf-8", "replace")
        at = end + 1 + int(size) + 1
        header, _, message = text.partition("\n\n")
        for where, part in (("(the commit's header)", header), ("(the commit's message)", message)):
            for n, line in enumerate(part.split("\n"), 1):
                out += [(commit[:8], where, n, rule) for rule in line_finds(line)]
    return out


def scan_wide_merges(span, base):
    """The finds in merges of three parents or more, for which git has no `--remerge-diff`: what such a merge
    adds is what it has and none of its parents has."""
    out = []
    for line in git("rev-list", "--min-parents=3", "--parents", span).splitlines():
        commit, *parents = line.split()
        each = [scan_patch(git("diff", *base, parent, commit)) for parent in parents]
        out += [(commit[:8], *find[1:]) for find in each[0] if all(find in other for other in each[1:])]
    return out


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout.decode("utf-8", "replace")


def main(argv):
    # `--text`: git shows no line of a file that it takes for binary, which a .gitattributes can ask for too.
    base = ["--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--text", "--src-prefix=a/",
            "--dst-prefix=b/", "-U0", "--diff-filter=AMT"]
    more = []
    if argv == ["--staged"]:
        patch = git("diff", "--cached", *base)
    elif len(argv) == 2:
        span = f"{argv[0]}..{argv[1]}"
        patch = git("log", "-p", "--remerge-diff", "--reverse", "--format=commit:%H", *base, span)
        more = scan_messages(span) + scan_wide_merges(span, base)
    else:
        print(__doc__, file=sys.stderr)
        return 2
    finds = scan_patch(patch) + more
    for commit, path, line, rule in finds:
        path = "".join(c if c.isprintable() else "?" for c in path)  # a name can hold a line of its own
        if line_finds(path):
            path = "(a file whose name holds a key)"
        where = f"{path}:{line}" if line else path
        print(f"{commit + ' ' if commit else ''}{where}  {rule}")
    if finds:
        print("no_secrets: this change adds what looks like a key. Take it out of every commit, "
              "rotate the key if it was ever pushed, and read it from the environment instead. "
              "If a line truly holds no secret, mark it `not-a-secret`.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

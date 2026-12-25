# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The rules of the task system as plain functions: no network, no clock, nothing to mock.

Text that a stranger wrote comes in as `str` and goes out as data: commands, a list of files, a
list of parts to split into. Nothing here runs it, and nothing here trusts a comment that the bot
did not write (the hidden state is read only from a comment of the bot, which the caller checks).
"""
import fnmatch
import hashlib
import json
import re
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_TEXT = 20000          # characters of a comment that are read at all
MAX_FILES = 30            # paths of one task
MAX_PATH = 200
MAX_TITLE = 120
LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
ZWSP = "\u200b"


def load_config(path=None):
    return json.loads(Path(path or HERE / "config.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- time

def parse_time(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def iso(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day(moment):
    return iso(moment)[:10]


# ---------------------------------------------------------------- commands

Command = namedtuple("Command", "name arg rest")
WORDS = {"claim": "claim", "release": "release", "unclaim": "release", "release-assignment": "release",
         "assign": "assign", "split": "split"}
# Git Bash turns a leading `/claim` into `C:/Program Files/Git/claim` before gh sends it.
MANGLED = re.compile(r"^[A-Za-z]:[\\/](?:[^\r\n]*?[\\/])?Git[\\/](?=[a-z])", re.I)
RUSTBOT = re.compile(r"^@rustbot[\s:,]+(?=[a-z])", re.I)


def parse_command(body):
    """The command a comment starts with, or None. Only the first line counts."""
    text = (body or "")[:MAX_TEXT].lstrip("\ufeff \t\r\n")
    first, _, rest = text.partition("\n")
    first = first.strip()
    if first.startswith("/"):
        first = first[1:]
    elif RUSTBOT.match(first):
        first = RUSTBOT.sub("", first, count=1)
    elif MANGLED.match(first):
        first = MANGLED.sub("", first, count=1)
    else:
        return None
    word, _, arg = first.partition(" ")
    word = word.strip().lower()
    if word not in WORDS:
        return None
    return Command(WORDS[word], arg.strip(), rest)


def lease_arg(arg, default, longest):
    """`3d` or `3` -> days, never above the longest lease. None when the text is not a lease."""
    m = re.fullmatch(r"(\d{1,3})\s*(?:d|days?)?", arg.strip().lower())
    if not m:
        return None
    return max(1, min(int(m.group(1)), longest))


def target_login(arg):
    m = re.fullmatch(r"@([A-Za-z0-9-]{1,39})", arg.strip())
    return m.group(1) if m and LOGIN.match(m.group(1)) else None


# ---------------------------------------------------------------- hostile text

def strip_html_comments(text):
    """The text without its HTML comments; one that is never closed hides the rest. One pass, whatever the text."""
    out, at = [], 0
    while True:
        a = text.find("<!--", at)
        if a < 0:
            out.append(text[at:])
            return "".join(out)
        out.append(text[at:a])
        b = text.find("-->", a + 4)
        if b < 0:
            return "".join(out)
        at = b + 3


def printable(text):
    """Text of a stranger for a terminal: what could move its cursor or color it, or hide text, is shown as an escape."""
    return "".join(ch if ch.isprintable() else ch.encode("unicode_escape").decode("ascii") for ch in str(text))


def defang(text, limit=MAX_TITLE, markdown=True):
    """One line that cannot ping, link, close or hide anything when the bot repeats it. An issue's title and what is
    between backticks are not Markdown: there `&amp;` would be shown as it is."""
    t = re.sub(r"\s+", " ", str(text)).strip().replace("`", "'")
    if markdown:
        t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = t.replace("\\", "\\" + ZWSP)  # GH\-12 is GH-12 in Markdown
    # GitHub links a commit's id, also one cut to seven digits. What follows it doesn't matter, as the text may be cut
    # there. A date or a word can be one too, and looks the same with the mark in it (`clean_path` takes it out).
    t = re.sub(r"(?ai)(?<![0-9a-z])[0-9a-f]{7,}", lambda m: ZWSP.join(re.findall(".{1,6}", m[0])), t)
    t = re.sub(r"@(?=[A-Za-z0-9_])", "@" + ZWSP, t)
    t = re.sub(r"(?ai)(#|(?<![a-z0-9])GH-)(?=[0-9])", r"\1" + ZWSP, t)
    t = re.sub(r"(?i)github\.com", "github" + ZWSP + ".com", t)
    t = re.sub(r"\](?=[(\[])", "]" + ZWSP, t)  # [text](url) and [text][name]
    t = re.sub(r"(?i)(:(?=//)|www(?=\.))", r"\1" + ZWSP, t)  # an address that GitHub makes a link
    return t[:limit]


# ---------------------------------------------------------------- files

NO_FILES = {"none", "n/a", "na", "-", "tbd", "unknown", "?"}


def clean_path(raw):
    # What `defang` made of it, in the issue of a split part. (Not `html.unescape`: `a&copy.md` is a name.)
    raw = raw.replace(ZWSP, "").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    p = raw.strip().strip("`*_\"'()[]").replace("\\", "/")
    p = re.sub(r"^(\./)+", "", p).lstrip("/")
    if not p or p.lower() in NO_FILES or len(p) > MAX_PATH or ".." in p.split("/"):
        return None
    return p


def split_paths(value):
    out = []
    for raw in re.split(r"[,\s]+", value):
        p = clean_path(raw)
        if p and p not in out:
            out.append(p)
    return out[:MAX_FILES]


def parse_files(body):
    """The paths in a `Files:` line, or under a `### Files` heading. HTML comments are not text."""
    lines = strip_html_comments((body or "")[:MAX_TEXT * 2]).splitlines()
    found, under = [], False
    for line in lines:
        line = " ".join(line.split())        # one blank at most, so that no pattern below can try them in many ways
        m = re.match(r"^\s*(?:[-*]\s*)?\**\s*files\s*:?\s*\**\s*:?\s*(.*)$", line, re.I)
        if m and not under and re.match(r"^\s*(?:[-*]\s*)?\**\s*files\s*\**\s*:", line, re.I):
            found += split_paths(m.group(1))
            continue
        if re.match(r"^#{1,6}\s*files\s*$", line, re.I):
            under = True
            continue
        if under:
            if line.startswith("#"):
                under = False
            elif line.strip():
                found += split_paths(line)
    out = []
    for p in found:
        if p not in out:
            out.append(p)
    return out[:MAX_FILES]


def _one_overlap(a, b):
    a, b = a.rstrip("/"), b.rstrip("/")
    if not a or not b:
        return False
    if a == b or b.startswith(a + "/") or a.startswith(b + "/"):
        return True
    return fnmatch.fnmatchcase(b, a) or fnmatch.fnmatchcase(a, b)


def shared_paths(wanted, other):
    """The paths of `other` that touch a path of `wanted`: same file, a folder above or below, or a glob."""
    return [o for o in other if any(_one_overlap(w, o) for w in wanted)]


# ---------------------------------------------------------------- issue references

def closes(text, repo=None, cap=5):
    """Issue numbers a pull request text promises to close. Other repositories do not count."""
    out = []
    for m in re.finditer(r"(?i)\b(?:fix(?:e[sd])?|close[sd]?|resolve[sd]?)\b:?\s+(?:([\w.-]+/[\w.-]+))?#(\d{1,9})(?!\d)", strip_html_comments(text or "")[:MAX_TEXT]):
        if m.group(1) and (repo is None or m.group(1).lower() != repo.lower()):
            continue
        n = int(m.group(2))
        if n not in out:
            out.append(n)
    return out[:cap]


# ---------------------------------------------------------------- the hidden state

STATE = re.compile(r"<!-- tasks:state (\{[^\n]*?\}) -->")


def encode_state(state):
    raw = json.dumps(state, sort_keys=True, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<!-- tasks:state {raw} -->"


def decode_state(text):
    """The state in a bot comment, or None. The last marker wins; anything that is not well formed is nothing."""
    found = STATE.findall(text or "")
    if not found:
        return None
    try:
        s = json.loads(found[-1])
        holder = s.get("holder")
        if s.get("v") != 1 or not (holder is None or (isinstance(holder, str) and LOGIN.match(holder))):
            return None
        if holder is not None:
            parse_time(s["since"])
            if not isinstance(s.get("lease"), int) or not 1 <= s["lease"] <= 365:
                return None
            if s.get("reminded") is not None:
                parse_time(s["reminded"])
            if s.get("pr") is not None and not isinstance(s["pr"], int):
                return None
        return s
    except (ValueError, KeyError, TypeError):
        return None


def new_state(holder, now, lease, pr=None):
    return {"v": 1, "holder": holder, "since": iso(now), "lease": lease, "reminded": None, "pr": pr}


FREE_STATE = {"v": 1, "holder": None}


# ---------------------------------------------------------------- leases

def grace(state, cfg):
    return min(cfg["grace_days"], state["lease"])


def lease_step(state, last_seen, now, cfg):
    """What a quiet claim needs now: 'ok', 'remind' or 'free', and the day it will be freed.

    `last_seen` is the newest sign of life; the claim itself counts as one."""
    since = parse_time(state["since"])
    last = max(last_seen, since) if last_seen else since
    reminded = parse_time(state["reminded"]) if state.get("reminded") else None
    if reminded and last > reminded:
        reminded = None                      # they came back: the reminder is spent
    if reminded is None:
        due = last + timedelta(days=state["lease"])
        return ("remind" if now >= due else "ok"), due + timedelta(days=grace(state, cfg)), None
    free_at = reminded + timedelta(days=grace(state, cfg))
    return ("free" if now >= free_at else "ok"), free_at, reminded


def free_on(state, last_seen, now, cfg):
    """The day this claim is freed if it stays quiet."""
    since = parse_time(state["since"])
    last = max(last_seen, since) if last_seen else since
    reminded = parse_time(state["reminded"]) if state.get("reminded") else None
    if reminded and last <= reminded:
        return reminded + timedelta(days=grace(state, cfg))
    return last + timedelta(days=state["lease"] + grace(state, cfg))


def limit_for(merged, member, cfg):
    if member:
        return cfg["member_claims"]
    best = 1
    for row in cfg["limits"]:
        if merged >= row["merged"]:
            best = row["claims"]
    return best


# ---------------------------------------------------------------- split lists

Part = namedtuple("Part", "title files after size")
SIZES = ("small", "medium", "large")


def digest(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def parse_parts(rest, cfg):
    """(parts, error). One part to a line: `- title | files: a/, b/ | after: 1, #45 | size: small`."""
    parts = []
    for raw in (rest or "")[:MAX_TEXT].splitlines():
        line = raw.strip()
        if not line or line.startswith("```") or line.startswith("~~~"):
            continue
        line = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", line)
        if not line:
            continue
        fields = [f.strip() for f in line.split("|")]
        title = re.sub(r"\s+", " ", fields[0])
        if not title or len(title) > MAX_TITLE:
            return None, f"part {len(parts) + 1}: the title must be 1 to {MAX_TITLE} characters"
        files, after, size = [], [], None
        for f in fields[1:]:
            key, _, value = f.partition(":")
            key = key.strip().lower()
            if key == "files":
                files = split_paths(value)
            elif key == "after":
                for tok in re.split(r"[,\s]+", value.strip()):
                    if not tok:
                        continue
                    if re.fullmatch(r"#\d{1,9}", tok):
                        after.append(("issue", int(tok[1:])))
                    elif re.fullmatch(r"\d{1,3}", tok) and 1 <= int(tok) <= len(parts):
                        after.append(("part", int(tok)))
                    else:
                        return None, f"part {len(parts) + 1}: `after: {defang(tok, 40)}` must name an earlier part or an issue like #45"
            elif key == "size":
                if value.strip().lower() not in SIZES:
                    return None, f"part {len(parts) + 1}: size must be small, medium or large"
                size = value.strip().lower()
            else:
                return None, f"part {len(parts) + 1}: I do not know the field `{defang(key, 20)}`; use files, after or size"
        parts.append(Part(title, files, after, size))
        if len(parts) > cfg["split_max"]:
            return None, f"at most {cfg['split_max']} parts at a time"
    if not parts:
        return None, "the list is empty; put one part on each line after `/split`"
    return parts, None

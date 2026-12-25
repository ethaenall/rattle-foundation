# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The task bot: take, release, assign and split issues, and keep the leases honest.

State lives on GitHub: the assignee says WHO holds a task; one status comment of the bot, with a
hidden machine-readable line, says since when and for how long; the label `claimed` is for search.
Every step re-reads the live issue before it writes, and every command is processed from the
issue's own comment list in the order of the comment ids, so the first comment wins whatever order
the workflow runs happen to start in (GitHub does not promise first in, first out). A command is
done when the bot has put a reaction on it; the scheduled run finds the ones that have none.
"""
import re
import time
from datetime import datetime, timedelta, timezone

import api
import free
import rules

MEMBERS = {"OWNER", "MEMBER", "COLLABORATOR"}
STATUS_FREE = "Free. Comment `/claim` to take it."
PENDING = re.compile(r"<!-- tasks:pending by=([A-Za-z0-9-]+) cid=(\d+) sum=([0-9a-f]+) -->")


class Refusal(Exception):
    """A command that cannot be done: the text says why, and what to do next."""


class Bot:
    def __init__(self, client, cfg=None, now=None, log=print, pause=time.sleep):
        self.c, self.cfg = client, cfg or rules.load_config()
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.log, self.pause = log, pause
        self.errors = []
        self._merged, self._prs, self._files, self._tasks = {}, None, {}, None

    # ------------------------------------------------------------ reading

    def now(self):
        return self._now()

    def issue(self, n):
        return self.c.get(f"/issues/{n}")

    def comments(self, n):
        return self.c.paged(f"/issues/{n}/comments")

    def prs(self):
        if self._prs is None:
            self._prs = self.c.paged("/pulls", state="open")
        return self._prs

    def pr_files(self, number):
        if number not in self._files:
            self._files[number] = [f["filename"] for f in self.c.paged(f"/pulls/{number}/files")]
        return self._files[number]

    def merged(self, who):
        if who not in self._merged:
            self._merged[who] = self.c.count(f"is:pr is:merged author:{who}")
        return self._merged[who]

    def is_bot(self, user):
        return (user or {}).get("type") == "Bot" or str((user or {}).get("login", "")).endswith("[bot]")

    def by_bot(self, comment):
        u = comment.get("user") or {}
        return u.get("login") == self.cfg["bot_login"] and u.get("type") == "Bot"

    def state_of(self, comments):
        """(state, the bot's status comment). Only a comment of the bot is believed; the oldest wins."""
        for c in sorted(comments, key=lambda c: c["id"]):
            if self.by_bot(c):
                s = rules.decode_state(c.get("body", ""))
                if s is not None:
                    return s, c
        return None, None

    def holder_of(self, v, state):
        """The assignee is the truth about who; the state only adds since when and for how long."""
        if not v["assignees"]:
            return None
        return state["holder"] if state and state.get("holder") in v["assignees"] else v["assignees"][0]

    def acked(self, comment):
        reactions = self.c.paged(f"/issues/comments/{comment['id']}/reactions")
        return [r["content"] for r in reactions if (r.get("user") or {}).get("login") == self.cfg["bot_login"]]

    # ------------------------------------------------------------ writing

    def reply(self, n, to_id, text, comments):
        marker = f"<!-- tasks:reply to={to_id} -->"
        if any(self.by_bot(c) and marker in c.get("body", "") for c in comments):
            return
        self.c.post(f"/issues/{n}/comments", {"body": f"{text}\n\n{marker}"})

    def react(self, comment, content):
        self.c.post(f"/issues/comments/{comment['id']}/reactions", {"content": content})

    def render(self, state):
        if not state or not state.get("holder"):
            return f"{STATUS_FREE}\n\n{rules.encode_state(rules.FREE_STATE)}"
        h = state["holder"]
        lines = [f"Held by [{h}](https://github.com/{h}) since {state['since'][:10]}."
                 + (f" Linked pull request: #{state['pr']}." if state.get("pr") else "")]
        if state.get("reminded"):
            lines.append(f"A reminder went out on {state['reminded'][:10]}. Without news here or on the pull request it is freed {rules.grace(state, self.cfg)} days later.")
        else:
            lines.append(f"It is freed after {state['lease']} quiet days and a reminder. A comment of the holder here, or a push or comment on their pull request, counts as news.")
        lines.append("`/release` gives it back.")
        if state.get("files") is False:
            lines.append("There is no `Files:` line in the issue, so overlap with other work cannot be checked.")
        return "\n\n".join(lines) + "\n\n" + rules.encode_state({k: v for k, v in state.items() if k != "files"})

    def write_state(self, n, comments, state):
        body = self.render(state)
        _, sc = self.state_of(comments)
        if sc is None:
            comments.append(self.c.post(f"/issues/{n}/comments", {"body": body}))
        elif sc.get("body") != body:
            self.c.patch(f"/issues/comments/{sc['id']}", {"body": body})
            sc["body"] = body

    def put_on(self, n, who):
        """Make `who` the only assignee. GitHub drops a login it cannot assign without an error, so check."""
        cur = [a["login"] for a in self.issue(n).get("assignees", [])]
        others = [a for a in cur if a != who]
        if others:
            self.c.delete(f"/issues/{n}/assignees", {"assignees": others})
        done = self.c.post(f"/issues/{n}/assignees", {"assignees": [who]})
        if who not in [a["login"] for a in done.get("assignees", [])]:
            raise Refusal(f"GitHub cannot assign {who} here: only members and people who commented on the issue can be assigned.")

    def take_off(self, n, comments):
        cur = [a["login"] for a in self.issue(n).get("assignees", [])]
        if cur:
            self.c.delete(f"/issues/{n}/assignees", {"assignees": cur})
        try:
            self.c.delete(f"/issues/{n}/labels/{self.cfg['claim_label']}")
        except api.ApiError as e:
            if e.status != 404:
                raise
        self.write_state(n, comments, rules.FREE_STATE)

    def give(self, n, comments, who, lease, pr=None, files=True):
        self.put_on(n, who)
        state = rules.new_state(who, self.now(), lease, pr)
        state["files"] = files            # only for the text; never stored
        self.write_state(n, comments, state)
        self.c.post(f"/issues/{n}/labels", {"labels": [self.cfg["claim_label"]]})

    # ------------------------------------------------------------ facts about a claim

    def last_seen(self, n, holder, comments, state):
        times = [rules.parse_time(c["created_at"]) for c in comments
                 if (c.get("user") or {}).get("login") == holder and not self.by_bot(c)]
        linked = state.get("pr") if state else None
        for p in self.prs():
            says = n in rules.closes((p.get("body") or "") + "\n" + (p.get("title") or ""), self.c.repo)
            if p["user"]["login"] == holder and (says or p["number"] == linked):
                times.append(rules.parse_time(p["updated_at"]))
        return max(times) if times else None

    def free_on(self, n, holder, comments, state):
        return rules.free_on(state, self.last_seen(n, holder, comments, state), self.now(), self.cfg)

    def suggest(self, v):
        area = v["area"][0] if v["area"] else None
        got = free.free_tasks(self.c, self.cfg, self.now(), area=area, limit=self.cfg["suggestions"], exclude={v["number"]}, prs=self.prs())
        if not got and area:
            got = free.free_tasks(self.c, self.cfg, self.now(), limit=self.cfg["suggestions"], exclude={v["number"]}, prs=self.prs())
        return got

    def more(self, v):
        got = self.suggest(v)
        if not got:
            return ""
        return " Free tasks" + (f" in {v['area'][0]}" if v["area"] else "") + ": " + ", ".join(f"#{t['number']} ({rules.defang(t['title'], 50)})" for t in got) + "."

    def tasks_held(self):
        if self._tasks is None:
            seen = {}
            for r in self.c.paged("/issues", state="open", labels=self.cfg["claim_label"]) + self.c.paged("/issues", state="open", assignee="*"):
                if "pull_request" not in r:
                    seen[r["number"]] = r
            self._tasks = list(seen.values())
        return self._tasks

    def overlaps(self, v, who, covering):
        """Lines naming the held tasks and open pull requests that touch the same files. Warnings only."""
        out = []
        if not v["files"]:
            return out
        for r in self.tasks_held():
            o = free.view(r, self.cfg)
            if o["number"] == v["number"] or who in o["assignees"]:
                continue
            hit = rules.shared_paths(v["files"], o["files"])
            if hit:
                out.append(f"task #{o['number']} (held by {', '.join(o['assignees']) or 'a claim'}) on `{rules.defang(hit[0], 80, markdown=False)}`")
        for p in self.prs()[: self.cfg["overlap_pr_limit"]]:
            if p["user"]["login"] == who or p["number"] in covering:
                continue
            hit = rules.shared_paths(v["files"], self.pr_files(p["number"]))
            if hit:
                out.append(f"pull request #{p['number']} by {p['user']['login']} on `{rules.defang(hit[0], 80, markdown=False)}`")
        return out

    def refuse_if_closed(self, v, who):
        if v["state"] != "open":
            raise Refusal(f"@{who} #{v['number']} is closed, so there is nothing to take.")

    def refuse_if_tracking(self, v, who):
        if v["tracking"]:
            kids = [k for k in self.c.paged(f"/issues/{v['number']}/sub_issues") if k["state"] == "open"][:3]
            pick = (" Take one of its parts: " + ", ".join(f"#{k['number']}" for k in kids) + ".") if kids else " Ask a member to `/split` it into parts."
            raise Refusal(f"@{who} #{v['number']} is a tracking issue, too big for one person.{pick}")

    # ------------------------------------------------------------ commands

    def do_claim(self, raw, comments, c, cmd, member):
        who, n = c["user"]["login"], raw["number"]
        v = free.view(raw, self.cfg)
        self.refuse_if_closed(v, who)
        self.refuse_if_tracking(v, who)
        if cmd.arg.startswith("@"):
            raise Refusal(f"@{who} `/claim` takes the task for yourself. A member gives it to someone else with `/assign @name`.")
        lease = rules.lease_arg(cmd.arg, self.cfg["lease_days"], self.cfg["lease_days"]) or self.cfg["lease_days"]
        state, _ = self.state_of(comments)
        holder = self.holder_of(v, state)
        if holder == who:
            keep = state if state and state.get("holder") == who else rules.new_state(who, self.now(), lease)
            self.write_state(n, comments, {**keep, "lease": lease, "files": bool(v["files"])})
            return None
        if holder:
            if state and state.get("holder") == holder and self.free_on(n, holder, comments, state) <= self.now():
                self.take_off(n, comments)           # its lease ran out and the scheduled run has not come yet
            else:
                until = rules.day(self.free_on(n, holder, comments, state)) if state and state.get("holder") == holder else None
                when = f"until {until} if it stays quiet" if until else "for now"
                raise Refusal(f"@{who} #{n} is held by [{holder}](https://github.com/{holder}) {when}. Ask there if you can share the work, or pick another." + self.more(v))
        if v["has_blockers"]:
            bl = free.blockers(self.c, n)
            if bl:
                raise Refusal(f"@{who} #{n} waits for " + ", ".join(f"#{b} ({why})" for b, why in bl) + ". A blocker closed as not planned does not count as done." + self.more(v))
        covering = free.pr_covers(self.prs(), self.cfg, self.now(), self.c.repo).get(n, [])
        for p in self.prs():
            if p["number"] in covering and p["user"]["login"] != who:
                raise Refusal(f"@{who} pull request #{p['number']} by {p['user']['login']} already says it fixes #{n}. Say hello there, or pick another." + self.more(v))
        mine, allowed = self.held_and_allowed(who, n, member)
        if len(mine) >= allowed:
            raise Refusal(f"@{who} you hold " + ", ".join(f"#{m}" for m in mine[:5]) + f" and the limit for you is {allowed}. Finish one or `/release` it, then claim again." + self.more(v))
        near = self.overlaps(v, who, covering)
        self.give(n, comments, who, lease, files=bool(v["files"]))
        if near:
            return f"@{who} it is yours. Heads up, this is only a warning and the claim stands: the same files are in " + "; ".join(near[:5]) + ". Talk to them before you start."
        return None

    def held_and_allowed(self, who, n, member):
        """The other tasks that `who` holds, and how many they may hold."""
        mine = [r["number"] for r in self.c.paged("/issues", state="open", assignee=who) if "pull_request" not in r and r["number"] != n]
        return mine, rules.limit_for(self.merged(who), member, self.cfg)

    def over_limit(self, who, n, member):
        mine, allowed = self.held_and_allowed(who, n, member)
        return len(mine) >= allowed

    def do_release(self, raw, comments, c, cmd, member):
        who, n = c["user"]["login"], raw["number"]
        v = free.view(raw, self.cfg)
        state, _ = self.state_of(comments)
        holder = self.holder_of(v, state)
        if not holder:
            raise Refusal(f"@{who} nobody holds #{n}, so there is nothing to release.")
        if holder != who and not member:
            raise Refusal(f"@{who} #{n} is held by {holder}. Only they or a member can release it.")
        self.take_off(n, comments)
        return None

    def do_assign(self, raw, comments, c, cmd, member):
        who, n = c["user"]["login"], raw["number"]
        v = free.view(raw, self.cfg)
        if not member:
            raise Refusal(f"@{who} only a member can give a task to someone else. `/claim` takes it for you.")
        target = rules.target_login(cmd.arg)
        if not target:
            raise Refusal(f"@{who} write `/assign @name` with one login.")
        self.refuse_if_closed(v, who)
        self.refuse_if_tracking(v, who)
        self.give(n, comments, target, self.cfg["lease_days"], files=bool(v["files"]))
        return None

    def do_split(self, raw, comments, c, cmd, member):
        who, n = c["user"]["login"], raw["number"]
        v = free.view(raw, self.cfg)
        self.refuse_if_closed(v, who)
        state, _ = self.state_of(comments)
        holder = self.holder_of(v, state)
        words = cmd.arg.split()
        origin, rest, keep = c, cmd.rest, None
        if words[:1] == ["confirm"]:
            if not member:
                raise Refusal(f"@{who} only a member can confirm a split.")
            origin, rest = self.pending_split(comments, who)
        elif words[:1] == ["keep"] and len(words) == 2 and words[1].isdigit():
            keep = int(words[1])
        elif words:
            raise Refusal(f"@{who} write `/split` or `/split keep 2`, then one part on each line.")
        parts, err = rules.parse_parts(rest, self.cfg)
        if err:
            raise Refusal(f"@{who} {err}.\n\nOne part to a line, after `/split`:\n\n    - title | files: a/, b/ | after: 1 | size: small")
        if keep is not None and not (1 <= keep <= len(parts) and (holder == who or member)):
            raise Refusal(f"@{who} `keep` takes the number of one part, and only the holder or a member may use it.")
        # A holder too: whoever claims, splits and claims again would otherwise fill the list with issues.
        if origin is c and not (member or self.merged(who) >= self.cfg["split_min_merged"]):
            self.reply(n, c["id"], f"@{who} a split by someone with no merged pull request needs a member to confirm it. A member writes `/split confirm` here, and I make {len(parts)} parts.\n\n<!-- tasks:pending by={who} cid={c['id']} sum={rules.digest(cmd.rest)} -->", comments)
            self.react(c, "eyes")
            return "wait"
        made = self.make_parts(raw, origin, parts)
        text = f"Split #{n} into " + ", ".join(f"#{m['number']}" for m in made) + "."
        waits = [f"#{made[i]['number']} waits for " + ", ".join(f"#{made[r - 1]['number']}" if k == "part" else f"#{r}" for k, r in p.after)
                 for i, p in enumerate(parts) if p.after]
        if waits:
            text += " " + "; ".join(waits) + "."
        if holder:
            self.take_off(n, comments)
            if keep is not None:
                k = made[keep - 1]["number"]
                try:
                    self.give(k, self.comments(k), holder, self.cfg["lease_days"], files=bool(parts[keep - 1].files))
                    text += f" #{k} stays with {holder}."
                except Refusal:                  # GitHub only assigns people who commented on an issue, and nobody has yet
                    text += f" #{k} is yours, {holder}: comment `/claim` there to take it."
        if origin is not c:
            self.react(origin, "+1")
        self.reply(n, c["id"], text, comments)
        return None

    def pending_split(self, comments, who):
        pend = None
        for b in sorted(comments, key=lambda x: x["id"]):
            if self.by_bot(b) and PENDING.search(b.get("body", "")):
                pend = b
        m = PENDING.search(pend["body"]) if pend else None
        if not m:
            raise Refusal(f"@{who} there is no split waiting for a member.")
        origin = self.c.get(f"/issues/comments/{m.group(2)}")
        if origin["user"]["login"] != m.group(1) or "+1" in self.acked(origin):
            raise Refusal(f"@{who} that split is already done. Ask for `/split` again if you need another.")
        cmd = rules.parse_command(origin.get("body", ""))
        if not cmd or cmd.name != "split" or rules.digest(cmd.rest) != m.group(3):
            raise Refusal(f"@{who} the list changed after the member was asked. Post `/split` again.")
        return origin, cmd.rest

    def blocker(self, ref, who):
        """The issue that a part waits for, or a refusal: there may be none of that number, or a pull request."""
        try:
            found = self.issue(ref)
        except api.ApiError as e:
            if e.status in (404, 410):
                raise Refusal(f"@{who} `after: #{ref}`: there is no issue with that number.") from e
            raise
        if "pull_request" in found:
            raise Refusal(f"@{who} `after: #{ref}`: that is a pull request. Name an issue.")
        return found

    def make_parts(self, raw, origin, parts):
        """Create the parts, link each as a sub-issue, and the `after` ones as blocked by. Safe to run again:
        a part is found by the hidden line in its body, so a run that stopped halfway finishes the rest."""
        n, cid = raw["number"], origin["id"]
        total = (raw.get("sub_issues_summary") or {}).get("total") or 0
        if total + len(parts) > 100:
            raise Refusal(f"@{origin['user']['login']} an issue can have 100 sub-issues, and #{n} has {total}.")
        for ref in sorted({r for p in parts for k, r in p.after if k == "issue"}):    # before the first part is made
            self.blocker(ref, origin["user"]["login"])
        linked = {s["number"]: s for s in self.c.paged(f"/issues/{n}/sub_issues")}
        recent = [r for r in self.c.get("/issues", state="open", sort="created", direction="desc", per_page=100) if "pull_request" not in r]
        have = {}
        for s in list(linked.values()) + recent:
            m = re.search(rf"<!-- tasks:part parent={n} cid={cid} n=(\d+) -->", s.get("body") or "")
            if m and self.by_bot(s):         # anyone can write that line into an issue of their own
                have[int(m.group(1))] = s
        made = []
        for i, p in enumerate(parts, 1):
            s = have.get(i)
            if s is None:
                files = ", ".join(p.files)
                body = f"Split from #{n}.\n\n" + (f"Files: {rules.defang(files, 3 * rules.MAX_FILES * rules.MAX_PATH)}\n\n" if files else "") + f"<!-- tasks:part parent={n} cid={cid} n={i} -->"
                make = {"title": rules.defang(p.title, markdown=False), "body": body,
                        "labels": [x for x in free.labels_of(raw) if x.startswith("area:")] + ([f"size: {p.size}"] if p.size else [])}
                if raw.get("milestone"):
                    make["milestone"] = raw["milestone"]["number"]
                s = self.c.post("/issues", make)
                self.pause(1)                    # GitHub slows down anyone who creates content too fast
            if s["number"] not in linked:
                self.c.post(f"/issues/{n}/sub_issues", {"sub_issue_id": s["id"]})
                linked[s["number"]] = s
            made.append(s)
        for i, p in enumerate(parts):
            if not p.after:
                continue
            have_ids = {b["id"] for b in self.c.paged(f"/issues/{made[i]['number']}/dependencies/blocked_by")}
            for kind, ref in p.after:
                blocker = made[ref - 1] if kind == "part" else self.issue(ref)
                if blocker["id"] not in have_ids:
                    self.c.post(f"/issues/{made[i]['number']}/dependencies/blocked_by", {"issue_id": blocker["id"]})
        return made

    HANDLERS = {"claim": "do_claim", "release": "do_release", "assign": "do_assign", "split": "do_split"}

    # ------------------------------------------------------------ one issue

    def candidates(self, comments):
        floor = self.now() - timedelta(days=self.cfg["command_window_days"])
        out = []
        for c in sorted(comments, key=lambda c: c["id"]):
            if self.is_bot(c.get("user")) or rules.parse_time(c["created_at"]) < floor:
                continue
            if rules.parse_command(c.get("body", "")):
                out.append(c)
        return out

    def process_issue(self, n):
        """Do every command on issue n that has no reaction of the bot yet, oldest comment first."""
        raw = self.issue(n)
        if "pull_request" in raw:
            return
        done = set()
        for c in self.candidates(self.comments(n)):
            if c["id"] in done or self.acked(c):
                continue
            done.add(c["id"])
            raw, comments = self.issue(n), self.comments(n)
            cmd = rules.parse_command(c["body"])
            member = c.get("author_association") in MEMBERS
            try:
                text = getattr(self, self.HANDLERS[cmd.name])(raw, comments, c, cmd, member)
                if text == "wait":
                    continue
                if text:
                    self.reply(n, c["id"], text, comments)
                self.react(c, "+1")
            except Refusal as r:
                why = str(r) if str(r).startswith("@") else f"@{c['user']['login']} {r}"
                self.reply(n, c["id"], why, comments)
                self.react(c, "confused")
            self._tasks = None

    def handle_event(self, event):
        issue = event.get("issue") or {}
        comment = event.get("comment") or {}
        if "pull_request" in issue or self.is_bot(comment.get("user")) or not isinstance(issue.get("number"), int):
            return
        self.process_issue(issue["number"])

    # ------------------------------------------------------------ the scheduled run

    def attempt(self, what, fn, *args):
        try:
            fn(*args)
        except (api.ApiError, KeyError, ValueError) as e:
            msg = " ".join(str(e).split())[:200].replace("::", ": :")
            self.errors.append(f"{what}: {msg}")
            self.log(f"error {what}: {msg}")

    def sweep(self):
        """Unanswered commands first, then pull requests, then the leases. One failure never stops the rest."""
        self._prs = self._tasks = None
        since = rules.iso(self.now() - timedelta(days=self.cfg["command_window_days"]))
        fresh = []
        try:
            fresh = self.c.paged("/issues/comments", since=since, sort="created", direction="asc")
        except api.ApiError as e:
            self.errors.append(f"comments: {e}")
        numbers = sorted({int(c["issue_url"].rsplit("/", 1)[1]) for c in fresh
                          if not self.is_bot(c.get("user")) and rules.parse_command(c.get("body", ""))})
        for n in numbers:
            self.attempt(f"issue #{n} commands", self.process_issue, n)
        self.attempt("pull requests", self.pull_requests)
        held = []
        try:
            self._tasks = None
            held = self.tasks_held()
        except api.ApiError as e:
            self.errors.append(f"claimed issues: {e}")
        for r in held:
            self.attempt(f"issue #{r['number']} lease", self.reconcile, r["number"])
        return not self.errors

    def reconcile(self, n):
        """Make the label, the assignee and the status comment agree, then apply the lease."""
        raw = self.issue(n)
        v = free.view(raw, self.cfg)
        if v["state"] != "open" or "pull_request" in raw:
            return
        comments = self.comments(n)
        state, _ = self.state_of(comments)
        if not v["assignees"]:
            if v["claimed"] or (state and state.get("holder")):
                self.take_off(n, comments)        # somebody took the assignee off by hand
            return
        if not state and self.cfg["claim_label"] not in v["labels"]:
            return                                # given by hand on the web: no lease, a person takes it back by hand
        holder = self.holder_of(v, state)
        if not state or state.get("holder") != holder:
            state = rules.new_state(holder, self.now(), self.cfg["lease_days"])
            self.write_state(n, comments, {**state, "files": bool(v["files"])})
        if self.cfg["claim_label"] not in v["labels"]:
            self.c.post(f"/issues/{n}/labels", {"labels": [self.cfg["claim_label"]]})
        last = self.last_seen(n, holder, comments, state)
        step, _, reminded = rules.lease_step(state, last, self.now(), self.cfg)
        files = bool(v["files"])
        if step == "free":
            self.take_off(n, comments)
            self.c.post(f"/issues/{n}/comments", {"body": f"@{holder} I freed #{n} after {state['lease']} quiet days and a reminder. Comment `/claim` to take it again."})
        elif step == "remind":
            self.c.post(f"/issues/{n}/comments", {"body": f"@{holder} #{n} has been quiet for {state['lease']} days. Comment here or push to your pull request to keep it, or it is freed in {rules.grace(state, self.cfg)} days. `/release` frees it now."})
            self.write_state(n, comments, {**state, "reminded": rules.iso(self.now()), "files": files})
        elif state.get("reminded") and not reminded:
            self.write_state(n, comments, {**state, "reminded": None, "files": files})

    def pull_requests(self):
        """A pull request that says `Fixes #N`: tell it who holds N, or make its author the holder of a free N."""
        for pr in self.prs():
            if self.is_bot(pr["user"]):
                continue
            for n in rules.closes((pr.get("body") or "") + "\n" + (pr.get("title") or ""), self.c.repo):
                self.attempt(f"pull request #{pr['number']} and #{n}", self.link_pull_request, pr, n)

    def link_pull_request(self, pr, n):
        author = pr["user"]["login"]
        try:
            raw = self.issue(n)
        except api.ApiError as e:
            if e.status in (404, 410):
                return
            raise
        v = free.view(raw, self.cfg)
        if "pull_request" in raw or v["state"] != "open" or v["tracking"]:
            return
        comments = self.comments(n)
        state, _ = self.state_of(comments)
        holder = self.holder_of(v, state)
        if holder == author:
            if state and state.get("pr") != pr["number"]:
                self.write_state(n, comments, {**state, "pr": pr["number"], "files": bool(v["files"])})
            return
        if holder is None:
            if self.over_limit(author, n, pr.get("author_association") in MEMBERS):
                return                           # the pull request covers #n all the same, so nobody else can claim it
            try:
                self.give(n, comments, author, self.cfg["lease_days"], pr=pr["number"], files=bool(v["files"]))
                self._tasks = None
                return
            except Refusal:
                text, kind = f"Thanks for the pull request. #{n} is free: comment `/claim` there so that nobody else starts it.", "invite"
        else:
            text, kind = f"Thanks for the pull request. #{n} is held by [{holder}](https://github.com/{holder}). Please say hello there so that you do not do the same work twice. If they have gone quiet it frees by itself.", "taken"
        marker = f"<!-- tasks:pr issue={n} kind={kind} -->"
        if any(self.by_bot(c) and marker in c.get("body", "") for c in self.comments(pr["number"])):
            return
        self.c.post(f"/issues/{pr['number']}/comments", {"body": f"{text}\n\n{marker}"})

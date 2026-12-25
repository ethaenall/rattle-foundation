# Taking and splitting tasks

An issue is a task when one person can finish it. A bot keeps track of who has which task, so nobody does the same work twice. It never decides anything a person should: it only records who asked first.

## Find one

    python3 tools/tasks/free.py                  # free tasks, best first; no token needed
    python3 tools/tasks/free.py --newcomer       # good first issues and small tasks first
    python3 tools/tasks/free.py --area web --size small --json
    python3 tools/tasks/who.py stack/http/       # who is working on these paths

On Windows there is no `python3`: write `py -3` in its place.

On the web: [open issues with nobody on them](https://github.com/rattle-foundation/rattle/issues?q=is%3Aissue%20is%3Aopen%20no%3Aassignee%20-label%3Atracking%20-is%3Ablocked). GitHub counts a blocker that was closed as "not planned" as done; `free.py` does not.

## See who is working on what

The issue [Who is working on what, right now](https://github.com/rattle-foundation/rattle/issues?q=is%3Aissue%20is%3Aopen%20in%3Atitle%20%22Who%20is%20working%20on%20what%22), pinned at the top of our issues, lists each task that somebody holds with its pull request, all open pull requests, and what is free. The bot writes it again after each command and every half hour, so nobody has to keep it.

## Commands

Write one on the first line of a comment. `@rustbot claim` and the like work too.

| Comment | What happens |
|---|---|
| `/claim` | The task is yours if it is free, not blocked, not a tracking issue, and you are under your limit. If not, one short answer says why, who has it until when, and up to three free tasks nearby. |
| `/claim 3d` | The same, with a shorter lease: 3 quiet days instead of 7. |
| `/release` | Give it back. The holder or a member may. |
| `/assign @name` | A member gives it to someone, replacing the holder. |
| `/split` | Makes sub-issues, see below. |

Many commands at once are fine: the oldest comment wins, whatever order the checks run in. A reaction on your comment means it was handled: a thumbs-up for done, a confused face for refused.

## Leases

A claim lasts as long as there is news: a comment of the holder on the issue, or a push or comment on their pull request. After 7 quiet days the bot reminds the holder. 3 days later, still quiet, the task is free again. News after the reminder cancels it. The bot keeps one status comment per issue and edits it.

A task that a member gave by hand, on the web instead of with `/assign`, has no lease: the bot counts it as held and otherwise leaves it alone.

## Files: so that two people do not collide

Put a line in the issue: `Files: stack/http/, docs/http.md` (folders end in `/`, `*` works). When you claim, the answer names held tasks and open pull requests that touch the same files, from the real file lists. This is a warning only: the claim stands, and you should talk to them. A task without a `Files:` line cannot be checked, so add one.

A claim is refused when: the issue is closed, a tracking issue or already split, held, blocked, someone else has an open pull request that says `Fixes #N`, or you are over your limit.

## Limits

You hold 1 task until your first pull request is merged, then 2, 3 after 5 merged and 5 after 15. Members hold 10. The numbers and the days are in [tools/tasks/config.json](../tools/tasks/config.json).

## Splitting

A member, or anyone with a merged pull request, writes, up to 10 parts at a time:

    /split
    - Parse the head | files: stack/http/head.rs | size: small
    - Parse the body | files: stack/http/body.rs | after: 1
    - Test both | after: 1, 2, #45

`after:` makes a native "blocked by" link to an earlier part or an issue. The holder can write `/split keep 2` to keep part 2. Anyone else's split, also the holder's, waits until a member writes `/split confirm`. Mentions and issue numbers in the list are made harmless.

## Pull requests

A pull request that says `Fixes #N` for a task someone else holds gets one friendly comment. If the task was free, its author becomes the holder, up to their limit.

## For maintainers

The workflow is `.github/workflows/tasks.yml`, the code `tools/tasks/`, its tests `python3 -m unittest discover -s tools/tasks` and the planted bugs `python3 tools/tasks/controls.py`. State is the assignee, the label `claimed` and the status comment; nothing else is stored, and the only token is the workflow's own.

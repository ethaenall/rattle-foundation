#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What the workflow runs.

    python3 tools/tasks/run.py event     # one issue comment: the event file names the issue, nothing else is trusted
    python3 tools/tasks/run.py sweep     # the scheduled run: unanswered commands, pull requests, leases

Both then bring the page up to date that shows who is working on what (board.py).

Text of comments reaches this program only through GitHub's API, as data. The token is the
workflow's own GITHUB_TOKEN; there is no other secret.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import api  # noqa: E402
import board  # noqa: E402
import bot  # noqa: E402


def main(argv=None, client=None, now=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in ("event", "sweep"):
        print(__doc__, file=sys.stderr)
        return 2
    client = client or api.Client.from_env()
    if not client.token:
        print("run.py: GITHUB_TOKEN is not set", file=sys.stderr)
        return 2
    b = bot.Bot(client, now=now)
    if argv[0] == "event":
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
            event = json.load(f)
        b.attempt("event", b.handle_event, event)
    else:
        b.sweep()
    b.attempt("the page", board.refresh, client, b.cfg, b.now())
    for e in b.errors:
        print(f"::error::{e}")
    return 1 if b.errors else 0


if __name__ == "__main__":
    sys.exit(main())

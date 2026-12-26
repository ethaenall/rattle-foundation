#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Can the checker prove the loop unassisted? Compare with the same source and hand-written bounds."""
import argparse
import json
import time
from pathlib import Path

from proposals import HEADER, prove, require

SOURCE = Path(__file__).with_name('loops.rt')
AUTO = 'pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n'
CASES = ('lower_bound', 'upper_bound', 'find', 'inward')
# A singleton interval is enough to expose both stalled loops. An empty slice exposes the bad end.
BUGS = [('lower_bound', 'lo = mid + 1;', 'lo = mid;', 'smaller'),
        ('upper_bound', 'hi = mid;', 'hi = mid + 1;', 'smaller'),
        ('find', 'hi = xs.len();', 'hi = xs.len() + 1;', 'init')]


def bounds(name):
    lo, hi = ('left', 'right') if name == 'inward' else ('lo', 'hi')
    return HEADER.replace('mod proofs ', 'mod invariants ') + f'''from Prim.Native.Nat use ◌-◌, ◌≤◌
from native.List use length
from Rattle.loops.crate.given use {name}-given
abbrev pub {name} {{𝓁}} : {name}-given {{𝓁, _}}
{name} = record {{
  loop-{lo} = λ now. (now.{lo} ≤ now.{hi}) × (now.{hi} ≤ length now.xs.now);
  loop-{lo}-measure = λ now. now.{hi} - now.{lo};
}}
'''


def check(kit, name, source, explicit, expected):
    manifest = {'name': 'loops', 'version': '0.1.0', 'crates': {'loops': {'path': '.', 'deps': ['std']}}}
    files = {'Rattle.json': json.dumps(manifest).encode(), 'src/lib.rt': source.encode(), 'proofs/Lib.antt': b''}
    if explicit:
        files['proofs/Invariants.antt'] = bounds(name).encode()
    start = time.monotonic()
    goals, errors = prove(kit, files, AUTO)
    require(not errors, f'{name}: not a goal refusal: {errors[:1]}')
    require(all(g['crate'] == 'loops' and g['declaration'] == name for g in goals), 'unexpected goal owner')
    open_goals = [g['name'] for g in goals]
    print(json.dumps({'function': name, 'bound': 'written' if explicit else 'none', 'bug': expected,
                      'seconds': round(time.monotonic() - start, 3), 'open': open_goals}), flush=True)
    if expected:
        require(open_goals, f'{name}: accepted a planted bug!')
        if explicit:
            require(any(expected in goal for goal in open_goals), f'{name}: did not expose {expected}')
    elif explicit:
        require(not open_goals, f'{name}: hand-written control failed')
    return not open_goals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    parser.add_argument('--require-inference', action='store_true', help='also require all four unaided successes')
    args = parser.parse_args()
    kit = args.kit.resolve()
    preamble, *functions = SOURCE.read_text().split('#[total]')
    cases = {}
    for name, fn in zip(CASES, functions, strict=True):
        require(fn.startswith(f'\npub fn {name}('), name)
        cases[name] = preamble + '#[total]' + fn
    for explicit in [False, True]:
        passed = sum(check(kit, name, src, explicit, None) for name, src in cases.items())
        for name, good, bad, reason in BUGS:
            require(cases[name].count(good) == 1, name)
            check(kit, name, cases[name].replace(good, bad), explicit, reason)
        if not explicit:
            unaided = passed
    require(not args.require_inference or unaided == len(CASES), f'only {unaided} proved unaided')


if __name__ == '__main__':
    main()

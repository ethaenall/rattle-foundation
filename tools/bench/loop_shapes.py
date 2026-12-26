#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Count written loop fields, not MIR loops or proofs that a guess would discharge."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RECORD = re.compile(r'(?m)^ *([\w«»!-]+)(?: [^=\n]+)?\s*=\s*(?:let [^{}]*?\bin\s+)*record\s*\{')
PART = re.compile(r'[{};]')
LOCAL = r's\.[\w-]+'
PATH = LOCAL + r'(?:\.[\w-]+)*'
LENGTH = 'length ' + PATH
UNIT = r'(?:Unit(?: \{0\})?|⊤)'


def fields(text, start):
    """Only direct fields. A lambda can contain a record with its own semicolons."""
    depth = 0
    for mark in PART.finditer(text, start):
        token = mark[0]
        if not depth and token != '{':
            part = text[start:mark.start()]
            key, eq, rhs = part.partition('=')
            if eq:
                yield key.strip().strip('«»'), ' '.join(rhs.split()), start + len(part) - len(part.lstrip())
            if token == '}':
                return
            start = mark.end()
        elif token != ';':
            depth += 1 if token == '{' else -1
    raise ValueError('unterminated record')


def body(term):
    match = re.fullmatch(r'λ ([\w-]+)\. (.+)', term)
    if not match:
        return term
    return re.sub(rf'(?<![.\w-]){re.escape(match[1])}\.', 's.', match[2])


def strip(term):
    while term.startswith('(') and term.endswith(')'):
        depth = 0
        for i, char in enumerate(term):
            depth += (char == '(') - (char == ')')
            if depth == 0:
                break
        if i != len(term) - 1:
            break
        term = term[1:-1].strip()
    return term


def invariant(term):
    term = strip(body(term))
    if re.fullmatch(UNIT, term):
        return 'unit'
    if re.fullmatch(r'loops\.Counted s\.([\w-]+)-initial s\.\1 λ [\w-]+\. ' + UNIT, term):
        return 'counted unit'
    # Do not credit a bound in a quantified implication. Split only the outer product.
    parts, start, depth = [], 0, 0
    for i, char in enumerate(term):
        depth += (char in '([{') - (char in ')]}')
        if not depth and char in '→⊎':
            return 'other'
        if not depth and char == '×':
            parts.append(strip(term[start:i].strip()))
            start = i + 1
    parts.append(strip(term[start:].strip()))
    ends = set()
    pairs = []
    same = False
    for part in parts:
        if match := re.fullmatch(rf'({LOCAL}) ≤ {LENGTH}', part):
            ends.add(match[1])
        elif match := re.fullmatch(rf'({LOCAL}) ≤ ({LOCAL})', part):
            pairs.append(match.groups())
        elif re.fullmatch(rf'{LENGTH} ≡ {LENGTH}', part):
            left, right = part.split(' ≡ ')
            same |= right in (left.replace('s.', 's.args.', 1), re.sub(r'^length s\.([\w-]+)', r'length s.\1-initial', left))
    if any(lo != hi and hi in ends for lo, hi in pairs):
        return 'two indices' if len(parts) == 2 else 'two indices plus more'
    if ends:
        return 'counter to length' if len(parts) == 1 else 'counter plus more'
    if same:
        return 'same length' if len(parts) == 1 else 'same length plus more'
    return 'other'


def measure(term):
    term = strip(body(term))
    if re.fullmatch(rf'{LENGTH} - {LOCAL}', term):
        return 'length minus index'
    if re.fullmatch(rf'{LOCAL} - {LOCAL}', term):
        return 'difference'
    if re.fullmatch(LOCAL, term):
        return 'local'
    if re.fullmatch(LENGTH, term):
        return 'length'
    return 'other'


def rows(text, labels=()):
    text = re.sub(r'--[^\n]*', '', text)
    for record in RECORD.finditer(text):
        items = {n: (rhs, pos) for n, rhs, pos in fields(text, record.end())}
        for field, (term, offset) in items.items():
            if field.endswith('-measure') and field.removesuffix('-measure') in items:
                continue
            size = items.get(field + '-measure')
            # A label replaces loop-*. Without a matching measure, ask for evidence in the crate.
            if not size and field != 'loop' and not field.startswith('loop-') and re.sub(r'-\d+$', '', field) not in labels:
                continue
            yield {'function': record[1], 'line': text.count('\n', 0, offset) + 1, 'field': field,
                   'invariant': invariant(term), 'measure': measure(size[0]) if size else None}


def scan(root):
    for folder in sorted(root.rglob('proofs')):
        if not (folder / 'Invariants.antt').is_file() or folder.relative_to(root).parts[0] == 'build':
            continue
        labels = set()
        for src in (folder.parent / 'src').rglob('*.rt'):
            labels.update(re.findall(r"'(\w+):\s*(?:for|while|loop)\b", src.read_text(encoding='utf-8')))
        for path in [folder / 'Invariants.antt', *sorted((folder / 'Invariants').rglob('*.antt'))]:
            for row in rows(path.read_text(encoding='utf-8'), labels):
                yield {'file': path.relative_to(ROOT).as_posix(), **row}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', action='store_true', help='JSON Lines with the location of each match')
    args = parser.parse_args()
    for folder in ['rattle', 'stack']:
        inv, sizes, pairs = Counter(), Counter(), 0
        for row in scan(ROOT / folder):
            if args.rows:
                print(json.dumps(row, ensure_ascii=False))
            inv[row['invariant']] += 1
            if row['measure']:
                sizes[row['measure']] += 1
                pairs += row['invariant'] == 'unit'
        if not args.rows:
            print(json.dumps({'tree': folder, 'fields': inv.total(), 'invariants': inv, 'measures': sizes,
                              'unit with measure': pairs}, sort_keys=True))


if __name__ == '__main__':
    main()

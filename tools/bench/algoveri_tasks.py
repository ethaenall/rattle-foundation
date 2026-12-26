# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Project the reviewed AlgoVeri packages onto the inputs of a generation task."""
import hashlib
import json
import re
from pathlib import Path

from proposals import require, unique

ROOT = Path(__file__).resolve().parents[2] / 'rattle/examples/algoveri'
# Ordered (task, verus_nl.txt) pairs from the revision in algoveri/NOTICE.md.
DESCRIPTIONS = 'cc20ade2e94134ea350c3c7856fb2acdb6e58681202ad35014c8db5d96b91633'
AUTO = 'pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n'
HOLE = '<body>'
INSTRUCTIONS = '''Implement the named algorithm in Rattle and prove its contract in AnTT.
The original problem description is for Verus. Use the Rattle signature, types and clauses below.
Return the complete replacement on every turn. No tools, external sources, axioms, holes or unproved code.
Return only fenced blocks, one per part. First give ```body with the statements and final expression
inside the function, WITHOUT its outer braces. Rattle uses Rust-like syntax and linear types.
Optionally give ```helpers containing private #[total] fn aux_... functions after the main declaration.
You may supply ```proofs/Lib.antt and other ```proofs/Name.antt files, e.g. proofs/Invariants.antt
for loop invariants and measures. If you omit proofs/Lib.antt it contains this line:
''' + AUTO + '''Each opening fence has the part name on the same line as the three backticks. End it with a line of
three backticks. No other files. You cannot change the preamble, signature, requires, ensures or specs.
Use compiler-directed development. Start with the program and the supplied default proof tactic.
Do not spend the first round guessing AnTT goals or writing other proofs. Inline invariant or decreases
clauses are NOT Rattle syntax. The compiler returns exact names, goals and templates for later rounds.
On a retry, revise the implementation and supply the proofs needed for that program.'''


def corpus(data):
    crates = json.loads((ROOT / 'Rattle.json').read_text(), object_pairs_hook=unique)['crates']
    for name, entry in crates.items():
        require(re.fullmatch('[a-z0-9_]+', name) and entry['path'] == name, f'unknown crate path: {name}')
        require(all(d == 'std' or d in crates and d.endswith('common') for d in entry['deps']), name)
    names = sorted(n for n in crates if not n.endswith('common'))
    require(len(names) == 77, 'expected the reviewed 77 tasks')
    descriptions = {}
    if data:
        digest = hashlib.sha256()
        for name in names:
            raw = (data / name / 'verus_nl.txt').read_bytes()
            digest.update(name.encode() + b'\0' + raw + b'\0')
            descriptions[name] = raw.decode()
        require(digest.hexdigest() == DESCRIPTIONS, 'use the AlgoVeri revision in NOTICE.md, with LF endings')
    return crates, names, descriptions


def template(source):
    """The checked-in format has one public function (sometimes a method), braces on their own lines.
    Drop entire private functions, including their contracts, and comments describing the solution.
    This is deliberately not a parser for arbitrary Rattle projects.
    """
    source = re.sub(r'(?m)^ *//[^\n]*\n', '', source)
    source = re.sub(r'(?ms)^#\[total\]\nfn .*?^}\n', '', source)
    source = source.replace('use sort_common::sort;\n', '')
    source = re.sub(r'(?m)^use llrbt_common::\{Tree, .*?};$', 'use llrbt_common::Tree;', source)
    result, count = re.subn(r'(?ms)^( *)pub fn ([^\n]+\n.*?)^\1\{\n.*?^\1}',
                            r'\1pub fn \2\1{\n<body>\n\1}', source)
    require(count == 1 and result.count('fn ') == 1 and result.count(HOLE) == 1 and
            re.search(r'(?m)^ *#\[total\]\n *pub fn ', result) and
            not re.search(r'\b(let|return|loop|while|match)\b', result), 'unexpected task layout')
    return result


def package(crates, name, reference=False):
    """Only the control arm gets executable reference helpers. Neither arm gets the target proofs."""
    entries, files = {}, {}
    deps = list(crates[name]['deps'])
    if not reference and 'sort_common' in deps:
        deps.remove('sort_common')
    for crate in [name, *(d for d in deps if d != 'std')]:
        folder = ROOT / crate
        entries[crate] = {'path': crate, 'deps': deps} if crate == name else crates[crate]
        source = (folder / 'src/lib.rt').read_text(encoding='utf-8')
        if not reference and crate == name:
            source = template(source)
        if not reference and crate == 'llrbt_common':
            # Keep Tree and its ghost model, not operations implementing the rotation tasks.
            source = source.split('#[total]\npub fn ', 1)[0]
        if not reference and crate != name:
            require('fn ' not in source, f'{crate}: executable dependency in a model task')
        files[f'{crate}/src/lib.rt'] = source
        for section in (['specs'] if crate == name else ['specs', 'proofs']):
            for path in sorted((folder / section).rglob('*.antt')):
                files[path.relative_to(ROOT).as_posix()] = path.read_text(encoding='utf-8')
    manifest = {'name': 'algoveri', 'version': '0.1.0', 'crates': entries}
    files['Rattle.json'] = json.dumps(manifest)
    return files


def question(files, name, description):
    # An explicit allowlist, not the working tree or a dump of the proof package.
    given = [f'## {path}\n{text}' for path, text in files.items()
             if path.endswith(('/src/lib.rt', '/specs/Lib.antt', '/specs/Graph.antt'))]
    return '\n\n'.join([INSTRUCTIONS, f'Task: {name}', description, *given])


def guard(code):
    require(not any(ord(c) < 32 and c not in '\n\t' for c in code), 'control character in answer')
    require(not re.search(r'\b(axiom|unproved|admit|sorry|postulate|extern|partial|unsafe|unconfined)\b|(?<!\w)\?',
                          code), 'no assumptions, holes, unsafe or partial code')


def statements(text, helpers=False):
    # No string or block comment can hide a brace. Keep the closing delimiter on a fresh line.
    require('\\r' not in text, 'carriage return in source')
    code = re.sub(r'//[^\n]*', '', text)
    require(not any(c in code for c in ('/*', '*/', '"', "'", '\\')), 'no literals with quotes or block comments')
    guard(code)
    if helpers:
        code = re.sub(r'#\[total\]\s+fn\s+aux_\w+\b', '', code)
    require(not re.search(r'#|\b(fn|mod|use|trait|impl|struct|enum|pub|type|macro_rules|include|const|static)\b', code),
            'only statements or private #[total] fn aux_... helpers')
    depth = 0
    for char in code:
        depth += (char == '{') - (char == '}')
        require(depth >= 0, 'answer closes a block outside the hole')
    require(not depth, 'unclosed block')


def answer(files, name, reply):
    require(len(reply.encode()) <= 256 * 1024, 'answer too large')
    blocks = {}
    for match in re.finditer(r'(?ms)^```([^\n`]*)\n(.*?)^```[ \t]*$', reply):
        key, value = match.groups()
        require(key not in blocks, f'duplicate part: {key}')
        blocks[key] = value
    require(reply.count('```') == 2 * len(blocks) and blocks.get('body', '').strip(),
            'give a fenced body, then optional helpers and proof files')
    body = blocks.pop('body')
    helpers = blocks.pop('helpers', '')
    statements(body)
    statements(helpers, helpers=True)
    source = f'{name}/src/lib.rt'
    changed = {source: files[source].replace(HOLE, body) + '\n' + helpers}
    blocks.setdefault('proofs/Lib.antt', AUTO)
    for key, value in blocks.items():
        require(re.fullmatch(r'proofs/[A-Za-z][A-Za-z0-9_]*\.antt', key), f'not a proof file: {key}')
        guard(value)
        changed[f'{name}/{key}'] = value
    return {**files, **changed}

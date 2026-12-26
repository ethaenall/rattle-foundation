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
    source = re.sub(r'//[^\n]*', '', source)
    source = re.sub(r'(?ms)^#\[total\]\nfn .*?^}\n', '', source)
    source = source.replace('use sort_common::sort;\n', '')
    source = re.sub(r'(?m)^use llrbt_common::\{Tree, .*?};$', 'use llrbt_common::Tree;', source)
    result, count = re.subn(r'(?ms)^( *)pub fn ([^\n]+\n.*?)^\1\{\n.*?^\1}',
                            r'\1pub fn \2\1{\n<body>\n\1}', source)
    require(count == 1 and result.count('fn ') == 1 and result.count(HOLE) == 1 and
            re.search(r'(?m)^ *#\[total\]\n *pub fn ', result) and
            not re.search(r'\b(let|return|loop|while|match)\b', result), 'unexpected task layout')
    return result


def contract_only(files, name):
    """Slice the fixed corpus, not arbitrary AnTT. Keep data and mutually recursive groups intact.
    Follow the task's re-exports into the shared libraries, including Graph. The only non-task
    proofs needed by these packages are for dropping the shared data types.
    """
    needed = {}

    def roots(crate):
        return needed.setdefault(crate, set())

    for path, text in files.items():
        crate = path.split('/')[0]
        if path.endswith('.rt'):
            text = re.sub(r'//[^\n]*', '', text)
            pattern = r'(?m)^ghost \{ from (\S+) use (.+?) \};\n'
            clauses = re.sub(pattern, '', text)

            words = set(re.findall(r'\w+', clauses))
            def retain(match, words=words):
                module, names = match.groups()
                used = [n for n in names.split(', ') if n.split()[-1] in words]
                if module.startswith('Rattle.'):
                    roots(module.split('.')[1]).update(used)
                return 'ghost { from ' + module + ' use ' + ', '.join(used) + ' };\n' if used else ''

            files[path] = re.sub(pattern, retain, text)
            roots(crate).update(re.findall(r'\bspecs\.(\w+)', clauses))
        elif '/proofs/' in path:
            for names in re.findall(rf'(?m)^from Rattle\.{crate}\.specs use (.*)', text):
                roots(crate).update(names.split(', '))

    def project(path, required):
        text = re.sub(r'--[^\n]*', '', files[path])
        require('{-' not in text, f'unexpected block comment in {path}')
        header, *blocks = re.split(r'(?m)(?=^(?:abbrev |pub |mutual$))', text)
        # A task can have a definition before its helper or after it.
        definitions = {}
        for block in blocks:
            if block.startswith(('pub mod ', 'pub from ')):
                continue
            names = re.findall(r'(?m)^ *(?:abbrev )?pub (?:data )?(\w+) :', block)
            require(names, f'unexpected definition in {path}')
            for key in names:
                definitions[key] = block
        pending = list(required)
        while pending:
            body = definitions.get(pending.pop(), '')
            for word in re.findall(r'\w+', body):
                if word not in required:
                    required.add(word)
                    pending.append(word)

        selected = {definitions[n] for n in required if n in definitions}
        kept = [header]
        for block in blocks:
            if block.startswith('pub from '):
                module, names = block[9:].split(' use', 1)
                used = [n.strip() for n in names.split(',') if n.strip() in required]
                if used:
                    dest = module.removeprefix('Rattle.').replace('.specs', '')
                    roots(dest).update(used)
                    kept.append(f"pub from {module} use {', '.join(used)}\n")
            elif block.startswith('pub mod '):
                if block.strip() == 'pub mod Graph' and roots('common.Graph'):
                    kept.append(block)
            elif block in selected:
                kept.append(block)
        files[path] = ''.join(kept).rstrip() + '\n'

    project(f'{name}/specs/Lib.antt', roots(name))
    for path in list(files):
        if path.endswith('/specs/Lib.antt') and not path.startswith(name + '/'):
            project(path, roots(path.split('/')[0]))
    graph = 'common/specs/Graph.antt'
    if roots('common.Graph'):
        project(graph, roots('common.Graph'))
    else:
        files.pop(graph, None)
    require(not roots('common.Lemmas.Lists'), 'task contract now depends on a proof-only module')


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
                if not reference and section == 'specs' and path.relative_to(folder / section).as_posix() not in (
                        'Lib.antt', 'Graph.antt'):
                    continue
                files[path.relative_to(ROOT).as_posix()] = path.read_text(encoding='utf-8')
    if not reference:
        contract_only(files, name)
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
    require('\r' not in text, 'carriage return in source')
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

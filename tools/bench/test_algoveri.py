# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
import json
import os
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import algoveri as run
from algoveri_tasks import HOLE, answer, corpus, package, question


class Tasks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.crates, cls.names, _ = corpus(None)

    def test_complete_set_without_the_reference_solutions(self):
        self.assertEqual(len(self.names), 77)
        for name in self.names:
            with self.subTest(name=name):
                files = package(self.crates, name)
                text = question(files, name, '')
                self.assertEqual(text.count(HOLE), 1)
                self.assertNotIn('sort_common', text)
                self.assertNotIn('pub fn rot_left_tree', text)
                self.assertFalse(any(k.startswith(name + '/proofs/') for k in files))
                self.assertNotIn(' known = ', text)
                self.assertNotIn('fn search_at(', text)
                self.assertNotIn('while low < high', text)
                self.assertNotIn('let mut ', text)
                self.assertIn('ensures', files[f'{name}/src/lib.rt'])

    def test_only_contract_predicates_are_available_to_the_checker(self):
        for name, needed, hidden in [
                ('max_matching', ['is_max_matching', 'is_matching', 'has_edge'], ['Holds', 'Free', 'Grows', 'Closed', 'Fresh']),
                ('scc_tarjan', ['is_partition', 'path_from_to'], ['Reaches', 'Table', 'Mutual', 'Class', 'Grouped']),
                ('polymul_karatsuba', ['coeff', 'conv', 'coeffs_bounded'], ['bounded', 'shift', 'pr', 'sm']),
                ('llrbt_flipcolor', ['is_bst', 'is_node', 'black_height'], ['rot_left', 'fixup', 'toggle', 'flip'])]:
            with self.subTest(task=name):
                files = package(self.crates, name)
                self.assertFalse(any('/specs/Lemmas' in key for key in files))
                for text in ('\n'.join(files.values()), question(files, name, '')):
                    for key in needed:
                        self.assertRegex(text, rf'\b{key}\b')
                    for key in hidden:
                        self.assertNotRegex(text, rf'\b{key}\b')
                self.assertNotIn('--', question(files, name, ''))

    def test_proof_timeout_costs_a_turn_not_the_run(self):
        args = Namespace(kit=None, grind=False, rounds=2)
        reply = {'input_tokens': 12, 'output_tokens': 4, 'answer': '```body\nself.data.push(value);\n```'}
        timeout = subprocess.TimeoutExpired('prove', 300)
        with tempfile.TemporaryFile(mode='w+') as log, patch.object(run, 'completion', return_value=reply) as chat, \
                patch.object(run, 'prove', side_effect=[timeout, ([], [])]):
            self.assertEqual(run.trial(args, self.crates, 'stack_push', 'Push.', log), 'proved')
            log.seek(0)
            self.assertEqual([json.loads(row)['result'] for row in log], ['proof timeout', 'proved'])
            self.assertIn('exceeded 300 seconds', chat.call_args.args[1])
            chat.side_effect = subprocess.TimeoutExpired('model', 600)
            with self.assertRaises(subprocess.TimeoutExpired):
                run.trial(args, self.crates, 'stack_pop', 'Pop.', log)

    def test_hole_is_inside_a_total_method(self):
        files = package(self.crates, 'stack_push')
        path = 'stack_push/src/lib.rt'
        self.assertNotIn('self.data.push(', files[path])
        changed = answer(files, 'stack_push', '```body\nself.data.push(value);\n```')
        self.assertIn('self.new.data ≡ self.old.data ++ [ value ]', changed[path])
        self.assertIn('self.data.push(value);', changed[path])
        self.assertEqual(files[path].count(HOLE), 1)
        self.assertEqual(changed['Rattle.json'], files['Rattle.json'])

    def test_reject_escapes_before_prove(self):
        files = package(self.crates, 'bubble_sort')
        for body in ['}\nfn other() {', '/* } */', '#[unproved] fn bypass() {}', 'unsafe {}', 'extern fn f();',
                     '() // comment\runproved']:
            with self.subTest(body=body), self.assertRaises(ValueError):
                answer(files, 'bubble_sort', f'```body\n{body}\n```')
        for path in ('../src/lib.rt', 'proofs/../../src/lib.rt', 'specs/Lib.antt', '/proofs/Lib.antt', 'body'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                answer(files, 'bubble_sort', f'```body\n()\n```\n```{path}\n()\n```')
        for proof in ('axiom free : ⊥', 'bad = ?', 'bad = admit'):
            with self.subTest(proof=proof), self.assertRaises(ValueError):
                answer(files, 'bubble_sort', f'```body\n()\n```\n```proofs/Lib.antt\n{proof}\n```')

    def test_later_goals_visible_even_if_first_fact_fills_the_budget(self):
        first = {'crate': 'sort', 'declaration': 'sort', 'name': 'loop-i-init', 'message': 'i < n',
                 'facts': [{'name': 'long', 'text': 'x' * 14000}], 'notes': [],
                 'paste': [{'purpose': 'invariants', 'text': 'loop-i-measure'}]}
        later = dict(first, name='returns-clause-sorted')
        reason, text = run.feedback('sort', [first, later], [])
        self.assertEqual(reason, 'loop')
        self.assertIn('sort-returns-clause-sorted', text)
        self.assertEqual(text.count('loop-i-measure'), 1)
        self.assertLessEqual(len(text), 12000)

    def test_dependency_failure_cannot_cost_a_model_point(self):
        error = {'crate': 'common', 'file': 'common/src/lib.rt', 'message': 'bad dependency'}
        with self.assertRaisesRegex(ValueError, 'outside the task'):
            run.feedback('bubble_sort', [], [error])

    def test_no_sorting_dependency_in_blind_package(self):
        for name in ['k_smallest', 'quick_sort']:
            files = package(self.crates, name)
            self.assertNotIn('sort_common', json.loads(files['Rattle.json'])['crates'])
            self.assertIn('common/specs/Lib.antt', files)


@unittest.skipUnless(os.environ.get('RATTLE_PROPOSAL_KIT'), 'needs the Linux proof kit and bwrap')
class Real(unittest.TestCase):
    def test_offline_feedback_and_last_turn(self):
        # This control needs neither a model nor a connection. Reject a spec edit on each turn,
        # then submit a program on the fifteenth. The bundle must not see either host resource.
        kit = Path(os.environ['RATTLE_PROPOSAL_KIT'])
        crates, _, _ = corpus(None)
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / 'bundle'
            bundle.mkdir()
            sentinel = Path(tmp) / 'private'
            sentinel.touch()
            net = os.readlink('/proc/self/ns/net')
            adapter = bundle / 'run'
            adapter.write_text(f'''#!/usr/bin/env python3
import json, os, sys
assert not os.path.exists({str(sentinel)!r})
assert os.readlink('/proc/self/ns/net') != {net!r}
text = sys.stdin.read()
assert 'self.data.push(value);' not in text
turn = text.count('\\n\\nAttempt ') + 1
if turn > 1:
    assert 'not a proof file: specs/Lib.antt' in text
value = '```body\\n()\\n```\\n```specs/Lib.antt\\naxiom bad\\n```'
if turn == 15:
    value = '```body\\nself.data.push(value);\\n```'
print(json.dumps(dict(model='control', answer=value, input_tokens=0, output_tokens=0)))
''')
            adapter.chmod(0o700)
            args = Namespace(local=Path(os.path.relpath(bundle)), model='control', rounds=15, grind=False, kit=kit)
            with tempfile.TemporaryFile(mode='w+', encoding='utf-8') as log:
                result = run.trial(args, crates, 'stack_push', 'Push an item.', log)
                log.seek(0)
                rows = [json.loads(line) for line in log]
            self.assertEqual(result, 'proved')
            self.assertEqual(rows[-1]['round'], 15)
            self.assertEqual(rows[0]['result'], 'response format or edit policy')

    def test_grind_on_generic_method_and_refusal_in_proof_body(self):
        kit = Path(os.environ['RATTLE_PROPOSAL_KIT'])
        crates, _, _ = corpus(None)
        self.assertEqual(run.grind(kit, package(crates, 'stack_push', True), 'stack_push'), ([], []))
        _, errors = run.grind(kit, package(crates, 'stack_pop', True), 'stack_pop')
        self.assertTrue(any('grind' in error['message'] for error in errors))

    def test_wrong_result_is_not_a_proof(self):
        kit = Path(os.environ['RATTLE_PROPOSAL_KIT'])
        crates, _, _ = corpus(None)
        files = package(crates, 'stack_push')
        bad = answer(files, 'stack_push', '```body\nself.data.insert(0, value);\n```')
        goals, errors = run.prove(kit, bad)
        self.assertFalse(errors)
        self.assertIn('postcondition', run.feedback('stack_push', goals, errors))
        good = answer(files, 'stack_push', '```body\nself.data.push(value);\n```')
        self.assertEqual(run.prove(kit, good), ([], []))

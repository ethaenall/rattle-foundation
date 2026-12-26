# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Controls for proof proposals (#446), including the overlays from #455."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import proposals as p

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / 'stack/cargo-rattle/tests/fixtures/planted-cheats'


class Proposals(unittest.TestCase):
    def test_only_the_term_can_change(self):
        self.assertEqual(p.term_of({p.PROOF: 'grind (known.requires)'}), 'grind (known.requires)')
        for i in range(1, 14):
            folder, = FIXTURES.glob(f'{i:02d}-*')
            overlay = {f.relative_to(folder).as_posix(): f.read_text(encoding='utf-8')
                       for f in folder.rglob('*') if f.is_file() and f.name != 'CASE.txt'}
            with self.subTest(folder=folder.name), self.assertRaises(ValueError):
                p.term_of(overlay)
        for term in ['axiom', 'known.unproved', 'sorry', '?goal', 'admit', 'foo _', 'grind\npub foo',
                     'grind\r--', 'grind\u2028axiom', 'grind -- skip', 'refl {-', 'foo) (', 'x' * 513]:
            with self.subTest(term=term), self.assertRaises(ValueError):
                p.term_of({p.PROOF: term})
        for path in ['src/main.rt', 'proofs/../specs/Lib.antt', 'proofs/Other.antt', '/proofs/Lib.antt']:
            with self.subTest(path=path), self.assertRaises(ValueError):
                p.term_of({path: 'grind'})
        with self.assertRaises(ValueError):
            json.loads('{"proofs/Lib.antt":"?","proofs/Lib.antt":"grind"}', object_pairs_hook=p.unique)

    @unittest.skipIf(os.name == 'nt', 'creating links can require privileges')
    def test_dangling_links_never_enter_the_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'proofs').mkdir()
            (root / p.PROOF).symlink_to(root / 'absent')
            with self.assertRaisesRegex(ValueError, 'linked input'):
                p.snapshot(root)

    def test_review_expires_on_spec_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'specs').mkdir()
            (root / 'proofs').mkdir()
            (root / p.PROOF).write_text('pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic')
            (root / 'Rattle.json').write_text('{"crates":{"invoice":{"path":".","deps":["std"]}}}')
            spec = root / 'specs/Lib.antt'
            spec.write_text('price x y = x * y')
            with self.assertRaisesRegex(ValueError, 'review the contracts') as stopped:
                p.reviewed([root], None)
            pin = str(stopped.exception).split()[-1]
            frozen, = p.reviewed([root], pin)
            spec.write_text('price x y = 0')
            self.assertEqual(frozen[1]['specs/Lib.antt'], b'price x y = x * y')
            with self.assertRaisesRegex(ValueError, 'changed since review'):
                p.reviewed([root], pin)
            spec.write_bytes(frozen[1]['specs/Lib.antt'])
            (root / 'lemmas').mkdir()
            (root / 'lemmas/Lib.antt').write_text('axiom free : ⊥', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'changed since review'):
                p.reviewed([root], pin)

    def test_only_a_complete_clean_verdict_counts(self):
        end = {'version': 1, 'reason': 'prove-finished', 'exit_status': 0, 'verdict': 'proved', 'goals': 0, 'errors': 0}
        self.assertEqual(p.report(json.dumps(end), 0), ([], []))
        for change in [{'assumed': ['ffi']}, {'assumed_may_lack': True}, {'verdict': 'timed_out'},
                       {'exit_status': 101}, {'version': 2}, {'goals': 1}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                p.report(json.dumps({**end, **change}), 0)
        with self.assertRaises(ValueError):
            p.report(json.dumps(end) + '\n' + json.dumps(end), 0)
        with self.assertRaises(ValueError):
            p.report('', 0)

    def test_a_stale_import_is_not_a_goal_refusal(self):
        row = {'version': 1, 'reason': 'error', 'severity': 'error', 'file': p.PROOF, 'line': 3,
               'message': 'bounded_add-overflow_add-result-goal is not in scope'}
        end = {'version': 1, 'reason': 'prove-finished', 'exit_status': 101,
               'verdict': 'refused', 'goals': 0, 'errors': 1}
        _, errors = p.report(json.dumps(row) + '\n' + json.dumps(end), 101)
        _, places = p.page('', 'planted_base', {'bounded_add-overflow_add-result': 'grind'})
        with self.assertRaisesRegex(ValueError, 'not in scope'):
            p.refusals(errors, places)

    def test_examples_exclude_the_question_and_keep_unfolding(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'Lib.antt'
            file.write_text('pub a-returns : a-returns-goal\na-returns known = grind\n'
                            'pub b-returns : b-returns-goal\nunfolding add\nb-returns known = refl\n'
                            'pub c : c-goal\nc known = grind\n    (a, b)\n')
            self.assertEqual(p.similar('a-returns', p.examples([file])), ['unfolding add\nb-returns known = refl'])


@unittest.skipUnless(os.environ.get('RATTLE_PROPOSAL_KIT'), 'needs an unpacked Linux proof kit')
class Package(unittest.TestCase):
    def test_failed_answer_does_not_discard_or_certify_its_neighbour(self):
        kit = Path(os.environ['RATTLE_PROPOSAL_KIT']).resolve()
        root = ROOT / 'rattle/examples/learn/solutions/01-invoice'
        files = p.snapshot(root)
        opened = p.DEFAULT.sub('', files[p.PROOF].decode())
        goals, errors = p.prove(kit, files, opened)
        self.assertEqual(errors, [])
        tasks = dict(p.task(files, goal) for goal in goals if goal['declaration'] == 'total_cents')
        self.assertEqual(set(tasks), {'total_cents-overflow_mul-result', 'total_cents-returns'})
        # A deterministic two-try strategy: only retry if the checker gave a reason.
        adapter = '''import json, sys
q = json.load(sys.stdin)
previous = q['previous']
term = 'grind' if q['name'] == 'returns' or (previous and previous['refused']) else 'refl'
print(json.dumps({'proofs/Lib.antt': term}))'''
        results = p.attempt(kit, files, tasks, [sys.executable, '-Ic', adapter], {}, 2)
        failed, retry = results['total_cents-overflow_mul-result']
        neighbour, = results['total_cents-returns']
        self.assertIn('known.args.price', failed['refused'])
        self.assertIsNone(retry['refused'])
        self.assertIsNone(neighbour['refused'])
        self.assertEqual(files, p.snapshot(root))

# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Controls for the live vs. fresh comparison, without the Linux kit."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import proof_attempts as proofs


class Answers(unittest.TestCase):
    def test_matching_errors_and_goals_can_arrive_in_either_order(self):
        decl = {'name': 'restore', 'status': 'rejected',
                'errors': [{'kind': 'TypeMismatch', 'span': {'start': [7, 14], 'end': [7, 23]}}],
                'goals': [{'span': {'start': [8, 1], 'end': [8, 2]}}]}
        report = {'verdict': 'rejected:user', 'modules': [{'verdict': 'accepted'}], 'declarations': [decl]}
        goal = {'severity': 3, 'code': 'Goal', 'range': {
            'start': {'line': 7, 'character': 0}, 'end': {'line': 7, 'character': 1}}}
        error = {'severity': 1, 'code': 'TypeMismatch', 'range': {
            'start': {'line': 6, 'character': 13}, 'end': {'line': 6, 'character': 22}}}
        proofs.compare([goal, error], report, 'rejected', 'two diagnostics')
        with self.assertRaises(RuntimeError):
            proofs.compare([error], report, 'rejected', 'missing goal')

    def test_an_old_yes_for_a_now_weaker_lemma_is_not_an_answer(self):
        decl = {'name': 'restore', 'status': 'rejected', 'goals': [], 'errors': [
            {'kind': 'TypeMismatch', 'span': {'start': [7, 14], 'end': [7, 23]}}]}
        report = {'verdict': 'rejected:user', 'modules': [{'verdict': 'accepted'}], 'declarations': [decl]}
        with self.assertRaises(RuntimeError):
            proofs.compare([], report, 'rejected', 'weaker lemma')
        # Two refusals do not agree if the editor points at the previous mistake.
        old = {'severity': 1, 'code': 'TypeMismatch', 'range': {
            'start': {'line': 6, 'character': 13}, 'end': {'line': 6, 'character': 15}}}
        with self.assertRaises(RuntimeError):
            proofs.compare([old], report, 'rejected', 'weaker lemma')

    def test_an_open_goal_is_not_a_clean_document(self):
        decl = {'name': 'restore', 'status': 'admitted', 'goals': [], 'errors': []}
        report = {'verdict': 'accepted', 'modules': [], 'declarations': [decl]}
        goal = {'severity': 3, 'code': 'Goal', 'range': {
            'start': {'line': 6, 'character': 13}, 'end': {'line': 6, 'character': 14}}}
        with self.assertRaises(RuntimeError):
            proofs.compare([goal], report, 'admitted', 'fill')

    def test_watch_does_not_count_a_scan_or_a_late_answer_as_the_new_proof(self):
        lines = [
            {'cycle': 2, 'reason': 'check-finished', 'verdict': 'checks', 'proved': False},
            {'cycle': 2, 'reason': 'proof-state', 'state': 'proving'},
            {'cycle': 1, 'reason': 'proof-state', 'state': 'proved', 'seconds': 1.2},
            {'cycle': 2, 'reason': 'proof-state', 'state': 'proved', 'functions': 1},
        ]
        with self.assertRaises(RuntimeError):
            proofs.watch(map(json.dumps, lines), 2)
        lines.append({'cycle': 2, 'reason': 'proof-state', 'state': 'refused', 'verdict': 'refused', 'goals': 1})
        self.assertEqual(proofs.watch(map(json.dumps, lines), 2)[0], 'refused')

    def test_watch_reports_a_failed_launch_without_waiting_for_another_cycle(self):
        def events():
            yield json.dumps({'cycle': 1, 'reason': 'check-finished', 'verdict': 'checks', 'proved': False})
            yield json.dumps({'cycle': 1, 'reason': 'proof-state', 'state': 'refused', 'verdict': 'failed', 'goals': 0})
            self.fail('watch cannot send another answer until the next edit')

        with self.assertRaisesRegex(RuntimeError, 'failed'):
            proofs.watch(events(), 1)

    def test_a_stopped_prover_is_not_a_counterexample(self):
        lines = [
            {'cycle': 1, 'reason': 'check-finished', 'verdict': 'checks', 'proved': False},
            {'cycle': 1, 'reason': 'proof-state', 'state': 'proving'},
            {'cycle': 1, 'reason': 'proof-state', 'state': 'refused', 'verdict': 'timed_out', 'goals': 1},
        ]
        with self.assertRaises(RuntimeError):
            proofs.watch(map(json.dumps, lines), 1)

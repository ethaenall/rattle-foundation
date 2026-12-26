# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
import unittest

from loop_shapes import invariant, rows


class LoopShapes(unittest.TestCase):
    def test_records_do_not_share_measures(self):
        text = '''-- f = record { loop-x = λ _. Unit }
f = record {
  loop-i = λ i. i.cursor ≤ length i.items.now;
  loop-i-measure = λ state. length state.items - state.cursor;
  loop-j = λ now. record { a = now.x; b = now.y };
}
g args = record { loop-i = λ _. Unit {0}; up-measure = λ now. now.hi - now.lo;
  up = λ now. (now.lo ≤ now.hi) × (now.hi ≤ length now.xs.now); ghost = λ _. Unit }
'''
        got = [(r['line'], r['field'], r['invariant'], r['measure']) for r in rows(text)]
        self.assertEqual(got, [(3, 'loop-i', 'counter to length', 'length minus index'),
                               (5, 'loop-j', 'other', None), (7, 'loop-i', 'unit', None),
                               (8, 'up', 'two indices', 'difference')])

    def test_label_and_measure_as_a_local_name(self):
        text = '''  nested x =
    let f = λ a. a in
    record { first = λ t. f t.x; loop-measure = λ _. ⊤; unrelated = λ t. t.x }
'''
        self.assertEqual([r['field'] for r in rows(text, {'first'})], ['first', 'loop-measure'])

    def test_not_all_length_equalities_or_trailing_units_are_trivial(self):
        self.assertEqual(invariant('λ a. length a.x.old ≡ length a.x-initial.old'), 'same length')
        self.assertEqual(invariant('λ a. length a.x.old ≡ length a.args.x.old'), 'same length')
        self.assertEqual(invariant('λ a. length a.x.old ≡ length a.args.y.old'), 'other')
        self.assertEqual(invariant('λ s. loops.Counted s.x-initial s.x λ k. Unit'), 'counted unit')
        self.assertEqual(invariant('λ z. (z.l ≤ z.h) × (z.h ≤ length z.xs.now) × Sorted z.xs.now'),
                         'two indices plus more')
        self.assertEqual(invariant('λ z. (z.l ≤ z.h) × (z.k ≤ length z.xs.now)'), 'counter plus more')
        self.assertEqual(invariant('λ z. P z.xs → (z.l ≤ z.h) × (z.h ≤ length z.xs.now)'), 'other')
        self.assertEqual(invariant('λ z. (z.l ≤ z.h) × (P z.l → z.h ≤ length z.xs.now)'), 'other')

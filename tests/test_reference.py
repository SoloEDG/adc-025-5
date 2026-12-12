"""Cross-check the streaming engine against the whole-tree reference.

The reference recomputes every group by re-traversing the candidate's full
subtree; the engine accumulates incrementally.  Both must produce exactly the
same accepted set, the same canonical decimal strings and the same detail
counts, including for cancellation, tail members, character-reference values
and split-exponent spellings.
"""

import unittest

from xmlstream import Engine
from fixtures import build_document
from reference import reference


def engine_answers(document, queries, bindings=None, chunk_size=4096):
    engine = Engine(queries, bindings)
    data = document.encode()
    results = []
    for start in range(0, len(data), chunk_size):
        results += engine.feed(data[start:start + chunk_size])
    results += engine.finish()
    return {
        (result.node_id, result.query): {
            'aggregate_value': result.aggregate_value,
            'detail_count': result.detail_count,
        }
        for result in results
    }, engine


class WholeTreeEquivalence(unittest.TestCase):
    def check(self, document, queries, bindings=None):
        direct, engine = engine_answers(document, queries, bindings)
        oracle = reference(document, queries, bindings)
        self.assertEqual(direct, oracle)
        # Rejected groups must leave no state behind.
        self.assertEqual(engine.aggregation.active, 0)
        self.assertEqual(engine.retention.active, {})
        self.assertEqual(engine.retention.bytes_live, 0)
        self.assertEqual(engine.results.left, {})
        self.assertEqual(len(engine.results.pending), 0)
        self.assertTrue(engine.document_valid)

    def test_small_dense(self):
        document = build_document(seed=3, orders=120, max_details=120,
                                  max_order_depth=3)
        self.check(document, {
            'q': '//g:order[sum(line/detail/@amount) in [-1e9, 1e9]]',
        }, {'g': 'urn:g'})

    def test_deep_paths(self):
        document = build_document(seed=5, orders=150, max_details=200,
                                  max_order_depth=4)
        self.check(document, {
            'q': '//g:order[sum(line/sub/detail/@amount) in [-1e12, 1e12] '
                 'count in [0, 400] empty=allow]',
        }, {'g': 'urn:g'})

    def test_namespaced_and_wildcard(self):
        document = build_document(seed=9, orders=80, max_details=100,
                                  max_order_depth=2)
        self.check(document, {
            'q': '//g:order[sum(line/*/detail/@amount) in [-1e6, 1e6] '
                 'empty=allow]',
            'plain': '//g:order',
        }, {'g': 'urn:g'})

    def test_tiny_bounds_force_rejections(self):
        document = build_document(seed=11, orders=100, max_details=100,
                                  max_order_depth=2)
        self.check(document, {
            'q': '//g:order[sum(line/detail/@amount) in [0, 0] count in [1, 5]]',
        }, {'g': 'urn:g'})

    def test_chunk_boundary_equivalence(self):
        document = build_document(seed=13, orders=40, max_details=60,
                                  max_order_depth=3)
        queries = {'q': '//g:order[sum(line/detail/@amount) in [-1e9, 1e9]]'}
        expected = reference(document, queries, {'g': 'urn:g'})
        for chunk in (1, 2, 5, 17, 4096):
            direct, _ = engine_answers(document, queries, {'g': 'urn:g'}, chunk)
            self.assertEqual(direct, expected, chunk)

    def test_cancellation_tail_and_expressions(self):
        document = (
            '<r xmlns="urn:g">'
            '<order id="a"><line><detail amount="0.1"/><detail amount="0.2"/>'
            '<detail amount="-0.3"/></line></order>'
            '<order id="b"><line><detail amount="1e-18"/><detail amount="-1e-18"/>'
            '<detail amount="&#49;.5e0"/></line></order>'
            '<order id="c"><line><detail amount="12.34e-2"/></line></order>'
            '<order id="d"><line><detail amount="9"/><detail amount="1e-100"/>'
            '<detail amount="-9"/><detail amount="-1e-100"/></line></order>'
            '</r>'
        )
        queries = {'q': '//g:order[sum(g:line/g:detail/@amount) in [-1, 2] empty=reject]'}
        self.check(document, queries, {'g': 'urn:g'})
        direct, _ = engine_answers(document, queries, {'g': 'urn:g'})
        self.assertIn((2, 'q'), direct)
        self.assertEqual(direct[2, 'q']['aggregate_value'], '0')
        self.assertEqual(direct[2, 'q']['detail_count'], 3)
        self.assertIn((7, 'q'), direct)
        self.assertEqual(direct[7, 'q']['aggregate_value'], '1.5')
        self.assertIn((12, 'q'), direct)
        self.assertEqual(direct[12, 'q']['aggregate_value'], '0.1234')
        self.assertIn((15, 'q'), direct)
        self.assertEqual(direct[15, 'q']['aggregate_value'], '0')
        self.assertEqual(direct[15, 'q']['detail_count'], 4)


if __name__ == '__main__':
    unittest.main()

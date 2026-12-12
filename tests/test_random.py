"""Randomised differential audit: engine vs whole-tree oracle.

Each case generates a synthetic document, runs the engine with a random chunk
size and compares the complete accepted set (node ids, canonical totals,
detail counts) with the independently implemented oracle.  The oracle
re-traverses each candidate's complete subtree and uses its own decimal code,
so agreement is evidence about semantics, not about shared helpers.
"""

import random
import unittest

from fixtures import build_document
from reference import reference
from xmlstream import Engine

QUERIES = {
    'depth1': ('//g:order[sum(g:line/g:detail/@amount) in [-1e12, 1e12] '
               'count in [0, 400] empty=allow]'),
    'depth2': ('//g:order[sum(g:line/g:sub/g:detail/@amount) in [-1e12, 1e12] '
               'empty=allow]'),
    'wild': ('//g:order[sum(g:line/*/g:detail/@amount) in [-1e12, 1e12] '
             'empty=allow]'),
}
BINDINGS = {'g': 'urn:g'}


def run_engine(document, queries, bindings, chunk):
    engine = Engine(queries, bindings)
    data = document.encode()
    results = []
    for start in range(0, len(data), chunk):
        results += engine.feed(data[start:start + chunk])
    results += engine.finish()
    direct = {(r.node_id, r.query): {
        'aggregate_value': r.aggregate_value, 'detail_count': r.detail_count}
        for r in results}
    return direct, engine


class RandomisedDifferential(unittest.TestCase):
    def test_many_seeds(self):
        rng = random.Random(2024)
        cases = [(rng.randrange(1000), rng.randrange(20, 60), rng.randrange(30, 90),
                  rng.randrange(1, 5), rng.choice(sorted(QUERIES)),
                  rng.choice([1, 2, 3, 7, 64, 1024]))
                 for _ in range(12)]
        for seed, orders, details, depth, name, chunk in cases:
            document = build_document(seed=seed, orders=orders,
                                      max_details=details,
                                      max_order_depth=depth)
            # The fixture declares urn:g as default namespace, so the engine
            # binds the same URI to an explicit prefix while the ElementTree
            # oracle sees the default namespace directly.
            engine_queries = {name: QUERIES[name]}

            direct, engine = run_engine(document, engine_queries, BINDINGS,
                                        chunk)
            oracle = reference(document.encode(), {name: QUERIES[name]},
                               BINDINGS)
            self.assertEqual(direct, oracle,
                             'seed=%s orders=%s details=%s depth=%s chunk=%s'
                             % (seed, orders, details, depth, chunk))
            self.assertEqual(engine.aggregation.active, 0)
            self.assertEqual(engine.retention.bytes_live, 0)
            self.assertEqual(engine.results.left, {})


if __name__ == '__main__':
    unittest.main()

"""Correctness and performance audit of closed-group aggregation.

Two independent oracles are used:

* ``tests/reference.py`` - ElementTree parse, per-candidate complete-subtree
  re-traversal, its *own* exact decimal reader and summation.  Correctness
  only (C parser, so it is not a time baseline).
* ``benchmarks/tree_reference.py`` - the same whole-tree algorithm on the
  project's Python/expat input layer.  This is the time/peak-state baseline
  the engine must beat, with five rounds each and all rounds retained.
"""

import argparse
import json
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))

from fixtures import build_document  # noqa: E402
from reference import reference  # noqa: E402
from tree_reference import TreeReference  # noqa: E402
from xmlstream import Engine  # noqa: E402

QUERY = ('//g:order[sum(g:line/g:detail/@amount) in [-1e14, 1e14] '
         'count in [0, 2000] empty=allow]')
BINDINGS = {'g': 'urn:g'}
CHUNK = 65536
ROUNDS = 5


def chunks_from(data):
    for start in range(0, len(data), CHUNK):
        yield data[start:start + CHUNK]


def stream_round(data):
    tracemalloc.start()
    started = time.perf_counter()
    engine = Engine({'q': QUERY}, BINDINGS)
    delivered = 0
    peak_open = 0
    peak_queue = 0
    for chunk in chunks_from(data):
        delivered += len(engine.feed(chunk))
        peak_open = max(peak_open, engine.aggregation.active)
        peak_queue = max(peak_queue, len(engine.results.pending))
    delivered += len(engine.finish())
    elapsed = time.perf_counter() - started
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return {
        'seconds': elapsed,
        'peak_bytes': peak,
        'results': delivered,
        'max_open_groups': peak_open,
        'max_queued_candidates': peak_queue,
        'residual': {
            'open_groups': engine.aggregation.active,
            'retained_bytes': engine.retention.bytes_live,
            'queued_candidates': len(engine.results.pending),
            'result_bookkeeping': len(engine.results.left),
        },
    }


def tree_round(data):
    tracemalloc.start()
    started = time.perf_counter()
    values, payloads = TreeReference({'q': QUERY}, BINDINGS).run(chunks_from(data))
    elapsed = time.perf_counter() - started
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return {'seconds': elapsed, 'peak_bytes': peak, 'results': len(values),
            'payloads': len(payloads)}


def summarise(rounds):
    return {
        'seconds_median': statistics.median(r['seconds'] for r in rounds),
        'seconds_all': [r['seconds'] for r in rounds],
        'peak_bytes_max': max(r['peak_bytes'] for r in rounds),
        'peak_bytes_all': [r['peak_bytes'] for r in rounds],
        'results': rounds[0]['results'],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--orders', type=int, default=1000)
    parser.add_argument('--details', type=int, default=1000)
    parser.add_argument('--depth', type=int, default=4)
    parser.add_argument('--seed', type=int, default=21)
    parser.add_argument('--rounds', type=int, default=ROUNDS)
    parser.add_argument('--no-oracle', action='store_true')
    parser.add_argument('--keep', default=None)
    options = parser.parse_args()

    workdir = options.keep or tempfile.mkdtemp(prefix='xmlstream-audit-')
    document = build_document(seed=options.seed, orders=options.orders,
                              max_details=options.details,
                              max_order_depth=options.depth)
    data = document.encode()
    path = str(Path(workdir) / 'fixture.xml')
    with open(path, 'wb') as handle:
        handle.write(data)

    report = {
        'python': sys.version,
        'platform': platform.platform(),
        'protocol': ('warm-up 1 + %d measured rounds per mode; all rounds '
                     'retained; median time; actual per-round tracemalloc '
                     'peak; delivered results consumed immediately' % options.rounds),
        'fixture': {'bytes': len(data), 'seed': options.seed,
                    'orders_requested': options.orders,
                    'max_details': options.details,
                    'max_order_depth': options.depth,
                    'chunk': CHUNK},
        'query': QUERY,
        'fixture_path': path,
    }

    stream_round(data)
    tree_round(data)

    stream = [stream_round(data) for _ in range(options.rounds)]
    tree = [tree_round(data) for _ in range(options.rounds)]
    report['raw'] = {'stream': stream, 'tree': tree}
    report['stream'] = summarise(stream)
    report['tree'] = summarise(tree)
    report['pairs'] = {
        'time_ratio_median': (report['stream']['seconds_median']
                              / report['tree']['seconds_median']),
        'peak_ratio_max': (report['stream']['peak_bytes_max']
                           / report['tree']['peak_bytes_max']),
        'time_within_reference': (report['stream']['seconds_median']
                                  <= report['tree']['seconds_median']),
        'peak_within_reference': (report['stream']['peak_bytes_max']
                                  <= report['tree']['peak_bytes_max']),
    }

    if not options.no_oracle:
        oracle = reference(data, {'q': QUERY}, BINDINGS)
        engine = Engine({'q': QUERY}, BINDINGS)
        delivered = []
        for chunk in chunks_from(data):
            delivered += engine.feed(chunk)
        delivered += engine.finish()
        direct = {(r.node_id, r.query): {'aggregate_value': r.aggregate_value,
                                         'detail_count': r.detail_count}
                  for r in delivered}
        tree_values, _payloads = TreeReference({'q': QUERY}, BINDINGS).run(
            chunks_from(data))
        report['correctness'] = {
            'oracle_candidates': len(oracle),
            'engine_candidates': len(direct),
            'tree_candidates': len(tree_values),
            'engine_matches_oracle': direct == oracle,
            'tree_matches_oracle': tree_values == oracle,
        }

    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()

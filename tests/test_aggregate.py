import unittest
from decimal import Decimal

from xmlstream import Engine
from xmlstream.numeric import parse_decimal


def run(xml, queries, bindings=None, chunk=None):
    engine = Engine(queries, bindings)
    data = xml.encode() if isinstance(xml, str) else xml
    out = []
    if chunk:
        for i in range(0, len(data), chunk):
            out += engine.feed(data[i:i + chunk])
    else:
        out += engine.feed(data)
    out += engine.finish()
    return out, engine


class AggregatePath(unittest.TestCase):
    def test_closed_group_totals(self):
        xml = (
            '<r>'
            '<order id="1"><line><detail amount="1.5"/>'
            '<detail amount="2"/></line><line><detail amount="-0.5"/></line></order>'
            '<order id="2"><line><detail amount="4"/></line></order>'
            '<order id="3"><line><detail amount="100"/></line></order>'
            '<order id="4"/>'
            '</r>'
        )
        results, engine = run(
            xml,
            {'q': '//order[sum(line/detail/@amount) in [0, 3] '
                  'count in [1, 10] empty=reject]'},
        )
        self.assertEqual([(r.node_id, r.aggregate_value, r.detail_count) for r in results],
                         [(2, '3', 3)])
        self.assertTrue(engine.document_valid)

    def test_empty_flag(self):
        xml = '<r><order id="1"/><order id="2"><line><detail amount="0"/></line></order></r>'
        rejected, _ = run(xml, {'q': '//order[sum(line/detail/@amount) in [0, 0]]'})
        accepted, _ = run(xml, {'q': '//order[sum(line/detail/@amount) in [0, 0]]'})
        self.assertEqual([(r.node_id, r.aggregate_value, r.detail_count) for r in accepted],
                         [(3, '0', 1)])
        allowed, _ = run(
            xml, {'q': '//order[sum(line/detail/@amount) in [0, 0] empty=allow]'}
        )
        self.assertEqual([(r.node_id, r.detail_count) for r in allowed], [(2, 0), (3, 1)])

    def test_nested_orders_use_relative_path(self):
        xml = (
            '<r>'
            '<order id="outer"><detail amount="1"/>'
            '<order id="inner"><detail amount="10"/>'
            '<line><detail amount="2"/></line></order>'
            '<line><detail amount="3"/></line></order>'
            '</r>'
        )
        results, _ = run(
            xml, {'q': '//order[sum(detail/@amount) in [0, 100] empty=reject]'}
        )
        self.assertEqual([(r.node_id, r.aggregate_value, r.detail_count) for r in results],
                         [(2, '1', 1), (4, '10', 1)])
        results, _ = run(
            xml, {'q': '//order[sum(line/detail/@amount) in [0, 100] empty=reject]'}
        )
        self.assertEqual([(r.node_id, r.aggregate_value, r.detail_count) for r in results],
                         [(2, '3', 1), (4, '2', 1)])

    def test_wildcard_intermediate(self):
        xml = '<r><order><a><d v="1"/></a><b><d v="2"/></b><c><x/></c></order></r>'
        results, _ = run(
            xml, {'q': '//order[sum(*/d/@v) in [3, 3] count in [2, 2]]'}
        )
        self.assertEqual([(r.node_id, r.aggregate_value, r.detail_count) for r in results],
                         [(2, '3', 2)])

    def test_name_mismatch_is_not_a_member(self):
        xml = '<r><order><line><detail amount="1"/></line><other><detail amount="50"/></other></order></r>'
        results, _ = run(xml, {'q': '//order[sum(line/detail/@amount) in [1, 1]]'})
        self.assertEqual([(r.node_id, r.aggregate_value) for r in results], [(2, '1')])

    def test_bad_member_rejects_group(self):
        for detail in ('<detail/>', '<detail amount="x"/>', '<detail amount="1e3"/>',
                       '<detail amount="1234567890123456789"/>'):
            xml = ('<r><order id="bad"><line><detail amount="1"/></line><line>'
                   + detail + '</line></order><order id="ok"><line>'
                   '<detail amount="1"/></line></order></r>')
            results, engine = run(xml, {'q': '//order[sum(line/detail/@amount) in [1, 1]]'})
            self.assertEqual([(r.node_id, r.aggregate_value) for r in results], [(7, '1')],
                             detail)
            self.assertEqual(engine.aggregation.active, 0)

    def test_exact_cancellation_and_tail(self):
        xml = (
            '<r><order amount="x"><line><detail v="0.1"/><detail v="0.2"/>'
            '<detail v="-0.3"/><detail v="1e-30"/></line></order>'
            '<order><line><detail v="0.1"/><detail v="0.2"/>'
            '<detail v="-0.3"/></line></order></r>'
        )
        results, _ = run(
            xml, {'q': '//order[sum(line/detail/@v) in [0.000000000000000000000000000001, 0.000000000000000000000000000001]]'}
        )
        self.assertEqual([(r.node_id, r.aggregate_value) for r in results], [(2, '0.000000000000000000000000000001')])
        results, _ = run(xml, {'q': '//order[sum(line/detail/@v) in [0, 0]]'})
        self.assertEqual([(r.node_id, r.aggregate_value) for r in results], [(8, '0')])

    def test_mixed_with_plain_query(self):
        xml = '<r><order id="1"><line><detail v="1"/></line></order><order id="2"><line><detail v="9"/></line></order></r>'
        results, _ = run(
            xml,
            {'agg': '//order[sum(line/detail/@v) in [0, 5]]', 'plain': '//order'},
        )
        self.assertEqual(
            [(r.node_id, r.query, r.detail_count) for r in results],
            [(2, 'agg', 1), (2, 'plain', None), (5, 'plain', None)],
        )
        # A rejected aggregate must not suppress a plain result on the same
        # node; the plain payload has to stay materialised.
        for result in results:
            if result.node_id == 5:
                self.assertTrue(result.xml.startswith('<order id="2">'))

    def test_rejected_aggregate_keeps_plain_payload(self):
        xml = b'<r><order id="1"><detail v="9"/></order></r>'
        engine = Engine({'agg': '//order[sum(detail/@v) in [0, 5]]', 'plain': '//order'})
        out = engine.feed(xml) + engine.finish()
        self.assertEqual([(r.node_id, r.query) for r in out], [(2, 'plain')])
        self.assertIn('v="9"', out[0].xml)
        self.assertEqual(engine.results.left, {})

    def test_chunk_invariance(self):
        xml = ('<r><order id="1"><line><detail v="1.5"/><detail v="2.5"/></line>'
               '<line><detail v="-1"/></line></order><order id="2">'
               '<line><detail v="7"/></line></order></r>')
        expected, _ = run(xml, {'q': '//order[sum(line/detail/@v) in [3, 3] count in [3, 3]]'})
        for chunk in (1, 2, 3, 7, 4096):
            self.assertEqual(
                run(xml, {'q': '//order[sum(line/detail/@v) in [3, 3] count in [3, 3]]'},
                    chunk=chunk)[0],
                expected,
            )

    def test_confirmations(self):
        e = Engine({'q': '//order[sum(line/detail/@v) in [1, 1]]'})
        first = e.feed(b'<r><order><line><detail v="1"/></line></order><order><line><detail v="2"/>')
        self.assertEqual([(r.node_id, r.aggregate_value) for r in first], [(2, '1')])
        results = e.feed(b'</line><line><detail v="-1"/></line></order></r>')
        self.assertEqual([(r.node_id, r.aggregate_value) for r in results], [(5, '1')])
        self.assertEqual(e.finish(), [])
        self.assertTrue(all(r.confirmation == 'subtree_closed' for r in results))
        self.assertTrue(results[0].xml.startswith('<order>'))
        self.assertEqual(e.aggregation.active, 0)
        self.assertEqual(e.retention.bytes_live, 0)
        self.assertEqual(e.results.left, {})

    def test_abort_clears_open_groups(self):
        e = Engine({'q': '//order[sum(line/detail/@v) in [1, 1]]'})
        e.feed(b'<r><order><line><detail v="1"/>')
        with self.assertRaises(ValueError):
            e.feed(b'</bad>')
        self.assertEqual(e.aggregation.active, 0)
        self.assertEqual(e.retention.active, {})
        with self.assertRaises(ValueError):
            e.finish()

    def test_unfinished_parent_blocks_child(self):
        e = Engine({'q': '//order[sum(detail/@v) in [1, 1]]'})
        out = e.feed(b'<r><order><detail v="1"/><order><detail v="1"/></order>')
        self.assertEqual(out, [])
        out = e.feed(b'</order></r>')
        self.assertEqual([r.node_id for r in out], [2, 4])
        self.assertEqual(e.finish(), [])


class NumericRules(unittest.TestCase):
    def test_lexical(self):
        self.assertEqual(parse_decimal(' 1.50 '), Decimal('1.50'))
        self.assertEqual(parse_decimal('+5.'), Decimal('5'))
        self.assertEqual(parse_decimal('.5'), Decimal('0.5'))
        self.assertEqual(parse_decimal('1e+3'), Decimal('1E+3'))
        self.assertEqual(parse_decimal('0001.20'), Decimal('1.20'))
        self.assertEqual(parse_decimal('123456789012345678'), Decimal('123456789012345678'))

    def test_rejections(self):
        for bad in ('', '   ', '1,5', '1_0', '1.2.3', '1e', '--1', '0x10',
                    '1234567890123456789', '1e101', '1e-101', '.0001e-97'):
            with self.assertRaises(ValueError, msg=bad):
                parse_decimal(bad)

    def test_18_digit_boundaries(self):
        self.assertEqual(parse_decimal('12345678901234567.8'),
                         Decimal('12345678901234567.8'))
        self.assertEqual(parse_decimal('1.00000000000000001'),
                         Decimal('1.00000000000000001'))
        self.assertEqual(parse_decimal('0.000000000000000001'), Decimal('1e-18'))
        self.assertEqual(parse_decimal('1e100'), Decimal('1E+100'))
        with self.assertRaises(ValueError):
            parse_decimal('1e1000')

    def test_zero_forms(self):
        for zero in ('0', '-0', '+0.000', '0e5', '-.0'):
            self.assertEqual(parse_decimal(zero), 0)


class QuerySyntax(unittest.TestCase):
    def test_aggregate_syntax_errors(self):
        bad = [
            '//x[sum(line//d/@v) in [1, 2]]',
            '//x[sum(/line/@v) in [1, 2]]',
            '//x[sum(line/@v) in [1, 2]/y',
            '//x[sum(line/@v) in [1, 2] count in [2, 1]]',
            '//x[sum(line/@v) in [2, 1]]',
            '//x[sum(line/@v) in [1, 2] empty=maybe]',
            '//x[sum(line/@*) in [1, 2]]',
            '//x[sum(line/@v) in [1, 2]][sum(line/@v) in [1, 2]]',
        ]
        for query in bad:
            with self.assertRaises(ValueError, msg=query):
                Engine({'q': query})

    def test_existing_subset_unchanged(self):
        for query in ('//x[last()]', '//x[y="ok"]', '//x|//y', '//x[@a="1"][@b="2"]'):
            with self.assertRaises(ValueError, msg=query):
                Engine({'q': query})


if __name__ == '__main__':
    unittest.main()

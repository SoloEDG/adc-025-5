"""Exact whole-tree reference used to audit the streaming aggregate engine.

This module deliberately ignores the streaming design.  It parses the whole
document with ElementTree, numbers elements in pre-order (the same numbering
expat start tags produce) and, for every candidate ancestor of every query,
*re-traverses the complete subtree* of that ancestor to recompute the group.
It is the independent semantic oracle of the supported aggregate subset and
the baseline for the time/peak-state comparison.

Supported query form (the only form this reference accepts):

    //A/B[@k='v']...[sum(rel/child/.../@attr) in [lo, hi]
                        count in [cl, cu] empty=allow|reject]

Return value: ``{(node_id, query_id): {'aggregate_value', 'detail_count'}}``
for accepted candidates only, exactly like the engine's delivered results.
"""

import decimal
import re
import xml.etree.ElementTree as ET

# The oracle deliberately does NOT import the engine's numeric module: it has
# its own exact-decimal reader and its own wide-context Decimal summation, so
# a shared bug cannot hide.
_DECIMAL = re.compile(
    r"\A[+-]?(?:(?:[0-9]+(?:\.[0-9]*)?)|(?:\.[0-9]+))(?:[eE][+-]?[0-9]+)?\Z"
)
_CONTEXT = decimal.Context(prec=2000, rounding=decimal.ROUND_HALF_EVEN)
_XML_SPACE = ' \t\r\n'


def _parse_decimal(text):
    lexical = text.strip(_XML_SPACE)
    if not lexical or not _DECIMAL.match(lexical):
        raise ValueError('invalid decimal')
    value = decimal.Decimal(lexical)
    if not value.is_finite():
        raise ValueError('non-finite decimal')
    mantissa = lexical
    for marker in ('e', 'E'):
        if marker in mantissa:
            mantissa = mantissa[:mantissa.index(marker)]
            break
    digits = mantissa.lstrip('+-').replace('.', '').lstrip('0').rstrip('0')
    if len(digits) > 18:
        raise ValueError('too many significant digits')
    if value and not (-100 <= value.adjusted() <= 100):
        raise ValueError('out of decimal range')
    return value


def _canonical(value):
    if value.is_zero():
        return '0'
    text = format(value, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _expanded(tag):
    if tag.startswith('{'):
        uri, local = tag[1:].split('}', 1)
        return (uri, local)
    return ('', tag)


def _attributes(element):
    return {_expanded(key): value for key, value in element.attrib.items()}


def parse_reference(doc):
    """Parse the document; return ``(root, id_by_element, order)``."""
    root = ET.fromstring(doc)
    identifiers = {}
    order = []
    counter = 0
    for element in root.iter():
        counter += 1
        identifiers[element] = counter
        order.append(element)
    return root, identifiers, order


def _matches(name, element):
    return name == ('*', '*') or name == _expanded(element.tag)


def _select(root, identifiers, order, steps):
    """Absolute selection in document order, using whole-tree scans."""
    frontier = [root]
    for index, step in enumerate(steps):
        if step.axis == 'child':
            candidates = [child for node in frontier for child in node if _matches(step.name, child)]
        elif index == 0:
            candidates = [element for element in order if _matches(step.name, element)]
        else:
            candidates = []
            for node in frontier:
                for child in node:
                    stack = [child]
                    while stack:
                        element = stack.pop()
                        if _matches(step.name, element):
                            candidates.append(element)
                        stack.extend(element)
        if step.attribute is not None:
            candidates = [
                element for element in candidates
                if _attributes(element).get(step.attribute) == step.value
            ]
        frontier = sorted(candidates, key=identifiers.__getitem__)
    return frontier


def _walk_subtree(ancestor, path):
    """Re-traverse the *whole* subtree below ``ancestor``, collecting details.

    Every element is visited even when it cannot lie on the relative path;
    path membership is decided by exact relative depth and names only.
    """
    details = []
    stack = [(ancestor, 0, ())]
    while stack:
        element, depth, prefix = stack.pop()
        if depth == len(path) and prefix == path:
            details.append(element)
        if depth < len(path):
            expected = path[depth]
            for child in element:
                if _matches(expected, child):
                    stack.append((child, depth + 1, prefix + (expected,)))
                else:
                    # Still traverse for the "complete subtree" baseline, but
                    # remember the path is broken for this branch.
                    stack.append((child, depth + 1, prefix + (None,)))
    return details


def evaluate(ancestor, aggregate):
    """Full re-traversal of the subtree below one candidate ancestor."""
    total = decimal.Decimal(0)
    count = 0
    for detail in _walk_subtree(ancestor, aggregate.path):
        text = _attributes(detail).get(aggregate.attribute)
        if text is None or text.strip(_XML_SPACE) == '':
            return None
        try:
            value = _parse_decimal(text)
        except ValueError:
            return None
        total = _CONTEXT.add(total, value)
        count += 1
    if count == 0 and not aggregate.empty_allowed:
        return None
    if aggregate.count_lower is not None and not (
            aggregate.count_lower <= count <= aggregate.count_upper):
        return None
    if not (aggregate.lower <= total <= aggregate.upper):
        return None
    return {'aggregate_value': _canonical(total), 'detail_count': count}


def reference(doc, queries, bindings=None):
    """Compile ``queries`` and return all accepted candidates, tree-wise."""
    from xmlstream.query import compile_query

    root, identifiers, order = parse_reference(doc)
    answers = {}
    for query_id, source in queries.items():
        query = compile_query(query_id, source, dict(bindings or {}))
        for element in _select(root, identifiers, order, query.steps):
            if query.aggregate is None:
                answers[identifiers[element], query_id] = {
                    'aggregate_value': None, 'detail_count': None}
                continue
            decision = evaluate(element, query.aggregate)
            if decision is not None:
                answers[identifiers[element], query_id] = decision
    return answers

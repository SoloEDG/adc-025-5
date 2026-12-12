"""Static query compilation for the supported XML path subset.

The original subset is unchanged: absolute child/descendant paths with name
tests, ``*`` and at most one equality predicate per step.

One extension is supported: the final step may carry exactly one *closed
group aggregate* predicate::

    //order[sum(line/detail/@amount) in [-10, 10] count in [0, 100] empty=reject]

The relative path inside ``sum(...)`` is child-only (``/``), never ``//``.
That makes membership of every detail explicit: a detail contributes to the
ancestor exactly ``len(relative path)`` levels above it, and only if every
name on that path matches.  There is no "nearest order" or textual guessing.
"""

import re
from dataclasses import dataclass
from decimal import Decimal

from .numeric import decimal_scaled, parse_bound

NAME = r'(?:[A-Za-z_][\w.-]*:)?[A-Za-z_][\w.-]*'
_REL_STEP = r'(?:' + NAME + r'|\*)'
_REL = r'\s*' + _REL_STEP + r'(?:\s*/\s*' + _REL_STEP + r')*\s*'
_BOUND = r'[+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eE][+-]?\d+)?'
_ATTR_PRED = re.compile(
    r'\[\s*@(' + NAME + r')\s*=\s*([\x27\x22])([^\x27\x22]*)\2\s*\]'
)
_AGG_PRED = re.compile(
    r'\[\s*sum\s*\(\s*(' + _REL + r')\s*/\s*@\s*(' + NAME + r')\s*\)'
    r'\s*in\s*\[\s*(' + _BOUND + r')\s*,\s*(' + _BOUND + r')\s*\]'
    r'(?:\s*count\s+in\s*\[\s*(\d+)\s*,\s*(\d+)\s*\])?'
    r'(?:\s*empty\s*=\s*(allow|reject))?\s*\]'
)


@dataclass(frozen=True)
class Step:
    axis: str
    name: tuple
    attribute: object = None
    value: object = None


@dataclass(frozen=True)
class Aggregate:
    """Compiled closed-group aggregate specification."""

    path: tuple          # relative child steps; each is an expanded name
    attribute: tuple     # expanded attribute name to read on each detail
    lower: Decimal
    upper: Decimal
    count_lower: object = None
    count_upper: object = None
    empty_allowed: bool = False
    lower_scaled: tuple = (0, 0)
    upper_scaled: tuple = (0, 0)


@dataclass(frozen=True)
class Query:
    identity: str
    steps: tuple
    aggregate: object = None


def expand(name, bindings):
    if name == '*':
        return ('*', '*')
    if ':' in name:
        prefix, local = name.split(':')
        if prefix not in bindings:
            raise ValueError('unbound query prefix')
        return bindings[prefix], local
    return '', name


def _parse_aggregate(match, bindings):
    rel_text, attr, lower, upper, count_lower, count_upper, empty = match.groups()
    path = tuple(expand(part.strip(), bindings) for part in rel_text.split('/'))
    if not path:
        raise ValueError('empty aggregate path')
    low = parse_bound(lower)
    high = parse_bound(upper)
    if low > high:
        raise ValueError('aggregate lower bound exceeds upper bound')
    cl = int(count_lower) if count_lower is not None else None
    cu = int(count_upper) if count_upper is not None else None
    if cl is not None and cl > cu:
        raise ValueError('count lower bound exceeds upper bound')
    return Aggregate(
        path=path,
        attribute=expand(attr, bindings),
        lower=low,
        upper=high,
        count_lower=cl,
        count_upper=cu,
        empty_allowed=(empty == 'allow'),
        lower_scaled=decimal_scaled(low),
        upper_scaled=decimal_scaled(high),
    )


def compile_query(identity, source, bindings):
    if not isinstance(source, str) or not source.startswith('/'):
        raise ValueError('absolute path required')
    steps = []
    aggregate = None
    aggregate_at = None
    pos = 0
    while pos < len(source):
        axis = 'descendant' if source.startswith('//', pos) else 'child'
        pos += 2 if axis == 'descendant' else 1
        m = re.match(r'(' + NAME + r'|\*)', source[pos:])
        if not m:
            raise ValueError('unsupported query syntax')
        token = m.group(1)
        pos += m.end()
        attribute = None
        value = None
        saw_attr = False
        saw_agg = False
        while pos < len(source) and source[pos] == '[':
            attr_match = _ATTR_PRED.match(source, pos)
            if attr_match:
                if saw_attr:
                    raise ValueError('multiple attribute predicates')
                attribute = expand(attr_match.group(1), bindings)
                value = attr_match.group(3)
                saw_attr = True
                pos = attr_match.end()
                continue
            agg_match = _AGG_PRED.match(source, pos)
            if agg_match:
                if saw_agg or aggregate is not None:
                    raise ValueError('multiple aggregate predicates')
                if saw_attr:
                    pass  # both conditions must hold; order is irrelevant
                aggregate = _parse_aggregate(agg_match, bindings)
                aggregate_at = len(steps)
                saw_agg = True
                pos = agg_match.end()
                continue
            raise ValueError('unsupported predicate or operator')
        steps.append(Step(axis, expand(token, bindings), attribute, value))
        if pos < len(source) and source[pos] != '/':
            raise ValueError('unsupported predicate or operator')
        if pos < len(source) and source[pos:] in ('/', '//'):
            raise ValueError('incomplete path')
    if not steps:
        raise ValueError('empty path')
    if aggregate is not None and aggregate_at != len(steps) - 1:
        raise ValueError('aggregate predicate is only allowed on the final step')
    return Query(identity, tuple(steps), aggregate)

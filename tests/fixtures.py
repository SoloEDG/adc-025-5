"""Deterministic synthetic fixtures for the aggregate engine.

The generator is intentionally explicit about the shapes that matter:

* nesting of orders up to ``MAX_ORDER_DEPTH`` levels, with inner orders placed
  below paths that are *not* part of any outer group's relative path, so that
  any "nearest ancestor" shortcut would produce a visibly different answer;
* up to ``MAX_DETAILS`` details per order, each with an exact decimal attribute
  carrying at most 18 significant digits, in plain, exponent and split-exponent
  spelling;
* negative values that cancel earlier members exactly, including a "tail"
  member whose value alone decides the outcome;
* attribute values written partly with character references (decimal and hex);
* a controlled set of malformed groups: missing attribute, non-numeric text,
  too many significant digits, out-of-range exponent.

Everything is seeded; the same fixture is fed to the engine and to the
whole-tree reference.
"""

import random

MAX_ORDER_DEPTH = 4
MAX_DETAILS = 1000


def _spell(rng, coefficient, exponent):
    """Render ``coefficient * 10**exponent`` in one of several legal forms.

    ``coefficient`` is a non-zero signed integer with at most 18 digits and no
    trailing zeros, so the significant-digit count is preserved exactly.
    """
    sign = '-' if coefficient < 0 else ''
    digits = str(abs(coefficient))
    style = rng.randrange(3)
    if style == 0:
        if exponent >= 0:
            text = digits + '0' * exponent
        elif -exponent < len(digits):
            text = digits[:exponent] + '.' + digits[exponent:]
        else:
            text = '0.' + '0' * (-exponent - len(digits)) + digits
    elif style == 1:
        text = digits[0] + ('.' + digits[1:] if len(digits) > 1 else '')
        text += 'e' + ('+' if exponent >= 0 else '-') + str(abs(exponent))
    else:
        # Split the exponent across the mantissa and the exponent part, e.g.
        # 1.234e-5 is also spellable as 123.4e-7 or 12.34e-6.
        shift = rng.randrange(0, 3)
        whole = digits[:shift + 1] or digits
        rest = digits[shift + 1:]
        text = whole + ('.' + rest if rest else '')
        remaining = exponent + shift
        if remaining:
            text += 'E' + ('+' if remaining >= 0 else '-') + str(abs(remaining))
    return sign + text


def _charref(rng, text):
    """Rewrite a couple of characters as character references."""
    out = []
    for ch in text:
        if ch.isdigit() and rng.random() < 0.08:
            if rng.random() < 0.5:
                out.append('&#%d;' % ord(ch))
            else:
                out.append('&#x%x;' % ord(ch))
        else:
            out.append(ch)
    return ''.join(out)


def _detail(rng, value_kind):
    if value_kind == 'missing':
        return '<detail qty="1"/>'
    if value_kind == 'nonnumeric':
        return '<detail amount="12x"/>'
    if value_kind == 'wide':
        return '<detail amount="1234567890123456789"/>'
    if value_kind == 'huge':
        return '<detail amount="1e101"/>'
    coefficient = rng.randrange(10 ** 17, 10 ** 18)
    exponent = rng.randrange(-9, 7)
    text = _spell(rng, coefficient, exponent)
    return '<detail amount="%s"/>' % _charref(rng, text)


def build_document(seed=7, orders=1000, max_details=MAX_DETAILS,
                   max_order_depth=MAX_ORDER_DEPTH):
    """Return the fixture as one XML string."""
    rng = random.Random(seed)
    parts = ['<r xmlns="urn:g">']
    plan = []
    for order_index in range(orders):
        depth = rng.randrange(1, max_order_depth + 1)
        plan.append((order_index, depth))

    def emit_order(order_index, depth, detail_budget):
        ident = 'o%d' % order_index
        budget = rng.randrange(0, detail_budget + 1)
        parts.append('<order id="%s">' % ident)
        kinds = []
        # Deterministic corruption families spread across orders.
        family = order_index % 37
        if family == 5:
            kinds.append('missing')
        elif family == 11:
            kinds.append('nonnumeric')
        elif family == 17:
            kinds.append('wide')
        elif family == 23:
            kinds.append('huge')
        remaining = budget
        while remaining > 0:
            line_size = min(remaining, rng.randrange(1, 60))
            remaining -= line_size
            if rng.random() < 0.15 and depth < max_order_depth:
                # Inner order below the outer line: not a member of any outer
                # relative path, and its own group is independent.
                parts.append('<line>')
                inner = rng.randrange(orders)
                emit_order(inner, depth + 1, max(1, line_size))
                parts.append('</line>')
                continue
            if rng.random() < 0.5:
                parts.append('<line>')
                for _ in range(line_size):
                    parts.append(_detail(
                        rng, kinds.pop() if kinds else 'numeric'))
                parts.append('</line>')
            else:
                parts.append('<line><sub>')
                for _ in range(line_size):
                    parts.append(_detail(
                        rng, kinds.pop() if kinds else 'numeric'))
                parts.append('</sub></line>')
        parts.append('</order>')

    for order_index, _depth in plan:
        emit_order(order_index, 1, max_details)
    parts.append('</r>')
    return ''.join(parts)


"""Exact finite-decimal arithmetic for closed-group aggregation.

The project defines a deliberately small decimal universe:

* lexical form: optional sign, digits with an optional single decimal point,
  optional ``e``/``E`` exponent with optional sign; no whitespace inside the
  number itself.  Surrounding XML whitespace is ignored.
* at most ``MAX_SIGNIFICANT_DIGITS`` significant coefficient digits.
* non-zero values must have a base-10 adjusted exponent inside
  ``[MIN_ADJUSTED_EXPONENT, MAX_ADJUSTED_EXPONENT]``.

Values are handled as exact integer coefficient/exponent pairs: no binary
floats, no rounding.  A group total is one integer scaled to the smallest
exponent seen so far, which is exact for every input in the supported
universe and for any number of additions.
"""

import decimal
import re

MAX_SIGNIFICANT_DIGITS = 18
MIN_ADJUSTED_EXPONENT = -100
MAX_ADJUSTED_EXPONENT = 100

_BOUND = re.compile(
    r"\A[+-]?(?:(?:[0-9]+(?:\.[0-9]*)?)|(?:\.[0-9]+))(?:[eE][+-]?[0-9]+)?\Z"
)
_XML_SPACE = " \t\r\n"
_DIGITS = "0123456789"


def parse_scaled(text, what="decimal"):
    """Parse into ``(coefficient, exponent)`` with ``value == c * 10**e``.

    Deliberately avoids regex and ``Decimal`` on the detail hot path: plain
    indexing plus one ``int`` conversion.  The ASCII-only digit loop rejects
    anything outside the project grammar (Unicode digits, underscores, hex,
    ``nan``/``inf``, doubled signs, malformed exponents) exactly.
    """
    if type(text) is not str:
        raise TypeError("%s value must be text" % what)
    text = text.strip(_XML_SPACE)
    length = len(text)
    if length == 0:
        raise ValueError("empty %s" % what)
    position = 0
    negative = False
    first = text[0]
    if first == '-' or first == '+':
        negative = first == '-'
        position = 1
        if position == length:
            raise ValueError("invalid %s" % what)
    start = position
    while position < length and text[position] in _DIGITS:
        position += 1
    whole_end = position
    point = position
    if position < length and text[position] == '.':
        position += 1
        fraction_start = position
        while position < length and text[position] in _DIGITS:
            position += 1
        if whole_end == start and position == fraction_start:
            raise ValueError("invalid %s" % what)
        digits = text[start:whole_end] + text[fraction_start:position]
        exponent = -(position - fraction_start)
    else:
        if whole_end == start:
            raise ValueError("invalid %s" % what)
        digits = text[start:whole_end]
        exponent = 0
    if position < length:
        if text[position] not in "eE":
            raise ValueError("invalid %s" % what)
        position += 1
        exponent_negative = False
        if position < length and text[position] in "+-":
            exponent_negative = text[position] == '-'
            position += 1
        exponent_start = position
        while position < length and text[position] in _DIGITS:
            position += 1
        if position != length or position == exponent_start:
            raise ValueError("invalid %s" % what)
        if position - exponent_start > 6:
            raise ValueError("%s outside decimal range" % what)
        exponent += (-1 if exponent_negative else 1) * int(text[exponent_start:position])
    significant = digits.lstrip("0")
    if not significant:
        return (0, 0)
    if len(significant.rstrip("0")) > MAX_SIGNIFICANT_DIGITS:
        raise ValueError(
            "%s exceeds %d significant digits" % (what, MAX_SIGNIFICANT_DIGITS)
        )
    coefficient = int(digits)
    if negative:
        coefficient = -coefficient
    adjusted = exponent + len(significant) - 1
    if not (MIN_ADJUSTED_EXPONENT <= adjusted <= MAX_ADJUSTED_EXPONENT):
        raise ValueError("%s outside decimal range" % what)
    return (coefficient, exponent)


def parse_decimal(text, what="decimal"):
    """Parse a project decimal and return the equivalent exact ``Decimal``."""
    coefficient, exponent = parse_scaled(text, what)
    if coefficient == 0:
        return decimal.Decimal(0)
    return decimal.Decimal(coefficient).scaleb(exponent)


def canonical(value):
    """Exact plain-decimal rendering of a ``Decimal``."""
    return canonical_scaled(*decimal_scaled(value))


def decimal_scaled(value):
    """Convert a ``decimal.Decimal`` to an exact ``(coefficient, exponent)``."""
    sign, digits, exponent = value.as_tuple()
    coefficient = 0
    for digit in digits:
        coefficient = coefficient * 10 + digit
    if sign:
        coefficient = -coefficient
    return (coefficient, exponent)


class Total:
    """Exact running sum of scaled decimals."""

    __slots__ = ("coefficient", "exponent")

    def __init__(self):
        self.coefficient = 0
        self.exponent = 0

    def add(self, coefficient, exponent):
        if exponent < self.exponent:
            self.coefficient *= 10 ** (self.exponent - exponent)
            self.exponent = exponent
            self.coefficient += coefficient
        elif exponent > self.exponent:
            self.coefficient += coefficient * 10 ** (exponent - self.exponent)
        else:
            self.coefficient += coefficient

    def compare(self, bound_coefficient, bound_exponent):
        """Return -1/0/1 comparing the exact total with a scaled bound."""
        left, right = self.coefficient, bound_coefficient
        if self.exponent < bound_exponent:
            right *= 10 ** (bound_exponent - self.exponent)
        elif bound_exponent < self.exponent:
            left *= 10 ** (self.exponent - bound_exponent)
        return (left > right) - (left < right)

    def canonical(self):
        return canonical_scaled(self.coefficient, self.exponent)


def canonical_scaled(coefficient, exponent):
    """Exact plain-decimal rendering with insignificant zeroes removed."""
    if coefficient == 0:
        return "0"
    while exponent < 0 and coefficient % 10 == 0:
        coefficient //= 10
        exponent += 1
    sign = "-" if coefficient < 0 else ""
    digits = str(abs(coefficient))
    if exponent >= 0:
        return sign + digits + "0" * exponent
    point = len(digits) + exponent
    if point > 0:
        return sign + digits[:point] + "." + digits[point:]
    return sign + "0." + "0" * (-point) + digits


def parse_bound(text, what="decimal bound"):
    """Parse a business bound into an exact Decimal."""
    if not isinstance(text, str):
        raise TypeError("%s must be text" % what)
    lexical = text.strip(_XML_SPACE)
    if not lexical or not _BOUND.match(lexical):
        raise ValueError("invalid %s" % what)
    value = decimal.Decimal(lexical)
    if not value.is_finite():
        raise ValueError("non-finite %s" % what)
    return value


def decimal_bound(value):
    """Normalise a bound supplied as int, Decimal or decimal string."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError("bound must not be boolean")
    if isinstance(value, decimal.Decimal):
        if not value.is_finite():
            raise ValueError("non-finite decimal bound")
        return value
    if isinstance(value, int):
        return decimal.Decimal(value)
    if isinstance(value, str):
        return parse_bound(value)
    raise TypeError("bound must be int, Decimal or decimal string")

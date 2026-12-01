"""The finite-v1 numeric profile against Python's decimal module, and the browser's recorded fixtures."""

from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal as Reference, localcontext
import json
import random

import pytest

from evlet.calc import CalcError, Num, add, compare, div, mul, parse, quantize, sub, text, to_decimal, total
from finite_fixtures import NUMERIC, collect
from support import ROOT

OPERATIONS = {'add': add, 'sub': sub, 'mul': mul, 'div': div}


def reference(op, a, b):
    with localcontext() as context:
        context.prec = 200
        x, y = Reference(a), Reference(b)
        if op == 'div':
            return (x / y).quantize(Reference('1e-18'), rounding=ROUND_HALF_UP).normalize()
        return {'add': x + y, 'sub': x - y, 'mul': x * y}[op].normalize()


def plain(value):
    return format(value, 'f') if value != 0 else '0'


def test_operations_match_the_decimal_reference():
    pairs = [(op, a, b) for op, a, b in NUMERIC if op in OPERATIONS]
    generator = random.Random(11)
    for _ in range(300):
        a = str(generator.randint(-10**12, 10**12)) + '.' + str(generator.randint(0, 999999)).zfill(6)
        b = str(generator.randint(1, 10**9)) + '.' + str(generator.randint(0, 99)).zfill(2)
        pairs += [(op, a, b) for op in OPERATIONS]
    for op, a, b in pairs:
        assert text(OPERATIONS[op](parse(a), parse(b))) == plain(reference(op, a, b)), (op, a, b)


def test_quantize_rounds_half_up_by_default_and_half_even_on_request():
    assert text(quantize(parse('1.005'), 2)) == '1.01' and text(quantize(parse('-1.005'), 2)) == '-1.01'
    assert text(quantize(parse('1.004999'), 2)) == '1' and text(quantize(parse('-0.0'), 0)) == '0'
    generator = random.Random(11)
    for _ in range(500):
        value = str(generator.randint(-10**8, 10**8)) + '.' + str(generator.randint(0, 999)).rjust(3, '0')
        scale = generator.randint(0, 2)
        with localcontext() as context:
            context.prec = 60
            expected = Reference(value).quantize(Reference(1).scaleb(-scale), rounding=ROUND_HALF_EVEN)
        assert parse(text(quantize(parse(value), scale, 'half_even'))) == parse(str(expected)), (value, scale)


def test_division_keeps_eighteen_places_and_sums_check_their_range():
    assert text(div(parse('0.000000000000000001'), parse('2'))) == '0.000000000000000001'
    assert text(div(parse('-0.000000000000000001'), parse('2'))) == '-0.000000000000000001'
    big = parse('9' * 40)
    # An intermediate sum may exceed 40 digits; only the result must fit.
    assert text(total([big, big, Num(-int('9' * 40), 0)])) == '9' * 40
    with pytest.raises(CalcError, match='COMPUTE_RANGE_ERROR'):
        total([big, big])
    assert compare(parse('1.10'), parse('1.1')) == 0 and parse('1.10') == parse('1.1')
    assert to_decimal(parse('1234567890123456789012345678.12345')) == Reference('1234567890123456789012345678.12345')


@pytest.mark.parametrize('value', ['1e5', 'NaN', 'Infinity', '1.', '.5', '01', True, 1.5, '1' * 129, 2**60,
                                   '0.' + '1' * 37, Reference('1E+5000')])
def test_parse_refuses_values_outside_the_profile(value):
    with pytest.raises(CalcError):
        parse(value)


def test_browser_fixtures_match_what_python_computes():
    path = ROOT / 'frontend/src/evlet/tests/finite-fixtures.json'
    assert json.loads(path.read_text()) == json.loads(json.dumps(collect())), 'Run scripts/generate_finite_fixtures.py'

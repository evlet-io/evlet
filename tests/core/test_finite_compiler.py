"""Finite-v1 authoring and compiler checks: cycles, types, Link paths, formula helpers, rounding and formula hashes."""

import pytest

from evlet import Boolean, Child, Currency, Date, DateTime, Decimal, Integer, Link, Model, Registry, Select, Table, Text
from evlet.calc import (CalcError, D, Document, Expr, F, absolute, choose, coalesce, days, formula_hash, greatest, has_value,
                        is_empty, isin, least, parent, round, row, safe_divide, today, when)
from finite_fixtures import LOOKUP_MODELS, MODELS, FiniteMeta


def plan(*models):
    return Registry(*models).plans[models[0]]


def model(class_name='Built', /, **fields):
    return type(class_name, (Model,), {'__module__': __name__, 'Meta': FiniteMeta, **fields})


class Item(Child):
    qty = Decimal(default=1)
    rate = Currency(default=0)


# Dependency checks

def test_value_cycles_fail_with_the_closed_path():
    with pytest.raises(CalcError) as caught:
        plan(model(a=Decimal(compute=F('c') + 1), b=Decimal(compute=F('a') + 1), c=Decimal(compute=F('b') + 1)))
    assert caught.value.code == 'MODEL_DEPENDENCY_CYCLE'
    assert caught.value.causes[0] == caught.value.causes[-1] and len(caught.value.causes) == 4
    with pytest.raises(CalcError, match='MODEL_DEPENDENCY_CYCLE'):
        plan(model(a=Decimal(compute=F('a') + 1)))

    class Line(Child):
        qty = Decimal(default=0)
        allocated = Currency(compute=round(qty * parent.unit, 2))

    class Sheet(Model):
        Meta = FiniteMeta
        lines = Table(Line)
        allocated_total = Currency(compute=lines.sum('allocated'))
        unit = Decimal(scale=None, stored=False, compute=safe_divide(allocated_total, lines.sum('qty'), default=0))
    with pytest.raises(CalcError) as caught:
        plan(Sheet)
    assert 'lines[*].allocated' in caught.value.causes

    class Flagged(Child):
        amount = Currency(default=0)

    class Filtered(Model):
        Meta = FiniteMeta
        limit = Currency(compute=F('kept'))
        rows = Table(Flagged)
        kept = Currency(compute=rows.where(row.amount > F('limit')).sum('amount'))
    with pytest.raises(CalcError, match='MODEL_DEPENDENCY_CYCLE'):
        plan(Filtered)


def test_a_table_that_contains_itself_is_a_containment_cycle():
    class Node(Child):
        name = Text()
    Node.__tables__ = {'nodes': Table(Node)}
    with pytest.raises(CalcError, match='MODEL_CONTAINMENT_CYCLE'):
        Registry(model('Tree', nodes=Table(Node)))


def test_a_shared_row_model_needs_a_compatible_parent_field():
    class Priced(Child):
        qty = Decimal(default=1)
        amount = Currency(compute=round(qty * parent.unit_price, 2))
    good = model('Good', unit_price=Currency(default=5), lines=Table(Priced))
    doc = Document(plan(good), {'children': {'lines': [{'_key': 'x', 'qty': '2'}]}})
    assert doc.snapshot()['children']['lines'][0]['amount'] == '10.00'
    with pytest.raises(CalcError) as caught:
        Registry(good, model('Bad', unit_price=Text(), lines=Table(Priced)))
    assert caught.value.code == 'PARENT_FIELD_INCOMPATIBLE' and 'lines[*].amount' in str(caught.value)
    with pytest.raises(CalcError, match='PARENT_FIELD_INCOMPATIBLE'):
        Registry(model('Missing', lines=Table(Priced)))


# Authoring

@pytest.mark.parametrize('attempt', [
    lambda: bool(Decimal() + 1), lambda: 0 < F('a') < 2, lambda: (F('a') > 1) and (F('b') > 1)])
def test_python_truth_tests_on_expressions_are_refused(attempt):
    with pytest.raises(CalcError, match='EXPRESSION_TRUTH_TEST'):
        attempt()


@pytest.mark.parametrize('attempt', [
    lambda: parent.parent.rate, lambda: Table(Item).sum('qty * rate'), lambda: Table(Item).where('x > 0'),
    lambda: D(1.5), lambda: F('x') + 1.5, lambda: parent.party.days_due,
    *[lambda bad=bad: F(bad) for bad in ('party..x', 'party.', '.x', 'party.1x', 'a.b c')]])
def test_unsupported_syntax_is_refused_when_written(attempt):
    with pytest.raises(CalcError, match='UNSUPPORTED_EXPRESSION'):
        attempt()


@pytest.mark.parametrize('fields, message', [
    ({'a': Decimal(compute=parent.x)}, 'PARENT_CONTEXT_REQUIRED'),
    ({'a': Decimal(default=0), 'b': Decimal(default=1, compute=F('a') + 1)}, 'one writer'),
    ({'a': Decimal(compute=F('later') + 1)}, 'unknown field later'),
    ({'flag': Boolean(default=True), 'wrong': Boolean(compute=F('flag') == 1)}, 'COMPUTE_TYPE_ERROR'),
    ({'name': Text(), 'bad': Decimal(compute=F('name') + 1)}, 'COMPUTE_TYPE_ERROR'),
    ({'qty': Decimal(default=1), 'legacy': Decimal(compute='qty * 2')}, 'legacy string computes'),
])
def test_the_compiler_names_what_is_wrong(fields, message):
    with pytest.raises(CalcError, match=message):
        plan(model(**fields))


def test_a_formula_may_read_a_field_declared_after_it():
    assert Document(plan(model(a=Decimal(compute=F('later') + 1), later=Decimal(default=2))), {}).snapshot()['a'] == '3.0000'


def test_string_formulas_stay_on_the_legacy_engine_and_unbounded_scale_needs_a_virtual_formula():
    legacy = type('Legacy', (Model,), {'qty': Decimal(default=1), 'doubled': Decimal(compute='qty * 2 if qty else 0')})
    assert Registry(legacy).plans == {}
    for options in ({}, {'compute': F('a') + 1}):
        with pytest.raises(ValueError, match='scale=None'):
            Decimal(scale=None, **options)


def test_fields_compare_by_identity_and_build_expressions_against_operands():
    first, second = Decimal(), Decimal()
    assert first != second and first == first and len({first, second}) == 2 and {first: 1}[first] == 1
    assert isinstance(first == 1, Expr) and isinstance(first != None, Expr) and isinstance(F('qty') == None, Expr)  # noqa: E711
    assert (first == Decimal()) is False and (first == 1.5) is False
    assert first in [{'k': 1}, first] and [object(), first].index(first) == 1


def test_the_emitted_expression_must_fit_the_limits():
    def balanced(n):
        return F('flag') if n == 1 else balanced(n // 2) + balanced(n - n // 2)
    with pytest.raises(CalcError, match='CALCULATION_LIMIT_EXCEEDED'):
        plan(model('Wide', flag=Boolean(default=True), score=Decimal(scale=0, compute=balanced(64))))
    fits = plan(model('Fits', flag=Boolean(default=True), score=Decimal(scale=0, compute=balanced(40))))
    assert Document(fits, {}).snapshot()['score'] == '40'


def test_dates_mix_only_with_day_counts():
    def build(**fields):
        return Registry(model('Dated', start=Date(), end=Date(), n=Decimal(), flag=Boolean(), at=DateTime(), **fields))
    for compute, target in [(F('start') + 1, Date), (F('start') * 2, Decimal), (F('start') + F('end'), Date), (days(1), Date),
                            (days(1) - F('start'), Date), (F('start') < 1, Boolean), (days(1) == days(2), Boolean),
                            (-F('start'), Date), (round(F('start'), 0), Decimal), (F('start') - F('end'), Date),
                            (F('start') + days(F('start')), Date), (coalesce(F('start'), 1), Date), (F('n') + days(1), Decimal),
                            (when(F('n'), 1, 2), Decimal), (when(F('flag'), F('start'), 1), Date), (when(F('flag'), days(1), days(2)), Date),
                            (today() + days(1), Decimal), (F('start') + days(True), Date), (F('start') + days(F('flag')), Date),
                            (today(), DateTime), (F('at') + days(1), DateTime), (F('at') < F('at'), Boolean),
                            (F('at') - F('at'), Decimal)]:
        with pytest.raises(CalcError, match='COMPUTE_TYPE_ERROR'):
            build(result=target(compute=compute))
    registry = build(result=Date(compute=F('start') - days(F('n'))), gap=Decimal(compute=F('end') - F('start')),
                     later=Boolean(compute=(F('end') >= F('start')) & (today() < F('end'))), pick=Date(compute=when(F('flag'), F('start'), None)))
    expressions = {field['field']: field['expression']['$expr'] for field in next(iter(registry.plans.values()))['fields']}
    assert expressions == {'result': 'date_sub', 'gap': 'date_diff', 'later': 'and', 'pick': 'when'}


def test_link_paths_are_checked_when_the_registry_is_built():
    class Country(Model):
        offset = Integer(default=0)
        virtual = Decimal(compute=F('offset') * 1, stored=False, scale=None)

    class Area(Model):
        country = Link(Country)
        label = Text(default='')

    class Party(Model):
        area = Link(Area)
        days_due = Integer(default=30)

    def build(compute, target=Decimal):
        return Registry(Country, Area, Party, model('Doc', party=Link(Party), note=Text(default=''), result=target(compute=compute)))
    for path, code in [('party.missing', 'UNSUPPORTED_EXPRESSION'), ('missing.days_due', 'UNSUPPORTED_EXPRESSION'),
                       ('party.days_due.extra', 'COMPUTE_TYPE_ERROR'), ('note.length', 'COMPUTE_TYPE_ERROR'),
                       ('party.area.country.offset.more', 'CALCULATION_LIMIT_EXCEEDED'),
                       ('party.area.country.virtual', 'UNSUPPORTED_EXPRESSION'), ('party.id', 'UNSUPPORTED_EXPRESSION'),
                       ('party.area.label', 'COMPUTE_TYPE_ERROR')]:
        with pytest.raises(CalcError, match=code):
            build(F(path))


# Formula helpers

def expressions(declared):
    return {entry['field']: entry['expression'] for entry in Registry(declared).plans[declared]['fields'] if not entry.get('kind')}


def test_each_helper_builds_the_same_formula_as_its_long_form():
    found = expressions(model(
        'Pairs', stage=Select(('lead', 'won', 'lost')), a=Decimal(), b=Decimal(),
        choose_short=Decimal(compute=choose(F('stage'), {'won': 100, 'lost': 0}, default=10)),
        choose_long=Decimal(compute=when(F('stage') == 'won', D('100'), when(F('stage') == 'lost', D('0'), D('10')))),
        isin_short=Boolean(compute=F('stage').isin('won', 'lost')),
        isin_long=Boolean(compute=(F('stage') == 'won') | (F('stage') == 'lost')),
        empty_short=Boolean(compute=is_empty(F('a'))), empty_long=Boolean(compute=F('a') == None),  # noqa: E711
        value_short=Boolean(compute=has_value(F('a'))), value_long=Boolean(compute=F('a') != None),  # noqa: E711
        least_short=Decimal(compute=least(F('a'), F('b'))), least_long=Decimal(compute=when(F('a') <= F('b'), F('a'), F('b'))),
        greatest_short=Decimal(compute=greatest(F('a'), F('b'))), greatest_long=Decimal(compute=when(F('a') >= F('b'), F('a'), F('b'))),
        absolute_short=Decimal(compute=absolute(F('a'))), absolute_long=Decimal(compute=when(F('a') < 0, -F('a'), F('a')))))
    for name in ('choose', 'isin', 'empty', 'value', 'least', 'greatest', 'absolute'):
        assert found[name + '_short'] == found[name + '_long'], name


def test_a_formula_rewritten_with_helpers_keeps_its_hash():
    def sheet(name, score, late, repeated):
        lines = Table(type(name + 'Line', (Child,), {'repeat': Boolean(default=False), 'amount': Decimal()}))
        return model(name, stage=Select(('lead', 'won')), closed_on=Decimal(), lines=lines,
                     score=Decimal(compute=score), late=Boolean(compute=late), repeated=Decimal(compute=repeated(lines)))
    before = sheet('Before', when(F('stage') == 'won', D('100'), when(F('stage') == 'lead', D('10'), D('0'))),
                   F('closed_on') == None, lambda lines: lines.where(row.repeat == True).sum('amount'))  # noqa: E711, E712
    after = sheet('After', choose(F('stage'), {'won': 100, 'lead': 10}, default=0), is_empty(F('closed_on')),
                  lambda lines: lines.where(repeat=True).sum('amount'))
    assert formula_hash(plan(before)) == formula_hash(plan(after))


def test_helpers_evaluate_like_their_long_form():
    values = plan(model('Values', stage=Select(('lead', 'won', 'lost')), a=Decimal(), b=Decimal(),
                        weight=Decimal(compute=choose(F('stage'), {'won': 100, 'lost': 0}, default=10)),
                        smaller=Decimal(compute=least(F('a'), F('b'), 5)), larger=Decimal(compute=greatest(F('a'), F('b'))),
                        gap=Decimal(compute=absolute(F('a') - F('b')))))
    snap = Document(values, {'stage': 'lost', 'a': '3', 'b': '-7.5'}).snapshot()
    assert (snap['weight'], snap['smaller'], snap['larger'], snap['gap']) == ('0.0000', '-7.5000', '3.0000', '10.5000')
    snap = Document(values, {'a': '3'}).snapshot()
    assert snap['weight'] == '10.0000' and snap['_states']['smaller']['state'] == 'pending'


@pytest.mark.parametrize('attempt', [lambda: choose(F('stage'), {}), lambda: choose(F('stage'), [('won', 1)]),
                                     lambda: choose(F('stage'), {None: 1}), lambda: isin(F('stage')),
                                     lambda: choose(F('stage'), {1.5: 1})])
def test_helpers_refuse_what_they_cannot_express(attempt):
    with pytest.raises(CalcError, match='UNSUPPORTED_EXPRESSION'):
        attempt()


# Rounding and hashes

def test_rounding_defaults_and_options_reach_the_plan_and_its_hash():
    assert (Decimal().rounding, Currency().rounding, Integer().rounding) == ('half_even', 'half_up', 'half_up')
    assert Currency(rounding='half_even').rounding == 'half_even' and Decimal(rounding='half_up').rounding == 'half_up'
    with pytest.raises(ValueError, match='rounding'):
        Decimal(rounding='down')

    def build(**options):
        return plan(model('Rounded', a=Decimal(), b=Decimal(scale=2, compute=F('a'), **options)))
    default, explicit, other = build(), build(rounding='half_even'), build(rounding='half_up')
    assert next(field for field in default['fields'] if field['field'] == 'b')['rounding'] == 'half_even'
    assert formula_hash(default) == formula_hash(explicit) != formula_hash(other)
    assert Document(default, {'a': '0.125'}).snapshot()['b'] == '0.12'
    assert Document(other, {'a': '0.125'}).snapshot()['b'] == '0.13'


def test_the_formula_hash_ignores_what_formulas_do_not_use():
    def build(note=False, default=1, factor=1, minimum=None):
        lines = Table(type('Line', (Child,), {'qty': Decimal(default=default), 'rate': Currency(default=0),
                                              'amount': Currency(compute=round(F('qty') * F('rate') * factor, 2), minimum=minimum)}))
        return plan(model('Order', lines=lines, total=Currency(compute=lines.sum('amount')), **({'note': Text(default='')} if note else {})))
    base = build()
    assert base['model_schema_hash'] == build()['model_schema_hash']
    for unrelated in (build(note=True), build(default=5)):
        assert unrelated['model_schema_hash'] != base['model_schema_hash'] and formula_hash(unrelated) == formula_hash(base)
    for related in (build(factor=2), build(minimum='0')):
        assert formula_hash(related) != formula_hash(base)


def test_saved_documents_keep_their_recorded_formula_hashes():
    registry = Registry(*MODELS.values(), *LOOKUP_MODELS)
    assert {name: registry.formula_hashes[MODELS[name]] for name in ('invoice', 'project', 'cost', 'states')} == {
        'invoice': 'sha256:3e1dd4bbee2d54a3378254f56fce575409dec29671fe202af97efd08e8adaea5',
        'project': 'sha256:39993470d571dd469180910aadd12210d59218b5e89f72c4d0b6ec5315b43351',
        'cost': 'sha256:1af8439ec26a35bbcf48912510fed60f569aebf8c8e8e09d2de7ca6154bca7bf',
        'states': 'sha256:55edc5618ae03cc26efcb1423bab708f87aae64a6ecd4d41fec3352226b805e0'}

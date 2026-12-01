"""Finite-v1 document sessions: propagation, result states, rows and batches, limits and Link lookups."""

from copy import deepcopy
from decimal import Decimal as Reference
import random

import pytest

from evlet import Boolean, Child, Currency, Date, DateTime, Decimal, Integer, Link, Model, Registry, Table, Text
from evlet.calc import (CalcError, D, Document, F, Num, coalesce, days, fingerprint, parent, round, row, safe_divide, text)
from evlet.declarations import Ref
from finite_fixtures import Capped, FiniteMeta, sources, strip


def plan(*models):
    return Registry(*models).plans[models[0]]


def document(root, data=None, **options):
    return Document(plan(root), data or {}, **options)


class InvoiceItem(Child):
    qty = Decimal(default=1, minimum='0')
    rate = Currency(default=0, minimum='0')
    vat_rate = Decimal(scale=4, default=5, minimum='0')
    taxable = Boolean(default=True)
    effective_rate = Decimal(scale=4, stored=False, compute=taxable * vat_rate)
    entered_amount = Currency(compute=round(qty * rate, 2))
    net_raw = Decimal(scale=None, stored=False, compute=entered_amount / (1 + parent.inclusive * effective_rate / 100))
    net = Currency(compute=round(net_raw, 2))
    vat = Currency(compute=parent.inclusive * (entered_amount - net) + (1 - parent.inclusive) * round(net * effective_rate / 100, 2))
    total = Currency(compute=net + vat)


class Invoice(Model):
    Meta = FiniteMeta
    inclusive = Boolean(default=True)
    items = Table(InvoiceItem)
    net_total = Currency(compute=items.sum('net'))
    vat_total = Currency(compute=items.sum('vat'))
    taxable_net = Currency(compute=items.where(taxable=True).sum('net'))
    grand_total = Currency(compute=items.sum('total'))


class WorkItem(Child):
    hours = Decimal(default=0)
    amount = Currency(compute=round(hours * parent.hourly_rate, 2))


class Phase(Child):
    hourly_rate = Currency(compute=parent.hourly_rate, stored=False)
    tasks = Table(WorkItem)
    total = Currency(compute=tasks.sum('amount'))


class Project(Model):
    Meta = FiniteMeta
    hourly_rate = Currency(default=100)
    phases = Table(Phase)
    total = Currency(compute=phases.sum('total'))


INVOICE = plan(Invoice)
PROJECT = plan(Project)


def lines(*values):
    return {'children': {'items': [{'_key': 'r' + str(index), **value} for index, value in enumerate(values)]}}


def invoice(data):
    return Document(INVOICE, data)


def project():
    return Document(PROJECT, {'children': {'phases': [
        {'_key': 'A', 'children': {'tasks': [{'_key': 'a1', 'hours': '2'}, {'_key': 'a2', 'hours': '3'}]}},
        {'_key': 'B', 'children': {'tasks': [{'_key': 'b1', 'hours': '4'}]}}]}})


# Invoice behaviour

def test_one_toggle_switches_an_invoice_between_inclusive_and_exclusive_tax():
    doc = invoice({'inclusive': True, **lines(*[{'qty': '1', 'rate': '105'} for _ in range(3)])})
    item = doc.snapshot()['children']['items'][0]
    assert (item['net'], item['vat'], item['total']) == ('100.00', '5.00', '105.00')
    doc.set(doc.root.handle, 'inclusive', False)
    snap = doc.snapshot()
    item = snap['children']['items'][0]
    assert (item['net'], item['vat'], item['total']) == ('105.00', '5.25', '110.25')
    # The parent toggle settles every row in one revision.
    assert snap['grand_total'] == '330.75' and doc.revision == 2


def test_a_row_edit_recalculates_only_that_row_and_its_aggregates():
    doc = invoice({'inclusive': False, **lines(*[{'qty': '2', 'rate': '150'} for _ in range(3)])})
    assert doc.snapshot()['children']['items'][0]['entered_amount'] == '300.00'
    first, second = doc.find('items.r0'), doc.find('items.r1')
    before = doc.counts[second, 'net']
    doc.set(first, 'qty', '3')
    assert doc.counts[second, 'net'] == before
    assert 'items.r1.net' not in doc.trace['changed'] and 'items.r0.net' in doc.trace['changed']
    assert doc.snapshot()['grand_total'] == text(Num(47250 + 31500 + 31500, 2), 2)

    def evaluated(count):
        doc = invoice({'inclusive': False, **lines(*[{'qty': '2', 'rate': '150'} for _ in range(count)])})
        doc.set(doc.find('items.r0'), 'qty', '3')
        return doc.trace['evaluated']
    assert evaluated(3) == evaluated(30)


def test_a_filtered_aggregate_follows_its_flag():
    doc = invoice({'inclusive': False, **lines({'qty': '1', 'rate': '10'}, {'qty': '1', 'rate': '20'})})
    assert doc.snapshot()['taxable_net'] == '30.00'
    doc.set(doc.find('items.r1'), 'taxable', False)
    snap = doc.snapshot()
    assert snap['taxable_net'] == '10.00' and snap['net_total'] == '30.00'


def test_rounding_per_row_and_allocation_residuals_are_explicit():
    tiny = invoice({'inclusive': True, **lines({'qty': '1', 'rate': '0.05', 'vat_rate': '100'})}).snapshot()['children']['items'][0]
    assert (tiny['net'], tiny['vat'], tiny['total']) == ('0.03', '0.02', '0.05')
    assert invoice({'inclusive': False, **lines(*[{'qty': '1', 'rate': '0.10'} for _ in range(3)])}).snapshot()['vat_total'] == '0.03'
    assert invoice(lines({'qty': '1', 'rate': '1'})).snapshot()['children']['items'][0]['net'] == '0.95'

    class Share(Child):
        weight = Decimal(default=1)
        allocated = Currency(compute=round(parent.amount * weight / parent.weights, 2))

    class Allocation(Model):
        Meta = FiniteMeta
        amount = Currency(default='0.01')
        shares = Table(Share)
        weights = Decimal(compute=shares.sum('weight'))
        allocated_total = Currency(compute=shares.sum('allocated'))
        residual = Currency(compute=amount - allocated_total)
    snap = document(Allocation, {'children': {'shares': [{'_key': k} for k in 'abc']}}).snapshot()
    assert [line['allocated'] for line in snap['children']['shares']] == ['0.00', '0.00', '0.00']
    assert (snap['allocated_total'], snap['residual']) == ('0.00', '0.01')


# Propagation shapes

def test_sibling_rows_share_through_a_parent_total():
    class Share(Child):
        qty = Decimal(default=0)
        share = Decimal(scale=None, stored=False, compute=safe_divide(qty, parent.total_qty, default=0))

    class Pool(Model):
        Meta = FiniteMeta
        rows = Table(Share)
        total_qty = Decimal(compute=rows.sum('qty'))
    doc = document(Pool, {'children': {'rows': [{'_key': 'a', 'qty': '1'}, {'_key': 'b', 'qty': '3'}]}})
    assert [item['share'] for item in doc.snapshot()['children']['rows']] == ['0.25', '0.75']
    doc.set(doc.find('rows.a'), 'qty', '2')
    snap = doc.snapshot()
    assert snap['total_qty'] == '5.0000' and [item['share'] for item in snap['children']['rows']] == ['0.4', '0.6']
    assert doc.rows[doc.find('rows.b')].values['qty'] == '3'


def test_two_tables_and_a_cost_round_trip_through_the_parent():
    class Material(Child):
        amount = Currency(default=0)

    class Surcharge(Child):
        percent = Decimal(default=0)
        amount = Currency(compute=round(parent.material_total * percent / 100, 2))

    class Quote(Model):
        Meta = FiniteMeta
        materials = Table(Material)
        surcharges = Table(Surcharge)
        material_total = Currency(compute=materials.sum('amount'))
        surcharge_total = Currency(compute=surcharges.sum('amount'))
        grand_total = Currency(compute=material_total + surcharge_total)
    doc = document(Quote, {'children': {'materials': [{'_key': 'm', 'amount': '200'}], 'surcharges': [{'_key': 's', 'percent': '10'}]}})
    assert doc.snapshot()['grand_total'] == '220.00'
    doc.set(doc.find('materials.m'), 'amount', '300')
    assert doc.snapshot()['grand_total'] == '330.00'

    class CostLine(Child):
        qty = Decimal(default=0)
        rate = Currency(default=0)
        base_amount = Currency(compute=round(qty * rate * parent.exchange_rate, 2))
        allocated_cost = Currency(compute=round(qty * parent.unit_cost, 2))

    class CostSheet(Model):
        Meta = FiniteMeta
        exchange_rate = Decimal(default=1)
        lines = Table(CostLine)
        total_qty = Decimal(compute=lines.sum('qty'))
        base_total = Currency(compute=lines.sum('base_amount'))
        unit_cost = Decimal(scale=None, stored=False, compute=safe_divide(base_total, total_qty, default=0))
        allocated_total = Currency(compute=lines.sum('allocated_cost'))
    doc = document(CostSheet, {'children': {'lines': [{'_key': 'a', 'qty': '2', 'rate': '50'}, {'_key': 'b', 'qty': '3', 'rate': '100'}]}})
    snap = doc.snapshot()
    assert (snap['base_total'], snap['unit_cost'], snap['allocated_total']) == ('400.00', '80', '400.00')
    doc.set(doc.root.handle, 'exchange_rate', '2')
    snap = doc.snapshot()
    assert (snap['base_total'], snap['unit_cost'], [item['allocated_cost'] for item in snap['children']['lines']]) == (
        '800.00', '160', ['320.00', '480.00'])


def test_nested_tables_relay_the_parent_and_keep_branches_independent():
    doc = project()
    assert doc.snapshot()['total'] == '900.00'
    doc.set(doc.root.handle, 'hourly_rate', '120')
    assert doc.snapshot()['total'] == '1080.00'
    doc.set(doc.root.handle, 'hourly_rate', '100')
    b = doc.find('phases.B.tasks.b1')
    before = doc.counts[b, 'amount']
    doc.set(doc.find('phases.A.tasks.a1'), 'hours', '5')
    snap = doc.snapshot()
    assert [phase['total'] for phase in snap['children']['phases']] == ['800.00', '400.00'] and snap['total'] == '1200.00'
    assert doc.counts[b, 'amount'] == before


def test_a_diamond_settles_in_one_revision():
    class Diamond(Model):
        Meta = FiniteMeta
        a = Decimal(default=0)
        b = Decimal(compute=a + 10)
        c = Decimal(compute=a * 3)
        d = Decimal(compute=b + c)
    doc = document(Diamond, {'a': '1'})
    doc.set(doc.root.handle, 'a', '4')
    snap = doc.snapshot()
    assert (snap['b'], snap['c'], snap['d']) == ('14.0000', '12.0000', '26.0000') and doc.revision == 2


def test_a_filter_reads_the_parent_lexically():
    class Entry(Child):
        amount = Currency(default=0)

    class Ledger(Model):
        Meta = FiniteMeta
        limit = Currency(default=10)
        entries = Table(Entry)
        large = Currency(compute=entries.where(row.amount > F('limit')).sum('amount'))
        count_large = Integer(compute=entries.where(row.amount > limit).count())
    doc = document(Ledger, {'children': {'entries': [{'_key': 'a', 'amount': '5'}, {'_key': 'b', 'amount': '50'}]}})
    assert (doc.snapshot()['large'], doc.snapshot()['count_large']) == ('50.00', '1')
    doc.set(doc.root.handle, 'limit', '1')
    assert doc.snapshot()['large'] == '55.00'


def test_incremental_settlement_matches_a_full_recomputation():
    generator = random.Random(7)
    doc = invoice({'inclusive': True, **lines(*[{'qty': str(i + 1), 'rate': '1.10'} for i in range(5)])})
    for step in range(60):
        handles = [handle for handle, item in doc.rows.items() if item.path == ('items',)]
        choice = generator.random()
        if choice < 0.5 and handles:
            doc.set(generator.choice(handles), generator.choice(['qty', 'rate', 'vat_rate']), str(generator.randint(0, 900) / 100))
        elif choice < 0.65:
            doc.set(doc.root.handle, 'inclusive', generator.random() < 0.5)
        elif choice < 0.8 or not handles:
            doc.add_row(doc.root.handle, 'items', {'qty': str(generator.randint(1, 5)), 'rate': '2.5'})
        elif choice < 0.9:
            doc.set(generator.choice(handles), 'taxable', generator.random() < 0.5)
        else:
            doc.remove_row(generator.choice(handles))
        assert strip(Document(doc.plan, sources(doc)).snapshot()) == strip(doc.snapshot()), step
    copy = Document(doc.plan, sources(doc, identities=False))
    assert copy.snapshot()['grand_total'] == doc.snapshot()['grand_total']


# Result states

def test_results_are_null_pending_or_errors_and_safe_operations_recover():
    class States(Model):
        Meta = FiniteMeta
        a = Decimal()
        b = Decimal()
        zero = Decimal(default=0)
        plain = Decimal(scale=None, stored=False, compute=a / zero)
        safe = Decimal(scale=None, stored=False, compute=safe_divide(a, zero, default=7))
        null_safe = Decimal(scale=None, stored=False, compute=safe_divide(b, zero, default=7))
        fallback = Decimal(scale=None, stored=False, compute=coalesce(b, 3))
        error_kept = Decimal(scale=None, stored=False, compute=coalesce(a / zero, 3))
        sum_null = Decimal(scale=None, stored=False, compute=a + b)
        ordered = Boolean(compute=b > 1)
        same = Boolean(compute=F('b') == None)  # noqa: E711 - symbolic null equality
        strict_and = Boolean(compute=(F('a') > 100) & (F('b') > 1))
        strict_or = Boolean(compute=(F('a') > 0) | (a / zero > 1))
    doc = document(States, {'a': '6'})
    snap = doc.snapshot()
    states = snap['_states']
    assert states['plain']['code'] == 'COMPUTE_DIVISION_BY_ZERO' and states['plain']['state'] == 'error'
    assert snap['safe'] == '7' and states['null_safe']['state'] == 'pending'
    assert snap['fallback'] == '3' and states['error_kept']['state'] == 'error'
    assert states['sum_null']['code'] == 'COMPUTE_INPUT_MISSING' and states['ordered']['state'] == 'pending'
    assert snap['same'] is True
    assert states['strict_and']['state'] == 'pending' and states['strict_or']['state'] == 'error'
    doc.set(doc.root.handle, 'b', {'$state': 'pending'})
    assert doc.snapshot()['_states']['fallback']['state'] == 'pending'


def test_booleans_cast_to_numbers_and_results_round_to_their_field():
    class Casts(Model):
        Meta = FiniteMeta
        flag = Boolean()
        value = Decimal(default=5)
        product = Decimal(compute=flag * value)
        unrounded = Currency(compute=D('1.005') + 0)
        rounded = Currency(compute=round(D('1.005'), 2))
        negative = Currency(compute=round(D('-1.005'), 2))
        whole = Integer(compute=value / 2)
    doc = document(Casts, {'flag': True})
    snap = doc.snapshot()
    assert snap['product'] == '5.0000' and snap['rounded'] == '1.01' and snap['negative'] == '-1.01'
    assert snap['unrounded'] == '1.01' and snap['whole'] == '3' and '_states' not in snap
    doc.set(doc.root.handle, 'flag', False)
    assert doc.snapshot()['product'] == '0.0000'
    doc.set(doc.root.handle, 'flag', None)
    assert doc.snapshot()['_states']['product']['state'] == 'pending'


def test_empty_tables_aggregate_to_zero_or_empty():
    class Item(Child):
        include = Boolean(default=True)
        amount = Decimal()

    class Box(Model):
        Meta = FiniteMeta
        items = Table(Item)
        total = Decimal(compute=items.where(include=True).sum('amount'))
        count = Integer(compute=items.count())
        smallest = Decimal(compute=items.min('amount'))
        smallest_or_zero = Decimal(compute=coalesce(items.min('amount'), 0))
    snap = document(Box).snapshot()
    assert (snap['total'], snap['count'], snap['smallest'], snap['smallest_or_zero']) == ('0.0000', '0', None, '0.0000')
    assert '_states' not in snap
    snap = document(Box, {'children': {'items': [{'_key': 'x', 'include': False}, {'_key': 'y', 'amount': '2'}]}}).snapshot()
    assert snap['total'] == '2.0000' and snap['_states']['smallest']['state'] == 'pending'


def test_a_null_check_is_an_expression_in_a_formula():
    class NullCheck(Model):
        Meta = FiniteMeta
        qty = Decimal()
        flagged = Decimal(compute=(qty == None) * 5 + coalesce(qty, 0))  # noqa: E711
    assert document(NullCheck).snapshot()['flagged'] == '5.0000'
    assert document(NullCheck, {'qty': '3'}).snapshot()['flagged'] == '3.0000'


def test_bounds_and_the_scaled_range_hold_after_rounding():
    class Bounded(Model):
        Meta = FiniteMeta
        a = Decimal()
        price = Currency(default=0)
        cost = Currency(default=0)
        profit = Currency(compute=price - cost, minimum='0')
        huge = Currency(stored=False, compute=price * D('100000000000000000'))
        capped = Currency(compute=F('a'), maximum='1')
        exact = Decimal(scale=2, compute=round(F('a'), 2))
        full = Decimal(scale=None, stored=False, compute=F('a') / 8)
    result = document(Bounded, {'price': '5', 'cost': '8', 'a': '1.004'})
    assert result.results[result.root.handle, 'profit'].code == 'COMPUTE_RANGE_ERROR'
    assert result.results[result.root.handle, 'huge'].code == 'COMPUTE_RANGE_ERROR'
    snap = result.snapshot()
    assert snap['capped'] == '1.00' and snap['exact'] == '1.00' and snap['full'] == '0.1255'
    snap = document(Bounded, {'a': '1.005'}).snapshot()
    assert snap['_states']['capped']['code'] == 'COMPUTE_RANGE_ERROR' and snap['exact'] == '1.01'

    class Capped(Model):
        Meta = FiniteMeta
        a = Decimal(scale=2, default=1)
        b = Decimal(scale=2, compute=a * 2, maximum='1E+3', minimum=Reference('-1E+2'))
    capped = plan(Capped)
    assert capped['tables']['$root']['fields']['b']['maximum'] == '1000'
    doc = Document(capped, {'a': '600'})
    assert doc.results[doc.root.handle, 'b'].code == 'COMPUTE_RANGE_ERROR'


def test_datetime_references_compare_for_equality_and_coalesce():
    class Moments(Model):
        Meta = FiniteMeta
        at = DateTime()
        at2 = DateTime()
        same = Boolean(compute=F('at') == F('at2'))
        empty = Boolean(compute=F('at') == None)  # noqa: E711
        first = DateTime(compute=coalesce(F('at'), F('at2')))
    first = '2026-11-01T08:00:00.000000Z'
    snap = document(Moments, {'at': None, 'at2': first}).snapshot()
    assert (snap['same'], snap['empty'], snap['first']) == (False, True, first)
    assert document(Moments, {'at': first, 'at2': first}).snapshot()['same'] is True


# Rows, batches and refused commands

def test_batches_settle_once_and_keep_commands_that_ran_before_an_error():
    doc = invoice({'inclusive': False, **lines({'qty': '1', 'rate': '10'})})
    root = doc.root.handle

    def edits(cmds):
        new = cmds.add_row(root, 'items', {'_key': 'n', 'qty': '2', 'rate': '5'})
        cmds.set(new, 'rate', '6')
        cmds.batch(lambda inner: inner.set(doc.find('items.r0'), 'qty', '3'))
    doc.batch(edits)
    assert doc.snapshot()['grand_total'] == text(Num(4410, 2), 2) and doc.revision == 2
    with pytest.raises(CalcError, match='COMPUTED_FIELD_WRITE'):
        doc.set(root, 'grand_total', '1')
    with pytest.raises(CalcError, match='COMPUTED_FIELD_WRITE'):
        doc.add_row(root, 'items', {'qty': '1', 'net': '5'})

    def failing(cmds):
        cmds.set(doc.find('items.n'), 'qty', '100')
        raise RuntimeError('stop')
    with pytest.raises(RuntimeError):
        doc.batch(failing)
    assert doc.snapshot()['grand_total'] == '661.50' and doc.revision == 3

    async def later(cmds):
        return None
    with pytest.raises(CalcError, match='ASYNC_BATCH_UNSUPPORTED'):
        doc.batch(later)

    empty = invoice({'inclusive': False})
    with pytest.raises(RuntimeError):
        empty.batch(lambda cmds: (cmds.add_row(empty.root.handle, 'items', {'qty': '1', 'rate': '7'}), (_ for _ in ()).throw(RuntimeError())))
    assert len(empty.rows) == 2 and empty.snapshot()['grand_total'] == '7.35'


def test_refused_commands_inside_a_batch_change_nothing():
    doc = invoice({'inclusive': False, 'children': {'items': [{'_key': 'a', 'qty': '1', 'rate': '10'}, {'_key': 'b', 'qty': '2', 'rate': '10'}]}})
    before, rows = doc.snapshot(), len(doc.rows)
    a, root = doc.find('items.a'), doc.root.handle

    def run(commands):
        for attempt in (lambda: commands.reorder(root, 'items', [a]), lambda: commands.reorder(root, 'items', [a, a]),
                        lambda: commands.add_row(root, 'items', {'_key': 'b', 'qty': '5'}), lambda: commands.set('nope', 'qty', '1')):
            with pytest.raises(CalcError):
                attempt()
    doc.batch(run)
    assert doc.snapshot() == before and len(doc.rows) == rows

    def nested(commands):
        commands.add_row(root, 'items', {'qty': '2', 'rate': '10'})
        with pytest.raises(RuntimeError):
            commands.batch(lambda inner: (inner.set(root, 'inclusive', True), (_ for _ in ()).throw(RuntimeError('stop'))))
    doc.batch(nested)
    # The nested batch's set ran before its error, so it is kept.
    assert doc.snapshot()['inclusive'] is True
    assert doc.snapshot()['grand_total'] == Document(INVOICE, sources(doc)).snapshot()['grand_total'] == '50.00'


def test_rows_reorder_remove_and_refuse_a_duplicate_key():
    doc = invoice({'inclusive': False, **lines({'qty': '1', 'rate': '10'}, {'qty': '2', 'rate': '5'})})
    root = doc.root.handle
    handles = [doc.find('items.r1'), doc.find('items.r0')]
    totals = doc.snapshot()['grand_total']
    doc.reorder(root, 'items', handles)
    assert doc.snapshot()['grand_total'] == totals and [item['_key'] for item in doc.snapshot()['children']['items']] == ['r1', 'r0']
    doc.remove_row(handles[0])
    assert doc.snapshot()['children']['items'][0]['_key'] == 'r0'
    with pytest.raises(CalcError, match='DOCUMENT_STRUCTURE_ERROR'):
        doc.add_row(root, 'items', {'_key': 'r0'})
    with pytest.raises(CalcError, match='DOCUMENT_STRUCTURE_ERROR'):
        invoice({'children': {'items': [{'id': True}]}})


def test_nested_rows_are_added_and_removed_without_leftovers():
    doc = project()
    root = doc.root.handle
    rows, deps = len(doc.rows), len(doc.deps)
    with pytest.raises(CalcError, match='DOCUMENT_STRUCTURE_ERROR'):
        doc.add_row(root, 'phases', {'_key': 'C', 'children': {'tasks': [{'hours': '1'}, {'hours': '2', 'nope': '1'}]}})
    with pytest.raises(CalcError, match='DOCUMENT_STRUCTURE_ERROR'):
        doc.add_row(root, 'phases', {'_key': 'A', 'children': {'tasks': [{'hours': '1'}]}})
    with pytest.raises(CalcError, match='DOCUMENT_STRUCTURE_ERROR'):
        doc.add_row(doc.find('phases.A'), 'phases', {})
    assert len(doc.rows) == rows and len(doc.deps) == deps and doc.revision == 1
    doc.remove_row(doc.find('phases.A.tasks.a2'))
    doc.add_row(doc.find('phases.B'), 'tasks', {'_key': 'a2', 'hours': '3'})
    snap = doc.snapshot()
    assert [phase['total'] for phase in snap['children']['phases']] == ['200.00', '700.00'] and snap['total'] == '900.00'
    for _ in range(20):
        doc.remove_row(doc.add_row(root, 'phases', {'children': {'tasks': [{'hours': '1'}]}}))
    assert len(doc.rows) == 6 and len(doc.deps) == len(Document(doc.plan, sources(doc)).deps)
    doc.remove_row(doc.find('phases.B'))
    assert doc.snapshot()['total'] == '200.00'


def test_replace_rows_keeps_handles_and_a_refused_replace_changes_nothing():
    doc = invoice({'inclusive': False, 'children': {'items': [{'id': 7, 'qty': '1', 'rate': '10', 'vat_rate': '5', 'taxable': True}]}})
    root, handle = doc.root.handle, doc.find('items.7')
    doc.replace_rows(root, 'items', [{'id': 7, 'qty': '2'}, {'_key': 'new', 'qty': '1', 'rate': '1'}])
    assert doc.find('items.7') == handle and doc.snapshot()['grand_total'] == '22.05'
    before, rows = doc.snapshot(), len(doc.rows)
    for bad in ([{'id': 8}], [{'id': 7}, {'id': 7}], [{'id': 7, 'qty': '5'}, {'_key': 'n', 'nope': 1}], [{'id': 7, 'net': '1'}]):
        with pytest.raises(CalcError):
            doc.replace_rows(root, 'items', bad)
    assert doc.snapshot() == before and len(doc.rows) == rows
    capped = Document(Registry(Capped).plans[Capped], {'children': {'lines': [{'_key': 'a'}]}})
    with pytest.raises(CalcError, match='CALCULATION_LIMIT_EXCEEDED'):
        capped.replace_rows(capped.root.handle, 'lines', [{'_key': 'a'}, {'_key': 'b'}, {'_key': 'c'}])
    assert len(capped.snapshot()['children']['lines']) == 1


def test_row_and_budget_limits():
    with pytest.raises(CalcError, match='CALCULATION_LIMIT_EXCEEDED'):
        invoice({'children': {'items': [{'qty': '1', 'rate': '1'} for _ in range(101)]}})
    with pytest.raises(CalcError, match='CALCULATION_LIMIT_EXCEEDED'):
        Document(INVOICE, lines(*[{'qty': '1'} for _ in range(50)]), budget=100)
    # A batch that cannot settle within the budget breaks the document.
    doc = Document(INVOICE, lines(*[{'qty': '1'} for _ in range(5)]), budget=400)
    with pytest.raises(CalcError, match='CALCULATION_LIMIT_EXCEEDED'):
        doc.batch(lambda commands: [commands.add_row(doc.root.handle, 'items', {'qty': '1'}) for _ in range(20)])
    with pytest.raises(CalcError, match='DOCUMENT_STRUCTURE_ERROR'):
        doc.set(doc.root.handle, 'inclusive', True)


def test_a_ref_default_copies_the_parent_value_once():
    class Line(Child):
        warehouse = Text(default=Ref('parent.warehouse'))
        qty = Decimal(default=1)

    class Order(Model):
        Meta = FiniteMeta
        warehouse = Text(default='Main')
        lines = Table(Line)
        total = Decimal(compute=lines.sum('qty'))
    doc = document(Order)
    added = doc.add_row(doc.root.handle, 'lines')
    assert doc.rows[added].values['warehouse'] == 'Main'
    doc.set(doc.root.handle, 'warehouse', 'Other')
    assert doc.rows[added].values['warehouse'] == 'Main'


# Plans

def test_a_tampered_or_malformed_plan_is_refused_as_a_calculation_error():
    with pytest.raises(CalcError, match='SCHEMA_VERSION_MISMATCH'):
        Document(dict(INVOICE, fields=INVOICE['fields'][:-1]))
    with pytest.raises(CalcError, match='SCHEMA_VERSION_MISMATCH'):
        Document(dict(INVOICE, numeric_profile='decimal28-half-up-v1'))
    for mutate in (lambda node: node.update({'$expr': 'add', 'args': []}),
                   lambda node: node.update({'$expr': 'add', 'args': [{'$expr': 'literal', 'type': 'integer', 'value': 1}] * 2}),
                   lambda node: node.update({'$expr': 'round', 'args': [{'$expr': 'literal', 'type': 'decimal', 'value': '1'}] * 2}),
                   lambda node: node.update({'$expr': 'aggregate', 'kind': 'sum', 'table': 'items', 'field': 'net'}),
                   lambda node: node.update({'$expr': 'literal', 'type': 'decimal', 'value': 'NaN'})):
        crafted = deepcopy(INVOICE)
        mutate(crafted['fields'][0]['expression'])
        crafted['model_schema_hash'] = fingerprint(crafted)
        with pytest.raises(CalcError):
            Document(crafted, {})


def test_link_paths_request_lookups_hop_by_hop():
    class Country(Model):
        offset = Integer(default=0)

    class Area(Model):
        country = Link(Country)

    class Party(Model):
        area = Link(Area)
        days_due = Integer(default=30)
        when_seen = Date()

    class Doc(Model):
        Meta = FiniteMeta
        party = Link(Party)
        result = Decimal(compute=F('party.area.country.offset') + F('party.days_due'))
        due = Date(compute=F('party.when_seen') + days(F('party.days_due')))
    doc_plan = Registry(Country, Area, Party, Doc).plans[Doc]
    field = doc_plan['fields'][0]
    assert field['expression']['args'][0] == {'$expr': 'hop', 'field': 'party', 'steps': [
        ['party', 'area', 'link'], ['area', 'country', 'link'], ['country', 'offset', 'decimal']]}
    assert doc_plan['fields'][1]['expression']['$expr'] == 'date_add'
    assert doc_plan['tables']['$root']['lookups'] == [{'model': 'area', 'fields': ['country']}, {'model': 'country', 'fields': ['offset']},
                                                      {'model': 'party', 'fields': ['area', 'days_due', 'when_seen']}]
    doc = Document(doc_plan, {'party': 4})
    assert doc.lookup_requests() == [['party', '0000000000004', ['area', 'days_due', 'when_seen']]]
    doc.set_lookups('party', 4, {'area': 2, 'days_due': 10, 'when_seen': None})
    assert doc.lookup_requests() == [['area', '0000000000002', ['country']]]
    doc.set_lookups('area', 2, {'country': 1})
    doc.set_lookups('country', 1, {'offset': '5'})
    assert doc.snapshot()['result'] == '15.0000' and doc.lookup_requests() == []
    assert ('@country', 'offset') in doc.deps[doc.root.handle, 'result']
    # A refused lookup leaves the lookups as they were; one that ran before a failing callback is kept.
    doc.batch(lambda session: pytest.raises(CalcError, session.set_lookups, 'country', 1, {'nope': 1}))
    assert doc.lookups['country'][1] == {'offset': '5'} and doc.snapshot()['result'] == '15.0000'
    with pytest.raises(RuntimeError):
        doc.batch(lambda session: (session.set_lookups('country', 1, {'offset': '6'}), (_ for _ in ()).throw(RuntimeError())))
    assert doc.lookups['country'][1] == {'offset': '6'} and doc.snapshot()['result'] == '16.0000'
    doc.set_lookups('area', 2, {'country': None})
    assert doc.snapshot()['_states']['result']['code'] == 'COMPUTE_INPUT_MISSING' and doc.lookup_requests() == []
    doc.set(doc.root.handle, 'party', True)
    assert doc.snapshot()['_states']['result']['code'] == 'COMPUTE_TYPE_ERROR'


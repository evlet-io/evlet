"""Owned tables (Table): row limits, change sets, row order, row permissions and the line pages."""

import pytest

from evlet import (AddIndex, Child, Currency, Database, Decimal, Integer, Link, Migration, Model, Recompute, Registry, Rule,
                   Table, Text, ValidationError, validate)
from evlet.business import ChildTable
from evlet.calc import CalcError, D, Document, F, check_plan, fingerprint, round
from finite_fixtures import FiniteMeta
from support import client
from support_records import FULL, build, child_model, patch

ALL = {'admin': FULL, 'editor': FULL, 'viewer': Rule(('read',))}


class Product(Model):
    permissions = ALL
    title = Text(default='product')


class Part(Child):
    hours = Decimal(default=0, minimum='0')


class Line(Child):
    product = Link(Product)
    qty = Decimal(default=1, minimum='0')
    rate = Currency(default=0)
    amount = Currency(compute=round(qty * rate, 2))
    parts = Table(Part, max_rows=9)
    hours = Decimal(compute=parts.sum('hours'))

    @validate
    def no_thirteen(self):
        if self.qty == 13:
            raise ValidationError({'qty': 'Thirteen is not allowed'})


class Order(Model):
    Meta = FiniteMeta
    permissions = ALL
    title = Text(default='order')
    lines = Table(Line, min_rows=1, max_rows=1000)
    total = Currency(compute=lines.sum('amount'))
    line_count = Integer(compute=lines.count())


class Pair(Model):
    Meta = FiniteMeta
    permissions = ALL
    rows = Table(Part, min_rows=2)


def lines(count, start=0, **values):
    return [{'_key': f'l{index}', 'qty': '1', 'rate': '2.50', **values} for index in range(start, start + count)]


def page(call, url, name='lines', **query):
    suffix = '&'.join(f'{key}={value}' for key, value in query.items())
    return call('GET', f'{url}/lines/{name}' + ('?' + suffix if suffix else ''))


@pytest.fixture(scope='module')
def three(serve_shared):
    """One order with three lines, for tests that only read it or are refused."""
    app = serve_shared(Order, Product, Pair)
    call = client(app)
    status, order, _ = call('POST', '/api/order', {'children': {'lines': lines(3)}})
    assert status == 201, order
    return app, call, f"/api/order/{order['id']}", order['_row_ids']


@pytest.mark.parametrize('options', [{'max_rows': 1001}, {'max_rows': 0}, {'min_rows': -1}, {'min_rows': 5, 'max_rows': 4},
                                     {'required': True, 'min_rows': 0}, {'max_rows': True}, {'min_rows': '1'}])
def test_table_refuses_conflicting_row_limits(options):
    with pytest.raises(ValueError):
        Table(Part, **options)


def test_table_row_limits_reach_the_plan():
    assert (Table(Part).min_rows, Table(Part).max_rows, Table(Part).required) == (0, 100, False)
    assert (Table(Part, required=True).min_rows, Table(Part, required=True, min_rows=3).min_rows) == (1, 3)
    assert Table(Part, min_rows=2, max_rows=1000).required

    class Plain(Model):
        permissions = ALL
        rows = Table(Part, max_rows=101)
    with pytest.raises(ValueError, match='finite-v1 root'):
        Registry(Plain)

    class Small(Model):
        permissions = ALL
        rows = Table(Part, max_rows=40, min_rows=2)
    Registry(Small)  # A root without finite-v1 may lower the limit.

    plan = Registry(Order, Product).plans[Order]
    assert (plan['limits']['collection_rows'], plan['limits']['document_rows']) == (1000, 5000)
    assert {key: (entry.get('min_rows'), entry.get('max_rows')) for key, entry in plan['tables'].items()} == \
        {'$root': (None, None), 'lines[*]': (1, 1000), 'lines[*].parts[*]': (0, 9)}
    with pytest.raises(CalcError) as error:
        Document(plan, {'children': {'lines': [{'children': {'parts': [{} for _ in range(10)]}}]}})
    assert error.value.code == 'CALCULATION_LIMIT_EXCEEDED'


@pytest.mark.parametrize('limits', [{'max_rows': 1001}, {'max_rows': -1}, {'max_rows': 2.0}, {'max_rows': None},
                                    {'min_rows': 5, 'max_rows': 4}])
def test_plan_check_refuses_bad_row_limits(limits):
    plan = Registry(Order, Product).plans[Order]
    broken = {**plan, 'tables': {**plan['tables'], 'lines[*]': {**plan['tables']['lines[*]'], **limits}}}
    broken['model_schema_hash'] = fingerprint(broken)
    with pytest.raises(CalcError, match='row limits'):
        check_plan(broken)


def test_min_and_max_rows_are_enforced_on_save(serve):
    call = client(serve(Order, Product, Pair))
    status, error, _ = call('POST', '/api/order', {'children': {'lines': []}})
    assert status == 422 and error['fields'] == {'lines': 'Add at least one row'}
    status, error, _ = call('POST', '/api/order', {'children': {'lines': [{'children': {'parts': [{} for _ in range(10)]}}]}})
    assert status == 422 and list(error['fields'].values()) == ['Use at most 9 rows'] and next(iter(error['fields'])).endswith('.parts')
    status, error, _ = call('POST', '/api/order', {'children': {'lines': lines(1001)}})
    assert status == 422 and error['fields'] == {'lines': 'Use at most 1000 rows'}
    status, order, _ = call('POST', '/api/order', {'children': {'lines': lines(1)}})
    assert status == 201, order
    only = order['children']['lines'][0]['id']
    status, error, _ = patch(call, f"/api/order/{order['id']}", {'children': {'lines': {'delete': [only]}}})
    assert status == 422 and error['fields'] == {'lines': 'Add at least one row'}
    status, error, _ = call('POST', '/api/pair', {'children': {'rows': [{}]}})
    assert status == 422 and error['fields'] == {'rows': 'Add at least 2 rows'}
    assert call('POST', '/api/pair', {'children': {'rows': [{}, {}]}})[0] == 201


def test_change_sets_create_update_delete_and_reorder_in_one_request(serve):
    call = client(serve(Order, Product, Pair))
    status, order, _ = call('POST', '/api/order', {'children': {'lines': lines(5)}})
    assert status == 201 and order['total'] == '12.50'
    url, ids = f"/api/order/{order['id']}", order['_row_ids']
    a, b, c, d, e = (ids[f'l{index}'] for index in range(5))
    body = {'children': {'lines': {'create': [{'_key': 'n1', 'qty': '2', 'rate': '1'}, {'_key': 'n2', 'qty': '4', 'rate': '1'}],
                                   'update': [{'id': b, 'qty': '3'}], 'delete': [d], 'order': ['n1', e, c, a]}}}
    status, saved, _ = patch(call, url, body)
    assert status == 200, saved
    n1, n2 = saved['_row_ids']['n1'], saved['_row_ids']['n2']
    # Listed rows (n1, e, c, a) take the places they held among a, c, e, n1; b keeps its place and n2 appends.
    assert [row['id'] for row in saved['children']['lines']] == [n1, b, e, c, a, n2]
    assert (saved['total'], saved['line_count']) == ('21.00', 6)
    assert [row['id'] for row in page(call, url)[1]['items']] == [n1, b, e, c, a, n2]
    # A reorder alone changes no values.
    status, saved, _ = patch(call, url, {'children': {'lines': {'order': [n2, n1]}}})
    assert [row['id'] for row in saved['children']['lines']] == [n2, b, e, c, a, n1] and saved['total'] == '21.00'
    status, saved, _ = patch(call, url, {'children': {'lines': {'delete': [n2, n1]}}})
    assert (saved['total'], saved['line_count']) == ('15.00', 4)
    status, saved, _ = patch(call, url, {'title': 'kept', 'children': {'lines': {'create': [{'qty': '1', 'rate': '1'}]}}})
    assert saved['children']['lines'][-1]['qty'] == '1.0000' and saved['total'] == '16.00'
    assert len(saved['_row_ids']) == 1 and saved['title'] == 'kept'
    # A full replacement list is accepted too.
    current = [row['id'] for row in saved['children']['lines']]
    status, saved, _ = patch(call, url, {'children': {'lines': [{'id': current[-1]}, {'id': current[0], 'qty': '2'}]}})
    assert [row['id'] for row in saved['children']['lines']] == [current[-1], current[0]]
    assert (saved['total'], saved['line_count']) == ('6.00', 2)


def test_nested_change_sets_update_parent_totals(serve):
    call = client(serve(Order, Product, Pair))
    body = {'children': {'lines': [{'_key': 'a', 'qty': '1', 'rate': '1', 'children': {
        'parts': [{'_key': 'p1', 'hours': '1'}, {'_key': 'p2', 'hours': '2'}]}}]}}
    status, order, _ = call('POST', '/api/order', body)
    assert status == 201 and order['children']['lines'][0]['hours'] == '3.0000'
    url, ids = f"/api/order/{order['id']}", order['_row_ids']
    change = {'children': {'lines': {
        'update': [{'id': ids['a'], 'children': {'parts': {'create': [{'_key': 'p3', 'hours': '5'}], 'delete': [ids['p1']],
                                                           'order': ['p3', ids['p2']]}}}],
        'create': [{'_key': 'b', 'qty': '2', 'rate': '1', 'children': {'parts': {'create': [{'_key': 'q1', 'hours': '4'}]}}},
                   {'_key': 'c', 'qty': '1', 'rate': '3', 'children': {'parts': [{'_key': 'r1', 'hours': '6'}]}}]}}}
    status, saved, _ = patch(call, url, change)
    assert status == 200, saved
    first, second, third = saved['children']['lines']
    assert [part['id'] for part in first['children']['parts']] == [saved['_row_ids']['p3'], ids['p2']]
    assert (first['hours'], second['hours'], third['hours']) == ('7.0000', '4.0000', '6.0000')
    assert (saved['total'], saved['line_count']) == ('6.00', 3)
    status, saved, _ = patch(call, url, {'children': {'lines': {'update': [
        {'id': ids['a'], 'qty': '4', 'children': {'parts': {'update': [{'id': ids['p2'], 'hours': '1'}]}}}]}}})
    assert saved['children']['lines'][0]['hours'] == '6.0000' and saved['total'] == '9.00'


@pytest.mark.parametrize('change, field', [
    (lambda ids: {'create': [{'_key': 'ok', 'qty': '1'}, {'_key': 'bad', 'qty': '13'}], 'delete': [ids['l0']]}, lambda ids: 'lines.bad.qty'),
    (lambda ids: {'update': [{'id': ids['l1'], 'qty': '-1'}], 'delete': [ids['l2']], 'order': [ids['l1'], ids['l0']]},
     lambda ids: f"lines.{ids['l1']}.qty"),
    (lambda ids: {'update': [{'id': ids['l0'], 'children': {'parts': {'create': [{'_key': 'p', 'hours': '-2'}]}}}], 'delete': [ids['l2']]},
     lambda ids: f"lines.{ids['l0']}.parts.p.hours"),
], ids=['created-row', 'updated-row', 'nested-row'])
def test_a_row_error_rolls_back_the_whole_change(three, change, field):
    app, call, url, ids = three
    before = call('GET', url)[1]
    status, error, _ = patch(call, url, {'title': 'changed', 'children': {'lines': change(ids)}})
    assert status == 422 and field(ids) in error['fields'], error
    assert call('GET', url)[1] == before


@pytest.mark.parametrize('change, message', [
    (lambda ids: {'insert': []}, 'only create'), (lambda ids: {'create': {}}, 'lists'),
    (lambda ids: {'create': [{'id': ids['l0']}]}, 'take no id'), (lambda ids: {'update': [{'id': 999999}]}, 'belong'),
    (lambda ids: {'delete': [ids['l0'], ids['l0']]}, 'belong'),
    (lambda ids: {'update': [{'id': ids['l0']}], 'delete': [ids['l0']]}, 'belong'),
    (lambda ids: {'order': [ids['l0'], ids['l0']]}, 'once'), (lambda ids: {'order': ['missing']}, 'Order lists'),
    (lambda ids: {'delete': [ids['l0']], 'order': [ids['l0']]}, 'deleted'), (lambda ids: {'update': ['x']}, 'object'),
    (lambda ids: {'delete': ['1']}, 'belong'),
])
def test_malformed_change_sets_are_refused(three, change, message):
    app, call, url, ids = three
    before = call('GET', url)[1]
    status, error, _ = patch(call, url, {'children': {'lines': change(ids)}})
    assert status == 422 and message in error['fields']['lines'], error
    assert call('GET', url)[1] == before


@pytest.mark.parametrize('query', ['limit=0', 'limit=101', 'offset=-1', 'limit=x', 'other=1', 'limit=1&limit=2'])
def test_line_pages_refuse_bad_queries(three, query):
    app, call, url, ids = three
    assert call('GET', f'{url}/lines/lines?{query}')[0] == 422


def test_line_pages_check_their_route(three):
    app, call, url, ids = three
    assert call('GET', f'{url}/lines/missing')[0] == 404
    assert call('GET', f"{url}/lines/lines/{ids['l0']}")[0] == 404
    assert call('GET', f'{url}/lines/lines/0/parts')[0] == 404
    assert call('GET', '/api/order/999999/lines/lines')[0] == 404
    assert call('POST', f'{url}/lines/lines', {})[0] == 405
    assert page(call, url, limit=2)[1]['items'][1]['id'] == ids['l1']
    # A row id of another order is not a row of this one.
    status, other, _ = call('POST', '/api/order', {'children': {'lines': lines(1)}})
    assert call('GET', f"{url}/lines/lines/{other['_row_ids']['l0']}/parts")[0] == 404


def test_row_scope_and_field_rules_apply_to_change_sets_and_pages(serve):
    class Note(Child):
        permissions = {'admin': FULL, 'editor': Rule(('read', 'create', 'update'))}
        text = Text(default='')

    class Area(Child):
        permissions = {'admin': FULL, 'editor': Rule(('read', 'create', 'update', 'delete'), read_fields=('region', 'amount'),
                                                     scope=lambda user: {'region': 'east'})}
        region = Text(default='east')
        amount = Currency(default=0)
        secret = Text(default='hidden value')
        notes = Table(Note)

    class Territory(Model):
        Meta = FiniteMeta
        permissions = {'admin': FULL, 'editor': FULL}
        title = Text(default='t')
        areas = Table(Area, max_rows=300)

    app = serve(Territory)
    admin, editor = client(app), client(app, 'editor')
    rows = [{'_key': f'r{index}', 'region': 'west' if index % 5 == 0 else 'east', 'amount': str(index)} for index in range(150)]
    rows[1]['children'] = {'notes': [{'text': 'kept'}]}
    status, territory, _ = admin('POST', '/api/territory', {'children': {'areas': rows}})
    assert status == 201, territory
    url, ids = f"/api/territory/{territory['id']}", territory['_row_ids']
    west = [ids[f'r{index}'] for index in range(0, 150, 5)]
    east = [ids[f'r{index}'] for index in range(150) if index % 5]

    status, detail, _ = editor('GET', url)
    assert [row['id'] for row in detail['children']['areas']] == east[:100]
    assert detail['children_pages'] == {'areas': {'total': 120, 'limit': 100, 'partial': True}}
    assert set(detail['children']['areas'][0]) == {'id', 'region', 'amount', 'children'}
    status, result, _ = page(editor, url, 'areas', offset=100)
    assert result['total'] == 120 and [row['id'] for row in result['items']] == east[100:] and 'secret' not in result['items'][0]
    assert page(admin, url, 'areas', limit=1)[1]['total'] == 150
    assert page(editor, url, f'areas/{ids["r1"]}/notes')[1]['total'] == 1
    assert page(editor, url, f'areas/{west[0]}/notes')[0] == 404
    assert page(editor, url, f'areas/{east[0]}/missing')[0] == 404

    # Hidden rows cannot be targeted; a delete needs delete permission on the whole subtree.
    for change in ({'update': [{'id': west[0], 'amount': '1'}]}, {'delete': [west[1]]}, {'order': [west[2], east[0]]}):
        status, error, _ = patch(editor, url, {'children': {'areas': change}})
        assert status == 422 and 'belong' in error['fields']['areas'], error
    assert patch(editor, url, {'children': {'areas': {'delete': [ids['r1']]}}})[0] == 403
    # A created row must stay inside the editor's row scope.
    assert patch(editor, url, {'children': {'areas': {'create': [{'region': 'west'}]}}})[0] == 404

    status, saved, _ = patch(editor, url, {'children': {'areas': {
        'create': [{'_key': 'new', 'amount': '9'}], 'delete': [ids['r2']], 'order': [east[2], 'new', east[0]]}}})
    assert status == 200, saved
    _, full, _ = admin('GET', url)
    order = [row['id'] for row in full['children']['areas']] + [row['id'] for row in page(admin, url, 'areas', offset=100)[1]['items']]
    # Listed rows take the places they held (the new row first appends); hidden west rows stay put.
    new = saved['_row_ids']['new']
    expected = [ids[f'r{index}'] for index in range(150) if index != 2] + [new]
    listed = [east[2], new, east[0]]
    for slot, row in zip(sorted(expected.index(row) for row in listed), listed):
        expected[slot] = row
    assert order == expected
    assert all(row['secret'] == 'hidden value' for row in full['children']['areas'])


def test_hidden_rows_keep_their_stored_positions(serve):
    class Zone(Child):
        permissions = {'admin': FULL, 'editor': Rule(('read', 'create', 'update', 'delete'), scope=lambda user: {'region': 'east'})}
        region = Text(default='east')

    class Map(Model):
        Meta = FiniteMeta
        permissions = {'admin': FULL, 'editor': FULL}
        zones = Table(Zone)

    app = serve(Map)
    admin, editor = client(app), client(app, 'editor')
    keys = ['w0', 'e1', 'e2', 'w3', 'e4']
    _, saved, _ = admin('POST', '/api/map', {'children': {'zones': [{'_key': key, 'region': 'west' if key[0] == 'w' else 'east'}
                                                                    for key in keys]}})
    url, ids = f"/api/map/{saved['id']}", saved['_row_ids']
    zone = child_model(app.registry, 'zones')

    def stored():
        with app.database.transaction() as tx:
            return {str(row.id): row.evlet_position for row in tx.list(zone, limit=100)}
    before = stored()

    def order():
        return [row['id'] for row in admin('GET', url)[1]['children']['zones']]

    def hidden_kept():
        return all(stored()[ids[key]] == before[ids[key]] for key in ('w0', 'w3'))

    status, result, _ = patch(editor, url, {'children': {'zones': [{'id': ids['e4']}, {'id': ids['e2']}, {'id': ids['e1']}]}})
    assert status == 200, result
    assert order() == [ids['w0'], ids['e4'], ids['e2'], ids['w3'], ids['e1']] and hidden_kept()
    status, result, _ = patch(editor, url, {'children': {'zones': {'delete': [ids['e4']], 'create': [{'_key': 'n'}]}}})
    assert order() == [ids['w0'], ids['e2'], ids['w3'], ids['e1'], result['_row_ids']['n']] and hidden_kept()
    # A full list fills the visible places in order (the row n left out is removed); hidden rows stay put.
    status, result, _ = patch(editor, url, {'children': {'zones': [{'id': ids['e1']}, {'_key': 'm'}, {'id': ids['e2']}]}})
    assert order() == [ids['w0'], ids['e1'], ids['w3'], result['_row_ids']['m'], ids['e2']] and hidden_kept()


def test_child_table_of_records_takes_change_sets_and_pages(serve):
    class Memo(Model):
        permissions = ALL
        title = Text(default='memo')

    class MemoItem(Model):
        permissions = ALL
        memo = Link(Memo, required=True)
        body = Text(default='')

    call = client(serve(Memo, MemoItem, children=(ChildTable(Memo, 'items', MemoItem, 'memo', 'Items'),)))
    status, memo, _ = call('POST', '/api/memo', {'children': {'items': [{'body': 'one'}, {'body': 'two'}]}})
    assert status == 201, memo
    url = f"/api/memo/{memo['id']}"
    first, second = (row['id'] for row in memo['children']['items'])
    status, saved, _ = patch(call, url, {'children': {'items': {'create': [{'body': 'three'}], 'update': [{'id': first, 'body': 'uno'}],
                                                               'delete': [second]}}})
    assert status == 200 and [row['body'] for row in saved['children']['items']] == ['uno', 'three']
    status, error, _ = patch(call, url, {'children': {'items': {'order': [first]}}})
    assert status == 422 and 'no stored order' in error['fields']['items']
    status, rows, _ = page(call, url, 'items')
    assert [row['body'] for row in rows['items']] == ['uno', 'three'] and 'memo' not in rows['items'][0]


def test_full_list_is_refused_when_the_detail_holds_only_the_first_page(serve):
    call = client(serve(Order, Product, Pair))
    status, order, _ = call('POST', '/api/order', {'children': {'lines': lines(100)}})
    url = f"/api/order/{order['id']}"
    detail = call('GET', url)[1]
    assert 'children_pages' not in detail
    # At 100 rows the whole collection is embedded, so a full-list save keeps working.
    rows = [{'id': row['id'], 'qty': row['qty']} for row in detail['children']['lines']]
    rows[0]['qty'] = '2'
    status, saved, _ = patch(call, url, {'children': {'lines': rows + [{'_key': 'extra'}]}})
    assert status == 200 and saved['line_count'] == 101 and saved['children_pages']['lines']['total'] == 101
    detail = call('GET', url)[1]
    status, error, _ = patch(call, url, {'children': {'lines': [{'id': row['id']} for row in detail['children']['lines']]}})
    assert status == 422 and 'change set' in error['fields']['lines']
    assert page(call, url, limit=1)[1]['total'] == 101
    status, saved, _ = patch(call, url, {'children': {'lines': {'delete': [saved['_row_ids']['extra']]}}})
    assert status == 200 and saved['line_count'] == 100


def test_client_keys_never_collide_with_saved_row_ids(serve):
    call = client(serve(Order, Product, Pair))
    status, order, _ = call('POST', '/api/order', {'children': {'lines': lines(3)}})
    url, first = f"/api/order/{order['id']}", order['_row_ids']['l0']
    status, saved, _ = patch(call, url, {'children': {'lines': [{'id': first}, {'_key': str(first), 'qty': '2'}]}})
    assert status == 200, saved
    assert saved['_row_ids'] == {str(first): saved['children']['lines'][1]['id']} and saved['line_count'] == 2
    status, saved, _ = patch(call, url, {'children': {'lines': {'create': [{'_key': str(first)}, {'_key': '999'}]}}})
    assert status == 200 and saved['line_count'] == 4, saved


def test_recompute_reads_every_row_of_a_large_table(tmp_path, serve):
    def models(factor):
        class BigLine(Child):
            qty = Decimal(default=1)
            amount = Currency(compute=F('qty') * D(factor))

        class Big(Model):
            Meta = FiniteMeta
            storage_name = 'big'
            permissions = ALL
            title = Text(default='', index=True)
            lines = Table(BigLine, max_rows=300)
            total = Currency(compute=lines.sum('amount'))
        return Big

    base = Migration('0000_base', AddIndex('big', 'title'))
    app = serve(models('1'), migrations=[base], folder=tmp_path)
    status, big, _ = client(app)('POST', '/api/big', {'children': {'lines': [{'qty': '1'} for _ in range(150)]}})
    assert status == 201 and big['total'] == '150.00'
    steps = [base, Migration('0001_recompute', Recompute('big_lines', ('amount',)), Recompute('big', ('total',)))]
    database = Database(tmp_path / 'records.sqlite3', Registry(models('2')), migrations=steps)
    assert database.migrate(steps) == ['0001_recompute']
    upgraded = build(database)
    call = client(upgraded)
    url = f"/api/big/{big['id']}"
    assert call('GET', url)[1]['total'] == '300.00'
    assert {row['amount'] for row in page(call, url, offset=100)[1]['items']} == {'2.00'}
    upgraded.database.close()

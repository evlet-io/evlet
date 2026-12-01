"""List filters on the Playground's Item: operators by type, child table groups, permissions and hostile input."""

import copy
import json
from urllib.parse import quote

import pytest

from evlet import Policy, Rule, ValidationError
from evlet.query import MAX_CONDITIONS, SqlQuery, conditions
from examples.playground.items import Item
from support import client, copy_storage


def price(key, price_list, rate, min_qty=0):
    return {'_key': key, 'price_list': price_list, 'rate': rate, 'min_qty': min_qty}


ITEMS = {
    'A-100': {'item_name': 'Steel bolt', 'item_group': 'spare part', 'standard_rate': '12.50', 'disabled': False,
              'introduced_on': '2026-01-15', 'brand': 'Atlas', 'weight_kg': '0.250',
              'prices': [price('a1', 'wholesale', '60.00', 10), price('a2', 'export', '20.00', 1)], 'barcodes': [{'_key': 'b', 'barcode': '6291041500213'}]},
    'B-200': {'item_name': 'Copper wire', 'item_group': 'raw material', 'standard_rate': '80.00', 'disabled': False,
              'introduced_on': '2026-03-01', 'brand': None, 'weight_kg': '5.000',
              'prices': [price('b1', 'wholesale', '40.00', 20)], 'barcodes': []},
    'C-300': {'item_name': 'Site survey', 'item_group': 'service', 'standard_rate': '450.00', 'disabled': True,
              'introduced_on': None, 'brand': 'atlas works', 'weight_kg': None, 'prices': [], 'barcodes': []},
}


@pytest.fixture(scope='module')
def shop(tmp_path_factory, _secured_database):
    """The Playground with three items and a customer, shared by the module: tests only read it."""
    from examples.playground.app import create_app
    folder = tmp_path_factory.mktemp('filters')
    copy_storage(_secured_database, folder)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv('EVLET_DATABASE', str(folder / 'business.sqlite3'))
        app = create_app()
        app.database.initialize()
        app.business.initialize()
    admin = client(app)
    status, customer, _ = admin('POST', '/api/customer', {'customer_name': 'Gulf Traders', 'currency': 'AED'})
    assert status == 201, customer
    for code, values in ITEMS.items():
        values = copy.deepcopy(values)
        children = {'prices': values.pop('prices'), 'barcodes': values.pop('barcodes')}
        if code == 'B-200':
            children['prices'][0]['customer'] = customer['id']
        status, created, _ = admin('POST', '/api/item', {'item_code': code, **values, 'children': children})
        assert status == 201, created
    app.customer_id = customer['id']
    yield app, admin
    app.database.close()


def listed(call, filters, model='item'):
    status, data, _ = call('GET', f'/api/{model}?order_by=item_code&filters=' + quote(json.dumps(filters)))
    return (status, [row['item_code'] for row in data['items']]) if status == 200 else (status, data)


def codes(call, filters):
    status, result = listed(call, filters)
    assert status == 200, (filters, result)
    return result


@pytest.mark.parametrize('filters, expected', [
    # text
    ([['brand', 'eq', 'Atlas']], ['A-100']),
    ([['item_name', 'ne', 'Steel bolt']], ['B-200', 'C-300']),
    ([['brand', 'icontains', 'ATLAS']], ['A-100', 'C-300']),
    ([['brand', 'contains', 'atlas']], ['C-300']),
    # Not like and not in also match empty values, as Frappe's do.
    ([['brand', 'nicontains', 'works']], ['A-100', 'B-200']),
    ([['brand', 'nin', ['Atlas']]], ['B-200', 'C-300']),
    ([['brand', 'in', ['Atlas', 'atlas works']]], ['A-100', 'C-300']),
    ([['item_code', 'startswith', 'B-']], ['B-200']),
    ([['brand', 'isnull', True]], ['B-200']),
    ([['brand', 'isnull', False]], ['A-100', 'C-300']),
    # select
    ([['item_group', 'in', ['spare part', 'service']]], ['A-100', 'C-300']),
    ([['item_group', 'nin', ['spare part', 'service']]], ['B-200']),
    # currency and decimal
    ([['standard_rate', 'gt', '12.50']], ['B-200', 'C-300']),
    ([['standard_rate', 'gte', '12.50']], ['A-100', 'B-200', 'C-300']),
    ([['standard_rate', 'lt', '80']], ['A-100']),
    ([['standard_rate', 'lte', '80']], ['A-100', 'B-200']),
    ([['standard_rate', 'between', ['12.50', '80.00']]], ['A-100', 'B-200']),
    ([['weight_kg', 'ne', '5']], ['A-100']),
    # date
    ([['introduced_on', 'eq', '2026-03-01']], ['B-200']),
    ([['introduced_on', 'lt', '2026-03-01']], ['A-100']),
    ([['introduced_on', 'gt', '2026-01-15']], ['B-200']),
    ([['introduced_on', 'between', ['2026-01-01', '2026-01-31']]], ['A-100']),
    ([['introduced_on', 'isnull', True]], ['C-300']),
    # check
    ([['disabled', 'eq', True]], ['C-300']),
    ([['disabled', 'eq', False]], ['A-100', 'B-200']),
    # link
    ([['default_customer', 'isnull', True]], ['A-100', 'B-200', 'C-300']),
    # several at once are combined with AND; the object form "field__operator": value still works
    ([['disabled', 'eq', False], ['standard_rate', 'gt', '20'], ['item_group', 'in', ['raw material']]], ['B-200']),
    ({'standard_rate__between': ['12.50', '80.00'], 'disabled': False}, ['A-100', 'B-200']),
    # child tables: one row must meet every condition, and each parent is listed once
    ([{'child': 'prices', 'match': 'any', 'where': [['price_list', 'eq', 'wholesale'], ['rate', 'gt', '50']]}], ['A-100']),
    ([{'child': 'prices', 'where': [['price_list', 'eq', 'wholesale'], ['rate', 'lt', '30']]}], []),
    ([{'child': 'prices', 'where': [['min_qty', 'gte', 10], ['rate', 'between', ['30', '70']]]}], ['A-100', 'B-200']),
    ([{'child': 'prices', 'match': 'none', 'where': [['price_list', 'eq', 'wholesale']]}], ['C-300']),
    ([{'child': 'barcodes', 'match': 'none', 'where': [['barcode', 'isnull', False]]}], ['B-200', 'C-300']),
    ([['prices.price_list', 'eq', 'export']], ['A-100']),
    ([['disabled', 'eq', False], ['prices.rate', 'gt', '0'], {'child': 'barcodes', 'match': 'none', 'where': [['barcode_type', 'eq', 'UPC']]}],
     ['A-100', 'B-200']),
])
def test_each_operator_and_group_by_field_type(shop, filters, expected):
    _, admin = shop
    assert codes(admin, filters) == expected


def test_a_link_filter_matches_its_record(shop):
    app, admin = shop
    assert codes(admin, [{'child': 'prices', 'where': [['customer', 'eq', app.customer_id]]}]) == ['B-200']


@pytest.mark.parametrize('filters', [
    [['disabled', 'gt', True]], [['item_group', 'icontains', 'part']], [['standard_rate', 'icontains', '1']],
    [['introduced_on', 'in', ['2026-03-01']]], [['standard_rate', 'between', ['1']]], [['brand', 'eq', None, 1]],
    [['brand', 'unknown', 'x']], [['standard_rate', 'gt', 'many']], [['introduced_on', 'eq', '01-03-2026']],
    [{'child': 'prices', 'where': []}], [{'child': 'prices', 'match': 'all', 'where': [['rate', 'gt', '1']]}],
    [{'child': 'prices', 'where': [['rate', 'gt', '1']], 'extra': 1}], [{'child': 'prices', 'where': [['rate', 'icontains', '1']]}],
])
def test_operators_a_type_does_not_take_and_malformed_groups_are_refused(shop, filters):
    _, admin = shop
    assert listed(admin, filters)[0] == 422


def test_each_parent_is_counted_once_and_measures_take_the_same_filters(shop):
    _, admin = shop
    status, data, _ = admin('GET', '/api/item?filters=' + quote(json.dumps([['prices.rate', 'gt', '0']])))
    assert status == 200 and data['total'] == 2 and len(data['items']) == 2
    status, data, _ = admin('GET', '/api/item/aggregate?measures=n:count&filters=' + quote(json.dumps([['prices.price_list', 'eq', 'wholesale']])))
    assert status == 200 and data['items'] == [{'n': 2}], data


def test_many_conditions_and_the_limit(shop):
    _, admin = shop
    many = [['standard_rate', 'gte', '0']] * 20 + [['brand', 'nicontains', f'zz{index}'] for index in range(20)] \
        + [{'child': 'prices', 'where': [['rate', 'gte', '0']] * 9}]
    assert len(many) == 41 and codes(admin, many) == ['A-100', 'B-200']
    status, result = listed(admin, [['standard_rate', 'gte', '0']] * (MAX_CONDITIONS + 1))
    assert status == 422 and 'at most' in json.dumps(result)
    assert listed(admin, [['standard_rate', 'gte', '0']] * 30 + [{'child': 'prices', 'where': [['rate', 'gte', '0']] * 21}])[0] == 422


@pytest.fixture
def restricted(shop, monkeypatch):
    """Viewers read items without standard_rate and price rows without rate; editors see only services."""
    app, _ = shop
    registry = app.registry
    prices = next(child.model for child in registry.children if child.parent is Item and child.name == 'prices')
    readable = tuple(name for name in Item.__fields__ if name != 'standard_rate')
    monkeypatch.setattr(app.business, 'policy', Policy(registry, rules={
        ('viewer', Item): Rule(('read',), read_fields=readable),
        ('viewer', prices): Rule(('read',), read_fields=('price_list', 'currency', 'min_qty', 'valid_from', 'customer')),
        ('editor', Item): Rule(('read', 'create', 'update'), scope=lambda user: {'item_group': 'service'}),
    }))
    return app


def test_hidden_fields_and_tables_are_refused_exactly_as_unknown_ones(restricted):
    viewer = client(restricted, 'viewer')
    unknown = listed(viewer, [['no_such_field', 'eq', 'x']])
    assert unknown[0] == 403
    # A hidden field gives exactly what an unknown one does, whatever the value would match.
    for filters in ([['standard_rate', 'gt', '0']], [['standard_rate', 'gt', '100000']], {'standard_rate__gt': '0'},
                    [['prices.rate', 'gt', '0']], [{'child': 'prices', 'match': 'none', 'where': [['rate', 'gt', '0']]}],
                    [['no_table.rate', 'gt', '0']], [['prices.no_such_field', 'eq', 'x']], [['default_customer__item_name', 'eq', 'x']]):
        assert listed(viewer, filters) == unknown, filters
    assert viewer('GET', '/api/item/aggregate?measures=n:count&filters=' + quote(json.dumps([['prices.rate', 'gt', '0']])))[0] == 403
    # Readable fields of the same tables still work.
    assert codes(viewer, [['prices.price_list', 'eq', 'wholesale'], ['prices.min_qty', 'gte', 15]]) == ['B-200']
    # The schema leaves hidden fields out and says what each readable field takes.
    models = {entry['name']: entry for entry in viewer('GET', '/api/schema')[1]['models']}
    fields = {field['name']: field for field in models['item']['fields']}
    assert 'standard_rate' not in fields and fields['brand']['operators'][:3] == ['eq', 'ne', 'in']
    assert fields['disabled']['operators'] == ['eq', 'ne', 'isnull'] and 'between' in fields['introduced_on']['operators']
    tables = {entry['name']: entry for entry in models['item']['children']}
    assert tables['prices']['filterable'] is True
    assert 'rate' not in {field['name'] for field in models[tables['prices']['model']]['fields']}


def test_the_row_scope_still_applies_to_filtered_lists(restricted):
    editor = client(restricted, 'editor')
    assert codes(editor, [['standard_rate', 'gte', '0']]) == ['C-300']
    assert codes(editor, [{'child': 'prices', 'match': 'none', 'where': [['rate', 'gte', '0']]}]) == ['C-300']
    assert codes(editor, [['prices.rate', 'gte', '0']]) == []


INJECTIONS = ["x' OR '1'='1", 'x"; DROP TABLE item; --', '%', '_', "') OR 1=1 --", '\\', 'atlas%']


@pytest.mark.parametrize('text', INJECTIONS)
def test_hostile_values_are_only_values(shop, text):
    _, admin = shop
    assert codes(admin, [['brand', 'eq', text]]) == []
    assert codes(admin, [['brand', 'icontains', text]]) == []
    assert codes(admin, [['barcodes.barcode', 'in', [text]]]) == []
    # A Select only takes its options.
    assert listed(admin, [['prices.price_list', 'in', [text]]])[0] == 422


@pytest.mark.parametrize('filters', [
    [['brand" = brand OR "1', 'eq', 'x']], [['brand', 'eq) OR (1=1', 'x']], [['prices"; --.rate', 'gt', '0']],
    [{'child': 'prices WHERE 1=1 --', 'where': [['rate', 'gt', '0']]}], [{'child': 'prices', 'where': [['rate" OR 1=1 --', 'gt', '0']]}],
    [['prices.rate', 'gt', '0 OR 1=1']], [['brand', 'icontains', 'a\x00b']], [['item_code', 'in', list(range(101))]],
])
def test_hostile_names_and_oversized_values_are_refused(shop, filters):
    _, admin = shop
    assert listed(admin, filters)[0] in (403, 422)
    status, data, _ = admin('GET', '/api/item')
    assert status == 200 and data['total'] == 3


def test_python_queries_take_the_same_filters(shop):
    app, _ = shop
    rows = app.database.list(Item, filters=[{'child': 'prices', 'where': [['price_list', 'eq', 'wholesale'], ['rate', 'gt', '50']]}])
    assert [row.item_code for row in rows] == ['A-100']
    with pytest.raises(ValidationError):
        SqlQuery(app.registry, Item).where([{'child': 'nothing', 'where': [['rate', 'gt', '1']]}])
    assert [type(item).__name__ for item in conditions([['a', 'eq', 1], ['t.b', 'eq', 2]])] == ['Condition', 'ChildGroup']

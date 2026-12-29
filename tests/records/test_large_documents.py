"""Documents with many rows: paged details, ETags over every row and bounded SQL statements per request."""

import pytest

from evlet import Activity, Child, Currency, Decimal, Integer, Link, Model, Registry, Rule, State, Table, Text, activity
from support import PASSWORD, client, copy_storage, http
from support_records import Counting, build, counted, etag, patch

ALL = {'admin': Rule(('read', 'create', 'update', 'delete'))}


class Product(Model):
    permissions = ALL
    title = Text(default='product')


class Part(Child):
    hours = Decimal(default=0, minimum='0')


class Line(Child):
    product = Link(Product)
    qty = Decimal(default=1, minimum='0')
    rate = Currency(default=0)
    amount = Currency(derived=True)
    parts = Table(Part, max_rows=9)
    hours = Decimal(derived=True)


class Order(Model):
    permissions = ALL
    title = Text(default='order')
    lines = Table(Line, min_rows=1, max_rows=1000)
    total = Currency(derived=True)
    line_count = Integer(derived=True)

    def derive(self):
        for line in self.lines:
            line.amount = line.qty * line.rate
            line.hours = sum(part.hours for part in line.parts)
        self.total = sum(line.amount for line in self.lines)
        self.line_count = len(self.lines)


class BigLine(Child):
    qty = Decimal(default=1)
    rate = Currency(default=0)
    amount = Currency(derived=True)


def big_totals(document):
    for line in document.lines:
        line.amount = line.qty * line.rate
    document.total = sum(line.amount for line in document.lines)


def big_model(name, recorded):
    meta = type('Meta', (), {'activity': Activity(tamper_evident=True) if recorded else None})
    lines = Table(BigLine, max_rows=1000)
    return type(name, (Model,), {
        '__module__': __name__, 'Meta': meta, 'permissions': ALL, 'title': Text(default=''), 'lines': lines,
        'total': Currency(derived=True), 'derive': big_totals,
        'docstate': State(State.Step('draft'), State.Step('issued', lock=True),
                          rules=(State.Move('draft', 'issued', 'Issue', key='issued'),))})


BigQuiet, BigHashed = big_model('BigQuiet', False), big_model('BigHashed', True)
MODELS = (Order, Product, BigQuiet, BigHashed)


def rows(count, start=0, **values):
    return [{'_key': f'l{index}', 'qty': '1', 'rate': '2.50', **values} for index in range(start, start + count)]


def stored(fill):
    """A module fixture: one document built by fill(call) -> ids once, in its own storage, for tests to copy."""
    @pytest.fixture(scope='module')
    def fixture(tmp_path_factory):
        folder = tmp_path_factory.mktemp('large-document')
        app = build(Counting(folder / 'big.sqlite3', Registry(*MODELS)))
        http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})
        ids = fill(client(app))
        app.database.close()
        return folder, ids
    return fixture


@stored
def thousand(call):
    product = call('POST', '/api/product', {})[1]['id']
    # A thousand rows with a Link id each pass the 64 KiB body limit, so they go in two requests.
    status, order, _ = call('POST', '/api/order', {'title': 'big', 'children': {'lines': rows(500, product=product)}})
    assert status == 201, order
    first = order['_row_ids']
    status, order, _ = patch(call, f"/api/order/{order['id']}", {'children': {'lines': {'create': rows(500, 500, product=product)}}})
    assert status == 200, order
    return {'product': product, 'url': f"/api/order/{order['id']}", 'rows': {**first, **order['_row_ids']}, 'saved': order}


@stored
def nested(call):
    lines = [{'_key': f'l{index}', 'qty': '1', 'rate': '1', 'children': {'parts': [{'hours': '1'} for _ in range(9)]}}
             for index in range(100)]
    return {'url': f"/api/order/{call('POST', '/api/order', {'children': {'lines': lines}})[1]['id']}"}


@stored
def wide(call):
    lines = rows(150)
    lines[140]['children'] = {'parts': [{'_key': 'deep', 'hours': '1'}]}
    status, order, _ = call('POST', '/api/order', {'children': {'lines': lines}})
    return {'url': f"/api/order/{order['id']}", 'rows': order['_row_ids']}


@stored
def recorded(call):
    urls = {}
    for name in ('bigquiet', 'bighashed'):
        status, record, _ = call('POST', f'/api/{name}', {'children': {'lines': rows(1000)}})
        assert status == 201, record
        urls[name] = f"/api/{name}/{record['id']}"
    return urls


@pytest.fixture
def opened(tmp_path):
    """opened(store) -> (app, signed-in admin, ids) over a fresh copy of a stored document."""
    apps = []

    def open_store(store):
        folder, ids = store
        target = tmp_path / f'copy{len(apps)}'
        copy_storage(folder, target)
        apps.append(build(Counting(target / 'big.sqlite3', Registry(*MODELS))))
        return apps[-1], client(apps[-1]), ids
    yield open_store
    for app in apps:
        app.database.close()


def test_a_thousand_row_document_answers_its_first_page(opened, thousand):
    app, call, ids = opened(thousand)
    saved = ids['saved']
    assert (saved['total'], saved['line_count']) == ('2500.00', 1000) and len(ids['rows']) == 1000
    assert len(saved['children']['lines']) == 100
    assert saved['children_pages'] == {'lines': {'total': 1000, 'limit': 100, 'partial': True}}
    (status, detail, _), statements = counted(call, 'GET', ids['url'])
    assert status == 200 and len(detail['children']['lines']) == 100 and detail['children']['lines'][0]['product'] == ids['product']
    assert detail['children_pages']['lines']['total'] == 1000
    # Was 607 for 100 rows before batching.
    assert statements <= 13, statements
    assert Counting.draft_clock_writes == 0


def test_line_pages_page_through_every_row(opened, thousand):
    app, call, ids = opened(thousand)
    status, page, _ = call('GET', f"{ids['url']}/lines/lines?limit=100&offset=900")
    assert status == 200 and page['total'] == 1000 and (page['limit'], page['offset']) == (100, 900)
    assert [row['id'] for row in page['items']] == [ids['rows'][f'l{index}'] for index in range(900, 1000)]
    item = page['items'][0]
    assert 'evlet_owner' not in item and 'evlet_position' not in item and item['children'] == {'parts': []}


def test_nested_rows_load_with_a_bounded_statement_count(opened, nested):
    app, call, ids = opened(nested)
    (status, detail, _), statements = counted(call, 'GET', ids['url'])
    assert status == 200 and len(detail['children']['lines']) == 100 and 'children_pages' not in detail
    assert all(len(line['children']['parts']) == 9 and line['hours'] == '9.0000' for line in detail['children']['lines'])
    # Was 2,407 before batching.
    assert statements <= 11, statements
    first = detail['children']['lines'][0]
    status, parts, _ = call('GET', f"{ids['url']}/lines/lines/{first['id']}/parts?limit=5")
    assert parts['total'] == 9 and [part['id'] for part in parts['items']] == [part['id'] for part in first['children']['parts'][:5]]


def test_saving_a_thousand_row_document_runs_a_bounded_number_of_statements(opened, thousand):
    app, call, ids = opened(thousand)
    url = ids['url']
    (status, saved, _), statements = counted(call, 'PATCH', url, {'title': 'renamed'}, headers=etag(call, url))
    assert status == 200 and saved['title'] == 'renamed' and saved['total'] == '2500.00'
    # Was 2,021 for 100 rows before batching; the draft clock advances once whatever the row count.
    assert Counting.draft_clock_writes == 1
    assert statements <= 39, statements
    last = ids['rows']['l999']
    body = {'children': {'lines': {'update': [{'id': last, 'qty': '3'}]}}}
    (status, saved, _), statements = counted(call, 'PATCH', url, body, headers=etag(call, url))
    assert status == 200 and saved['total'] == '2505.00' and saved['line_count'] == 1000
    assert Counting.draft_clock_writes == 1
    assert statements <= 41, statements
    assert call('GET', f'{url}/lines/lines?limit=1&offset=999')[1]['items'][0]['qty'] == '3.0000'
    status, error, _ = patch(call, url, {'children': {'lines': {'create': [{'qty': '1'}]}}})
    assert status == 422 and error['fields'] == {'lines': 'Use at most 1000 rows'}


def test_saving_nested_rows_runs_a_bounded_number_of_statements(opened, nested):
    app, call, ids = opened(nested)
    url = ids['url']
    (status, saved, _), statements = counted(call, 'PATCH', url, {'title': 'nested'}, headers=etag(call, url))
    assert status == 200, saved
    # Was 9,221 before batching.
    assert Counting.draft_clock_writes == 1
    assert statements <= 35, statements


@pytest.mark.parametrize('change', ['update', 'order', 'nested'])
def test_the_etag_covers_rows_beyond_the_first_page(opened, wide, change):
    app, call, ids = opened(wide)
    url, keys = ids['url'], ids['rows']
    stale = call('GET', url)[2][b'etag']
    body = {'update': {'update': [{'id': keys['l140'], 'qty': '2', 'rate': '1.25'}]},  # Same amount, so totals do not change.
            'order': {'order': [keys['l149'], keys['l120']]},
            'nested': {'update': [{'id': keys['l140'], 'children': {'parts': {'update': [{'id': keys['deep'], 'hours': '1'}],
                                                                              'create': [{'hours': '0'}]}}}]}}[change]
    status, saved, headers = call('PATCH', url, {'children': {'lines': body}}, headers={b'if-match': stale})
    assert status == 200, saved
    assert headers[b'etag'] != stale and headers[b'etag'] == call('GET', url)[2][b'etag']
    assert len(saved['children']['lines']) == 100 and saved['children_pages']['lines']['total'] == 150
    stale_write = {'children': {'lines': {'update': [{'id': keys['l140'], 'qty': '5'}]}}}
    assert call('PATCH', url, stale_write, headers={b'if-match': stale})[0] == 409


def test_a_recorded_patch_of_a_thousand_rows_costs_a_few_statements_more(opened, recorded):
    app, call, urls = opened(recorded)
    counts = {}
    for name, url in urls.items():
        row_ids = [row['id'] for offset in range(0, 1000, 100) for row in call('GET', f'{url}/lines/lines?offset={offset}')[1]['items']]
        body = {'title': 'All', 'children': {'lines': {'update': [{'id': row_id, 'qty': '2'} for row_id in row_ids]}}}
        (status, saved, _), counts[name] = counted(call, 'PATCH', url, body, headers=etag(call, url))
        assert status == 200 and saved['total'] == '5000.00'
    # The previous hash, the entry, the guard trigger that runs with the insert, and the `_activity` summary.
    assert counts['bighashed'] <= counts['bigquiet'] + 4, counts
    entry = call('GET', f'{url}/activity')[1]['items'][0]
    assert len(entry['data']['rows']['lines']['updated']) == 1000 and entry['data']['fields']['total']['new'] == '5000.00'
    assert activity.verify(app.database)[1] == []

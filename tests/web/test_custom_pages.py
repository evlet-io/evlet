"""A page an app writes itself over the public browser client: the client's address, and the Playground's Quotes page and model."""

import pytest

from support import client, http
from support_web import page_config

CLIENT = '/assets/evlet-client.js'
PORTAL, SITE = {b'host': b'portal.localhost:8000'}, {b'host': b'site.localhost:8000'}


@pytest.fixture
def hosted(secured):
    """The Playground on its own hosts, with the Quotes page at /quotes."""
    from examples.playground.app import build_app, playground_routes
    routes = playground_routes(8000)
    app = build_app(secured.database, secured.business.auth, routes=routes)
    app.business.initialize()
    return app


def quote(c, **values):
    customer = c('POST', '/api/customer', {'customer_name': 'Acme Trading'})[1]['id']
    status, record, headers = c('POST', '/api/quote', {
        'title': 'Fit-out', 'customer': customer, 'discount_percent': '10',
        'children': {'lines': [{'_key': 'a', 'description': 'Desk', 'qty': '3', 'rate': '100.50'}]}, **values})
    assert status == 201, record
    return f"/api/quote/{record['id']}", record, {b'if-match': headers[b'etag']}


def test_the_client_is_one_file_at_a_stable_address(hosted):
    status, script, headers = http(hosted, 'GET', CLIENT)
    assert status == 200 and headers[b'content-type'].startswith(b'text/javascript')
    # A page that imports it needs nothing else, and gets the client of the running version.
    assert b'import' not in script and b'connect' in script and headers[b'cache-control'] == b'no-store'
    assert http(hosted, 'GET', CLIENT, headers=PORTAL)[0] == 200
    # A public site shows nothing of the framework behind it.
    assert http(hosted, 'GET', CLIENT, headers=SITE)[0] == 404


def test_the_quotes_page_is_served_with_its_config(hosted):
    status, page, _ = http(hosted, 'GET', '/quotes')
    assert status == 200 and page_config(page)['frontend'] == 'playground.quotes' and page_config(page)['base'] == '/quotes'
    assert CLIENT.encode() in http(hosted, 'GET', '/quotes/quotes.js')[1]
    # On the portal's own host that path is the portal's.
    assert page_config(http(hosted, 'GET', '/quotes', headers=PORTAL)[1])['frontend'] == 'playground.portal'


def test_a_preview_gives_the_totals_and_a_half_typed_number_is_an_error_not_a_failure(secured):
    c = client(secured, 'editor')
    line = {'_key': 'a', 'description': 'Desk', 'qty': '3', 'rate': '100.50'}
    values = c('POST', '/api/_draft/quote', {'values': {'discount_percent': '10', 'children': {'lines': [line]}}})[1]['values']
    assert (values['net_total'], values['discount'], values['grand_total']) == ('301.50', '30.15', '271.35')
    status, draft, _ = c('POST', '/api/_draft/quote', {'values': {'children': {'lines': [{**line, 'qty': '3x'}, {**line, '_key': 'b'}]}}})
    assert status == 200 and 'lines.a.qty' in draft['errors'] and 'lines.b.qty' not in draft['errors']
    assert draft['values']['net_total'] == '301.50'
    assert c('POST', '/api/_draft/quote', {'values': {'grand_total': '1.00'}})[0] == 422
    assert c('GET', '/api/quote')[1]['items'] == []


def test_a_quote_is_sent_extended_and_accepted(secured):
    c = client(secured, 'editor')
    path, record, revision = quote(c)
    assert record['grand_total'] == '271.35'
    assert c('PATCH', path, {'grand_total': '1.00'}, headers=revision)[0] == 422
    status, sent, headers = c('POST', path + '/moves/send', {}, headers=revision)
    assert status == 200 and [move['key'] for move in sent['_moves']] == ['revise', 'accept', 'decline']
    revision = {b'if-match': headers[b'etag']}
    assert c('PATCH', path, {'title': 'Other'}, headers=revision)[0] == 422
    prompt = c('POST', path + '/actions/extend', {}, headers=revision)[1]['_outcome']['prompt']
    submit = f"/api/_prompts/{prompt['ticket']}/submit"
    assert c('POST', submit, {'values': {'valid_until': '2020-01-01'}})[1]['fields'] == {'valid_until': 'Pick a date from today on'}
    assert c('POST', submit, {'values': {'valid_until': '2099-02-01'}})[0] == 200
    record, headers = c('GET', path)[1:]
    assert record['valid_until'] == '2099-02-01' and record['docstate'] == 'sent'
    assert c('POST', path + '/moves/accept', {}, headers={b'if-match': headers[b'etag']})[1]['docstate'] == 'accepted'


def test_a_quote_without_lines_is_not_sent(secured):
    c = client(secured, 'editor')
    path, _, revision = quote(c, children={'lines': []})
    status, answer, _ = c('POST', path + '/moves/send', {}, headers=revision)
    assert status == 422 and answer['fields'] == {'lines': 'Add a line before sending the quote'}

"""Values read when a record is shown: fetched copies and queries in every response, and money measures with their currency."""

import pytest

from evlet import Child, Count, Currency, Decimal, Link, Model, Query, Ref, Registry, Rule, Select, Sum, Table, Text, depends
from support import client
from support_core import patch

WRITE = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update'))}


# Virtual values in record responses

class Terms(Model):
    permissions = WRITE
    title = Text(required=True)
    limit = Currency(default='100.00')


class Visit(Model):
    permissions = {**WRITE, 'editor': Rule(('read', 'create', 'update'),
                                           read_fields=('terms_link', 'hours', 'double', 'title_copy', 'hours_plus'))}
    terms_link = Link(Terms, required=True)
    hours = Decimal(scale=2, default='2')
    rate = Currency(default='10.00')
    terms = Query(Terms, filters={'id': Ref('terms_link')}, fields=['limit'])
    title_copy = Text(fetch='terms_link.title', stored=False)

    @depends('terms.limit')
    def limit_of_terms(self):
        return self.terms.limit
    limit_copy = Currency(query=limit_of_terms, stored=False)

    @depends('hours')
    def ten_an_hour(self):
        return self.hours * 10
    double = Currency(query=ten_an_hour, stored=False)

    @depends('hours', 'rate')
    def at_rate(self):
        return self.hours * self.rate
    charged = Currency(query=at_rate, stored=False)

    @depends('hours')
    def plus(self):
        return self.hours + 1
    hours_plus = Decimal(scale=2, query=plus, stored=False)

    class Line(Child):
        qty = Decimal(scale=2, default='1')

        @depends('qty')
        def doubled(self):
            return self.qty * 2
        twice = Decimal(scale=2, query=doubled, stored=False)
    lines = Table(Line)


# Money measures carry the currency they are in

class Customer(Model):
    permissions = WRITE
    title = Text(required=True)
    currency_code = Select(['AED', 'SAR', 'USD'], default='AED')

    class Meta:
        measures = {'contracts': Count('contract', link='customer'),
                    'contract_value': Sum('value', model='contract', link='customer'),
                    'fees': Sum('fee', model='contract', link='customer')}


class Contract(Model):
    permissions = WRITE
    customer = Link(Customer, required=True)
    currency_code = Select(['AED', 'SAR', 'USD'], default='AED')
    value = Currency(default='0.00', currency='customer.currency_code')
    fee = Currency(default='0.00', currency='currency_code')

    class Meta:
        measures = {'count': Count(), 'total_fees': Sum('fee'), 'total_value': Sum('value')}


class Wallet(Model):
    permissions = {**WRITE, 'editor': Rule(('read',), read_fields=('owner', 'balance'))}
    owner = Text(default='')
    code = Select(['AED', 'SAR'], default='SAR')
    balance = Currency(default='5.00', currency='code')

    class Meta:
        measures = {'balances': Sum('balance')}


RECORDS = Registry(Terms, Visit, Customer, Contract, Wallet)
VIRTUAL = {'limit_copy': '500.00', 'double': '20.00', 'charged': '20.00', 'title_copy': 'Gold', 'hours_plus': '3.00'}


@pytest.fixture
def records(make_app):
    app = make_app(RECORDS, users=('editor',))
    return app, client(app)


def test_record_responses_include_virtual_results(records):
    app, c = records
    terms = c('POST', '/api/terms', {'title': 'Gold', 'limit': '500'})[1]
    status, visit, _ = c('POST', '/api/visit', {'terms_link': terms['id'], 'children': {'lines': [{'qty': str(n)} for n in range(1, 4)]}})
    assert status == 201, visit
    url = f"/api/visit/{visit['id']}"
    # The create response, the record and an update response all carry them, rows too.
    assert {name: visit[name] for name in VIRTUAL} == VIRTUAL
    status, shown, headers = c('GET', url)
    assert status == 200 and {name: shown[name] for name in VIRTUAL} == VIRTUAL
    assert [line['twice'] for line in shown['children']['lines']] == ['2.00', '4.00', '6.00']
    status, changed, _ = c('PATCH', url, {'hours': '4'}, headers={b'if-match': headers[b'etag']})
    assert status == 200 and (changed['double'], changed['charged'], changed['hours_plus']) == ('40.00', '40.00', '5.00')
    status, page, _ = c('GET', f'{url}/lines/lines?limit=2&offset=1')
    assert status == 200 and [line['twice'] for line in page['items']] == ['4.00', '6.00'] and page['total'] == 3
    # A change on the linked record shows on the next read, and does not change the record's revision.
    etag = c('GET', url)[2][b'etag']
    patch(c, f"/api/terms/{terms['id']}", {'title': 'Platinum', 'limit': '900'})
    _, after, again = c('GET', url)
    assert (after['title_copy'], after['limit_copy']) == ('Platinum', '900.00') and again[b'etag'] == etag
    # Virtual results follow field read checks: charged reads rate and limit_copy a query output the editor cannot read.
    shown = client(app, 'editor')('GET', url)[1]
    assert {name for name in VIRTUAL if name in shown} == {'double', 'title_copy', 'hours_plus'} and 'rate' not in shown


def test_money_measures_name_the_currency_they_are_in(records):
    app, c = records
    riyadh = c('POST', '/api/customer', {'title': 'Riyadh Co', 'currency_code': 'SAR'})[1]
    dubai = c('POST', '/api/customer', {'title': 'Dubai Co', 'currency_code': 'AED'})[1]
    for customer, code, value in ((riyadh, 'SAR', '100.00'), (riyadh, 'SAR', '50.00'), (dubai, 'USD', '10.00')):
        assert c('POST', '/api/contract', {'customer': customer['id'], 'currency_code': code, 'value': value, 'fee': '1.00'})[0] == 201
    body = c('GET', f"/api/customer/{riyadh['id']}/measures")[1]
    assert body['measures'] == {'contracts': 2, 'contract_value': '150.00', 'fees': '2.00'}
    # A count has no currency; a sum is in the record's currency (SAR), not the default.
    assert body['currencies'] == {'contract_value': 'SAR', 'fees': 'SAR'}
    assert c('GET', f"/api/customer/{dubai['id']}/measures")[1]['currencies'] == {'contract_value': 'AED', 'fees': 'USD'}
    # Across rows, a code is named only when all rows share it: fees are in SAR and USD.
    assert 'currencies' not in c('GET', '/api/contract/measures')[1]
    filtered = c('GET', '/api/contract/measures?filters=' + '{"currency_code":"SAR"}')[1]
    assert filtered['currencies'] == {'total_fees': 'SAR', 'total_value': 'SAR'}
    aggregate = c('GET', '/api/contract/aggregate?measures=count,total_fees&filters=' + '{"customer":"' + str(riyadh['id']) + '"}')[1]
    assert aggregate['items'] == [{'count': 2, 'total_fees': '2.00'}] and aggregate['currencies'] == {'total_fees': 'SAR'}


def test_a_currency_the_caller_cannot_read_is_left_out_of_measures(records):
    app, c = records
    c('POST', '/api/wallet', {})
    assert c('GET', '/api/wallet/measures')[1]['currencies'] == {'balances': 'SAR'}
    assert 'currencies' not in client(app, 'editor')('GET', '/api/wallet/measures')[1]

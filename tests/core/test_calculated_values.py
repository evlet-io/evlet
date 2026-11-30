"""Calculated values over HTTP: hidden intermediates, virtual results, read checks on formulas and money measures."""

import json
from pathlib import Path

import pytest

from evlet import (Child, Count, Currency, Decimal, Link, Model, Percent, Query, Ref, Registry, Rule, Select, Sum, Table,
                   Text, User, depends)
from evlet.calc import D, Document, F, parent
from support import ROOT, client
from support_core import ALL, patch, schema_of, start

FIXTURE = ROOT / 'frontend/src/evlet/tests/intermediate-fixture.json'
WRITE = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update'))}


# Hidden intermediates

class Item(Child):
    qty = Decimal(scale=2, default='1')
    price = Decimal(scale=2, default='0')
    code = Text(compute=parent.code, max_length=3, column=False)
    net = Currency(currency='code', compute=F('qty') * F('price'))
    # Read by the formulas below, never shown: the tax before the bill rounds it once.
    tax_exact = Decimal(scale=None, stored=False, hidden=True, compute=F('net') * D('0.05'))
    gross = Decimal(scale=2, compute=F('net') + F('tax_exact'))
    note = Text(default='')


class Bill(Model):
    permissions = {**ALL, 'viewer': Rule(('read',), read_fields=('title', 'code', 'tax_total'))}
    title = Text(default='Bill')
    code = Text(max_length=3, default='KWD', column=False)
    items = Table(Item)
    tax_total = Currency(currency='code', compute=items.sum('tax_exact'))
    net_total = Currency(currency='code', compute=items.sum('net'))


BILLS = Registry(Bill)


def browser_fixture(app):
    """What the browser test replays: the bill and item schema entries an admin gets."""
    models = client(app)('GET', '/api/schema')[1]['models']
    keep = ('name', 'label', 'plural', 'title_field', 'list_fields', 'fields', 'children', 'calculation')
    fields = ('name', 'type', 'label', 'required', 'read_only', 'compute', 'default_kind', 'default', 'scale', 'currency_source', 'column', 'hidden')
    return {'models': [{key: [{name: field[name] for name in fields if name in field} for field in model[key]] if key == 'fields' else model[key]
                        for key in keep if key in model} for model in models]}


@pytest.fixture
def bills(make_app):
    app = make_app(BILLS, users=('viewer',))
    return app, client(app)


def test_the_browser_fixture_matches_the_schema(bills):
    assert json.loads(FIXTURE.read_text()) == json.loads(json.dumps(browser_fixture(bills[0]))), \
        'Regenerate it: .venv/bin/python tests/core/test_calculated_values.py'


def test_hidden_intermediates_ship_in_the_plan_and_stay_out_of_records(bills):
    _, admin = bills
    entry = schema_of(admin, 'bill')
    calculation = entry['calculation']
    # Everything runs locally, and the plan carries the intermediate's formula without naming it as a result.
    assert set(calculation['capabilities'].values()) == {'local_universal'} and 'plan' in calculation
    assert 'items[*].tax_exact' not in calculation['capabilities']
    assert {'items[*].gross', 'tax_total', 'items[*].net'} <= set(calculation['capabilities'])
    item_entry = next(value for value in calculation['plan']['tables'].values() if value['path'] == ['items'])
    assert 'tax_exact' in item_entry['fields']
    snapshot = Document(calculation['plan'], {'children': {'items': [{'qty': '2', 'price': '10'}]}}).snapshot()
    assert snapshot['tax_total'] == '1.00' and snapshot['children']['items'][0]['gross'] == '21.00'
    assert 'tax_exact' not in {field['name'] for field in schema_of(admin, entry['children'][0]['model'])['fields']}
    status, created, _ = admin('POST', '/api/bill', {'children': {'items': [{'_key': 'a', 'qty': '2', 'price': '10'}]}})
    assert status == 201, created
    row = created['children']['items'][0]
    assert 'tax_exact' not in row and row['gross'] == '21.00' and created['tax_total'] == '1.00'
    assert 'tax_exact' not in json.dumps(admin('GET', f"/api/bill/{created['id']}")[1])
    # column=False is display metadata only: the code is kept out of the list, still stored and still the currency.
    fields = {field['name']: field for field in entry['fields']}
    assert fields['code']['column'] is False and 'column' not in fields['title'] and 'code' not in entry['list_fields']
    assert fields['net_total']['currency_source'] == {'field': 'code'} and fields['code']['hidden'] is False
    assert created['code'] == 'KWD' and row['code'] == 'KWD' and created['net_total'] == '20.00'
    with pytest.raises(ValueError, match='column must be True or False'):
        Text(column='no')


def test_writing_a_hidden_intermediate_or_a_formula_reading_it_is_refused(bills):
    _, admin = bills
    created = admin('POST', '/api/bill', {'children': {'items': [{'_key': 'a', 'qty': '2', 'price': '10'}]}})[1]
    row_id = created['children']['items'][0]['id']
    status, body, _ = admin('POST', '/api/bill', {'children': {'items': [{'_key': 'a', 'qty': '2', 'tax_exact': '1'}]}})
    assert status == 422 and body['fields'] == {'items.tax_exact': 'COMPUTED_FIELD_WRITE: this value is calculated'}
    status, body, _ = admin('POST', '/api/bill', {'tax_total': '1', 'children': {'items': []}})
    assert status == 422 and body['fields'] == {'tax_total': 'COMPUTED_FIELD_WRITE: this value is calculated'}
    status, body, _ = admin('POST', '/api/_draft/bill', {'id': created['id'], 'values': {
        'children': {'items': {'update': [{'id': row_id, 'tax_exact': '3'}]}}}})
    assert status == 422 and body['fields'] == {'items.tax_exact': 'COMPUTED_FIELD_WRITE: this value is calculated'}
    # A preview shows the formulas that read it, never the intermediate itself.
    status, body, _ = admin('POST', '/api/_draft/bill', {'id': created['id'], 'values': {
        'children': {'items': {'update': [{'id': row_id, 'qty': '3'}]}}}})
    assert status == 200 and body['values']['tax_total'] == '1.50' and body['values']['children']['items'][0]['gross'] == '31.50'
    assert 'tax_exact' not in json.dumps(body)


def test_a_role_that_cannot_read_every_result_gets_no_plan(bills):
    app, _ = bills
    calculation = schema_of(client(app, 'viewer'), 'bill')['calculation']
    assert 'plan' not in calculation and 'tax_exact' not in json.dumps(calculation)


# Read checks on string formulas

def chained(length=12):
    """String formulas that read other formulas: f1 reads f0 and an input, f2 reads f1 and f0, and so on."""
    namespace = {'permissions': WRITE, 'a': Decimal(scale=2, default='1'), 'b': Decimal(scale=2, default='2'),
                 'f0': Decimal(scale=2, compute='a + b')}
    for index in range(1, length):
        namespace[f'f{index}'] = Decimal(scale=2, compute=f'f{index - 1} + a - f{max(index - 2, 0)} + b')
    return type('Chain', (Model,), namespace)


class Costed(Model):
    permissions = {**WRITE, 'editor': Rule(('read', 'create', 'update'), read_fields=('qty', 'total'))}
    qty = Decimal(scale=2, default='2')
    cost = Decimal(scale=2, default='5')
    unit = Decimal(scale=2, compute='cost * 2')
    total = Decimal(scale=2, compute='unit * qty')


class Quote(Model):
    permissions = WRITE
    price = Currency(default='200.00')
    discount = Percent(default='12.50')
    saved = Currency(compute='price * discount / 100')
    share = Percent(compute='discount * 2')

    class Line(Child):
        rate = Percent(default='5')
    lines = Table(Line)
    rates = Decimal(scale=2, compute='sum(lines.rate)')


class OldFormula(Model):
    permissions = WRITE
    qty = Decimal(scale=3, default='1')
    rate = Currency(default='0')
    total = Currency(compute='qty * rate')


class NewFormula(Model):
    permissions = WRITE
    qty = Decimal(scale=3, default='1')
    rate = Currency(default='0')
    total = Currency(compute=F('qty') * F('rate'))


Chain = chained()
CHAINS = Registry(Chain)
FORMULAS = Registry(Costed, Quote, OldFormula, NewFormula)


@pytest.fixture
def formulas(make_app):
    app = make_app(FORMULAS, users=('editor',))
    return app, client(app)


def test_read_checks_walk_each_chained_formula_once(make_app):
    app = make_app(CHAINS)
    c = client(app)
    status, record, _ = c('POST', '/api/chain', {'a': '3'})
    assert status == 201 and record['f11'] is not None
    assert c('GET', f"/api/chain/{record['id']}")[0] == 200 and c('GET', '/api/schema')[0] == 200
    policy = app.business.policy
    # One walk per declared field for the admin role, whatever reads what (it once doubled with each formula).
    assert policy._derivation_walks <= len(Chain.__declared_fields__)
    # Trusted code is answered separately from callers: one more walk per field, then all cached.
    policy.fields(User(1, 'admin', 'admin'), Chain)
    walks = policy._derivation_walks
    assert walks <= 2 * len(Chain.__declared_fields__)
    for _ in range(3):
        policy.fields(User(1, 'admin', 'admin'), Chain)
        c('GET', f"/api/chain/{record['id']}")
    assert policy._derivation_walks == walks


def test_a_formula_over_an_unreadable_formula_stays_unreadable(formulas):
    app, c = formulas
    record = c('POST', '/api/costed', {})[1]
    shown = client(app, 'editor')('GET', f"/api/costed/{record['id']}")[1]
    # total reads unit, which reads cost: the editor cannot read cost, so neither formula is shown.
    assert 'total' not in shown and 'unit' not in shown and shown['qty'] == '2.00'


def test_percent_fields_are_exact_numbers_in_string_formulas(formulas):
    _, c = formulas
    status, record, _ = c('POST', '/api/quote', {'children': {'lines': [{'rate': '2.25'}, {'rate': '1.10'}]}})
    assert status == 201, record
    assert (record['saved'], record['share'], record['rates']) == ('25.00', '25.00', '3.35')


def test_arithmetic_on_a_text_field_names_it():
    labelled = type('Labelled', (Model,), {'permissions': WRITE, 'label': Text(default=''),
                                           'doubled': Decimal(scale=2, compute='label * 2')})
    with pytest.raises(ValueError) as caught:
        Registry(labelled)
    message = str(caught.value)
    assert 'Labelled.doubled (compute)' in message and 'label is a text field' in message and 'percent' in message


def test_string_formulas_round_half_even_and_finite_expressions_half_up(formulas):
    app, c = formulas
    totals = [c('POST', f'/api/{model}', {'qty': '1.005', 'rate': '1'})[1]['total'] for model in ('oldformula', 'newformula')]
    assert totals == ['1.00', '1.01']
    assert Document(app.registry.plans[NewFormula], {'qty': '1.005', 'rate': '1'}).snapshot()['total'] == '1.01'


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
    limit_copy = Currency(compute='terms.limit', stored=False)
    double = Currency(compute='hours * 10', stored=False)
    charged = Currency(compute='hours * rate', stored=False)
    title_copy = Text(fetch='terms_link.title', stored=False)

    @depends('hours')
    def plus(self):
        return self.hours + 1
    hours_plus = Decimal(scale=2, query=plus, stored=False)

    class Line(Child):
        qty = Decimal(scale=2, default='1')
        twice = Decimal(scale=2, compute='qty * 2', stored=False)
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


if __name__ == '__main__':
    import tempfile
    app = start(Path(tempfile.mkdtemp()), registry=BILLS)
    FIXTURE.write_text(json.dumps(browser_fixture(app), indent=1, sort_keys=True) + '\n')

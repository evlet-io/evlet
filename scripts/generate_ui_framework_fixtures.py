"""Record real authenticated ASGI responses for the browser UI framework tests.

Writes frontend/src/evlet/tests/api-fixture.json and screens-fixture.json. The API client, record
store and screen tests replay these responses through a fetch stub, so they consume the shapes the
backend really sends. tests/web/test_recorded_contracts.py records them again and compares.
Run from the repository root: .venv/bin/python -m scripts.generate_ui_framework_fixtures
"""

import asyncio
import base64
from datetime import timedelta
import json
from pathlib import Path
from urllib.parse import quote
from tempfile import TemporaryDirectory

from evlet import (Application, Database, LocalAuth, Registry, Model, Child, Table, Decimal, Currency, Integer, Text,
                   Date, Link, Rule, ValidationError, Select, action, Email, LongText, Attachments, Boolean, Count,
                   MultiSelect, Naming, Percent, AnyLink, Related, Sequence, Series, State, Sum, AppSettings, UserPreferences, Prompt, Outcome,
                   Report, Column, Chart, Count, Html, Main, Ref, Section, TableSection, release, state, validate)
from evlet.calc import D, F
from evlet.identity import sequential_ids
from evlet.audit import fixed_times

PASSWORD = 'a sufficiently long fixture password'
FULL = Rule(('read', 'create', 'update', 'delete'))
ALL = {'admin': FULL, 'editor': FULL, 'viewer': Rule(('read',))}
OUTPUT = Path(__file__).resolve().parent.parent / 'frontend/src/evlet/tests/api-fixture.json'
SCREENS = OUTPUT.with_name('screens-fixture.json')


def derive_total(document):
    """derive() of a document with lines: each line's amount, then their sum."""
    for line in document.lines:
        line.amount = (line.qty or 0) * (line.rate or 0)
    document.total = sum(line.amount for line in document.lines)


class Customer(Model):
    permissions = ALL
    title = Text(default='customer', label='Customer name')
    rate = Currency(default=0)
    credit_days = Integer(default=30)


class Product(Model):
    permissions = ALL
    title = Text(default='product')
    price = Currency(default=0)


class Part(Child):
    hours = Decimal(default=0, minimum='0')


class Line(Child):
    product = Link(Product)
    qty = Decimal(default=1, minimum='0')
    rate = Currency(fetch='product.price')
    amount = Currency(derived=True)
    parts = Table(Part, max_rows=9)

    @validate
    def check_qty(self):
        if self.qty == 13:
            raise ValidationError({'qty': 'Thirteen is not allowed'})


class Order(Model):
    permissions = ALL
    title = Text(default='order')
    customer = Link(Customer)
    stage = Select(('open', 'won', 'lost'), default='open')
    issued = Date()
    due = Date(derived=True)
    reason = Text()
    remark = Text()
    lines = Table(Line, max_rows=1000, sums=('amount',))
    total = Currency(derived=True)
    line_count = Integer(derived=True)

    def derive(self):
        derive_total(self)
        self.line_count = len(self.lines)
        customer = self.customer and self.context.session.get(Customer, self.customer)
        self.due = self.issued + timedelta(days=customer.credit_days) if customer and self.issued else None

    @validate
    def say_why_it_was_lost(self):
        if self.stage == 'lost' and not self.reason:
            raise ValidationError({'reason': 'This field is required'})

    @action
    def close(self, note: str = ''):
        self.stage = 'won'


class Contact(Model):
    """For the screens: field permissions per role, an action, attachments."""
    permissions = {'admin': FULL, 'editor': FULL, 'viewer': Rule(('read',), read_fields=('title', 'email'))}
    title = Text(required=True, label='Full name')
    email = Email()
    phone = Text()
    notes = LongText()

    class Meta:
        list_fields = ('title', 'email', 'phone')

    @action(label='Mark contacted')
    def contacted(self, note: str = ''):
        self.notes = note


class LedgerEntry(Model):
    """What an invoice posts in @release: editors read it, only the invoice's hooks write it."""
    permissions = {'admin': FULL, 'editor': Rule(('read',)), 'viewer': Rule(())}
    customer = Link(Customer)
    debit = Currency(default=0)
    credit = Currency(default=0)
    memo = Text(default='')
    source = AnyLink(index=True)
    reversal = Boolean(default=False)

    class Meta:
        plural = 'Ledger entries'


class InvoiceLine(Child):
    item = Text(default='')
    qty = Decimal(default=1, minimum='0')
    rate = Currency(default=0)
    amount = Currency(derived=True)


class InvoiceMeta:
    board = 'docstate'
    measures = {'outstanding': Sum('outstanding', where=F('docstate') == 'issued'), 'count': Count(),
                'payments': Count('payment', link='invoice'), 'paid': Sum('amount', model='payment', link='invoice')}
    key_fields = ('customer', 'total', 'due_on')
    relations = (Related('payment', 'invoice', label='Payments', limit=5, order=('-paid_on',)),)
    attachments = Attachments(max_files=5, max_size=262144)
    title_field = 'number'
    list_fields = ('id', 'number', 'customer', 'posting_date', 'docstate', 'total', 'outstanding')
    search_fields = ('number',)
    # The fields and the lines in the main zone; a Table no block names would be a closed row of more information.
    layout = (Main(('number', 'customer', 'posting_date', 'due_on', 'docstate')), Main('lines'), ('Amounts', ('total', 'outstanding', 'remarks')))


class Invoice(Model):
    """A transaction document: a State with rules (void and reopen take a remark), a Sequence, release postings, measures and meaning."""
    Meta = InvoiceMeta
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')),
                   'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}
    number = Sequence('INV-{year}-{n:05}', assign_on='issued', date='posting_date')
    customer = Link(Customer, required=True)
    posting_date = Date(required=True)
    due_on = Date()
    docstate = State(
        State.Step('draft', 'Draft'),
        State.Step('issued', 'Issued', color='green', lock=True, release=True),
        State.Step('paid', 'Paid', color='teal', lock=True, final=True),
        State.Step('void', 'Void', color='rose', lock=True, final=True),
        rules=(
            State.Move('draft', 'issued', 'Issue', key='issue', primary=True, when=F('total') > D('0')),
            State.Move('issued', 'paid', 'Mark paid', key='mark_paid', by=('admin',)),
            State.Move('issued', 'draft', 'Reopen', key='reopen', by=('admin',), remark='required'),
            State.Move('issued', 'void', 'Void', key='void', remark=State.Remark('required', label='Reason')),
        ), show='bar')
    lines = Table(InvoiceLine, max_rows=1000, sums=('amount',))
    total = Currency(derived=True)
    outstanding = Currency(default=0)
    remarks = Text(default='', versioned=False)

    def derive(self):
        derive_total(self)

    @action(label='Record payment', inputs={'amount': Currency(required=True), 'paid_on': Date(required=True)},
            available_when=F('docstate') == 'issued')
    def record_payment(self, amount, paid_on):
        self.remarks = f'Paid {amount} on {paid_on.isoformat()}'

    @state('issued')
    def open_balance(self):
        self.outstanding = self.total

    def ledger_rows(self):
        rows = [{'customer': self.customer, 'debit': line.amount, 'memo': line.item} for line in self.lines]
        return [{**row, 'source': ('invoice', self.id)} for row in [*rows, {'customer': self.customer, 'credit': self.total, 'memo': 'Sales'}]]

    @release
    def post_ledger(self):
        for row in self.ledger_rows():
            self.context.session.create(LedgerEntry, **row)

    @release.exit
    def reverse_ledger(self):
        for row in self.ledger_rows():
            self.context.session.create(LedgerEntry, **{**row, 'debit': row.get('credit', 0), 'credit': row.get('debit', 0), 'reversal': True})


class Payment(Model):
    permissions = ALL
    invoice = Link(Invoice, required=True)
    amount = Currency(default=0)
    paid_on = Date()


def http(app, method, path, data=None, cookie='', csrf='', headers=None):
    async def run():
        route, _, query = path.partition('?')
        events = [{'type': 'http.request', 'body': json.dumps({} if data is None else data).encode()}]
        sent = []

        async def receive():
            return events.pop(0) if events else {'type': 'http.disconnect'}

        async def send(event):
            sent.append(event)
        request_headers = {b'host': b'127.0.0.1:8000', b'content-type': b'application/json', b'x-evlet-request': b'1',
                           b'cookie': cookie.encode(), b'x-csrf-token': csrf.encode(), **(headers or {})}
        await app({'type': 'http', 'method': method, 'path': route, 'query_string': query.encode(),
                   'headers': list(request_headers.items()), 'client': ('127.0.0.1', 1234)}, receive, send)
        response_headers, content = dict(sent[0]['headers']), sent[1]['body']
        payload = json.loads(content) if content and response_headers.get(b'content-type', b'').startswith(b'application/json') else None
        return sent[0]['status'], payload, response_headers
    return asyncio.run(run())


def record_api(folder):
    database = Database(folder / 'fixture.sqlite3', Registry(Customer, Product, Order))
    app = Application(database, auth=LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True))
    app.initialize()
    assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    out = {}

    def keep(name, response):
        status, payload, headers = response
        if isinstance(payload, dict) and isinstance(payload.get('csrf'), str):
            payload['csrf'] = 'fixture-csrf-token'  # The real token is random; tests only check that it is echoed.
        out[name] = {'status': status, 'body': payload, 'etag': headers.get(b'etag', b'').decode() or None}
        return payload

    keep('session_anonymous', http(app, 'GET', '/api/auth/session'))
    keep('login_failed', http(app, 'POST', '/api/auth/login', {'username': 'admin', 'password': 'not the password'}))
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})
    cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
    keep('login', (status, data, {}))

    def c(method, path, body=None, **kwargs):
        return http(app, method, path, body, cookie=cookie, csrf=csrf, **kwargs)

    keep('session', c('GET', '/api/auth/session'))
    keep('unauthenticated', http(app, 'GET', '/api/schema'))
    keep('schema', c('GET', '/api/schema'))
    customer = keep('customer', c('POST', '/api/customer', {'title': 'Al Sahra Trading', 'rate': '12.50', 'credit_days': 45}))
    product = keep('product', c('POST', '/api/product', {'title': 'Support hours', 'price': '250.00'}))
    lines = [{'_key': f'l{index}', 'product': product['id'], 'qty': '1', 'rate': '2.50'} for index in range(120)]
    lines[0]['children'] = {'parts': [{'_key': 'p0', 'hours': '1.5'}, {'_key': 'p1', 'hours': '2'}]}
    created = keep('create', c('POST', '/api/order', {'title': 'Big order', 'customer': customer['id'], 'issued': '2026-11-01',
                                                      'children': {'lines': lines}}))
    url = f"/api/order/{created['id']}"
    keep('detail', c('GET', url))
    keep('lines_page', c('GET', f'{url}/lines/lines?limit=100&offset=100'))
    first = created['children']['lines'][0]['id']
    keep('nested_lines_page', c('GET', f'{url}/lines/lines/{first}/parts?limit=5'))
    keep('list', c('GET', '/api/order?limit=20&offset=0'))
    etag = c('GET', url)[2][b'etag']
    keep('missing_if_match', c('PATCH', url, {'title': 'x'}))
    keep('stale_if_match', c('PATCH', url, {'title': 'x'}, headers={b'if-match': b'"stale"'}))
    ids = created['_row_ids']
    change = {'title': 'Renamed', 'children': {'lines': {'create': [{'_key': 'n1', 'qty': '2', 'rate': '1'}],
                                                         'update': [{'id': ids['l1'], 'qty': '3'}], 'delete': [ids['l2']]}}}
    keep('update', c('PATCH', url, change, headers={b'if-match': etag}))
    keep('lines_page_after_update', c('GET', f'{url}/lines/lines?limit=100&offset=100'))
    etag = c('GET', url)[2][b'etag']
    keep('validation', c('PATCH', url, {'children': {'lines': {'update': [{'id': ids['l3'], 'qty': '13'}]}}}, headers={b'if-match': etag}))
    keep('draft', c('POST', '/api/_draft/order', {'id': created['id'], 'values': {'title': 'Draft', 'stage': 'lost'}, 'revision': 3}))
    keep('action', c('POST', f'{url}/actions/close', {'note': 'done'}, headers={b'if-match': etag}))
    keep('not_found', c('GET', '/api/order/000000000yghz'))
    keep('logout', c('POST', '/api/auth/logout'))
    documents(out, folder)
    database.close()
    return out


def documents(out, folder):
    """Responses of the document routes, recorded as an editor: a move refused by its condition, a move,
    an action, a void move with its remark, an admin's reopen, per-record and model measures, related records,
    line pages and details carrying _moves, _actions and _activity, with the schema's state, key_fields,
    relations and activity, and the activity itself: engine and user entries, follow ups, and a viewer's partial view."""
    database = Database(folder / 'documents.sqlite3', Registry(Customer, LedgerEntry, Invoice, Payment))
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth)
    app.initialize()
    assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    auth.create_user(username='sara', password=PASSWORD, role='editor')
    auth.create_user(username='omar', password=PASSWORD, role='viewer')

    def keep(name, response):
        status, payload, headers = response
        if isinstance(payload, dict) and isinstance(payload.get('csrf'), str):
            payload['csrf'] = 'fixture-csrf-token'
        out[name] = {'status': status, 'body': payload, 'etag': headers.get(b'etag', b'').decode() or None}
        return payload

    def login(username):
        status, data, headers = http(app, 'POST', '/api/auth/login', {'username': username, 'password': PASSWORD})
        assert status == 200, data
        cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
        return lambda method, path, body=None, **kwargs: http(app, method, path, body, cookie=cookie, csrf=csrf, **kwargs)

    admin, editor, viewer = login('admin'), login('sara'), login('omar')

    def write(method, record, route='', body=None):
        # Every write on a saved document sends the ETag of its last read.
        return editor(method, record + route, body, headers={b'if-match': editor('GET', record)[2][b'etag']})

    customer = admin('POST', '/api/customer', {'title': 'Al Sahra Trading', 'credit_days': 30})[1]['id']
    keep('invoice_session', editor('GET', '/api/auth/session'))
    keep('invoice_schema', editor('GET', '/api/schema'))
    lines = [{'_key': 'a', 'item': 'Support hours', 'qty': '10', 'rate': '250.00'}, {'_key': 'b', 'item': 'Licence', 'qty': '2', 'rate': '90.00'}]

    def invoice(**values):
        status, body, _ = editor('POST', '/api/invoice', {'customer': customer, 'posting_date': '2026-11-01', 'due_on': '2026-12-01', **values})
        assert status == 201, body
        return f"/api/invoice/{body['id']}"

    # An issued invoice that is voided: the void move takes a required remark (labelled Reason).
    voided = invoice(children={'lines': lines})
    assert write('POST', voided, '/moves/issue', {})[0] == 200
    keep('invoice_void_before', editor('GET', voided))
    keep('invoice_void_reason_missing', write('POST', voided, '/moves/void', {'remark': ''}))
    keep('invoice_void', write('POST', voided, '/moves/void', {'remark': 'Customer cancelled the order'}))
    # One that stays issued, so the list holds an invoice in each of draft, issued and void.
    issued = invoice(children={'lines': lines})
    assert write('POST', issued, '/moves/issue', {})[0] == 200
    keep('invoice_locked', editor('GET', issued))
    # A draft refused while it has no lines, then given lines: the list holds one invoice per state.
    url = invoice()
    keep('invoice_draft_blocked', editor('GET', url))
    keep('invoice_move_refused', write('POST', url, '/moves/issue', {}))
    assert write('PATCH', url, '', {'children': {'lines': {'create': lines}}})[0] == 200
    keep('invoice_draft', editor('GET', url))
    keep('invoices', editor('GET', '/api/invoice?limit=50&offset=0'))
    keep('invoice_measures', editor('GET', '/api/invoice/measures'))
    keep('invoice_measures_issued', editor('GET', '/api/invoice/measures?filters=' + quote(json.dumps({'docstate': 'issued'}))))
    keep('invoice_aggregate_by_status', editor('GET', '/api/invoice/aggregate?measures=n:count&group_by=docstate'))
    keep('invoice_list_tabs', editor('GET', '/api/invoice/list_tabs'))
    keep('invoice_attachment_upload', editor('POST', f'{url}/attachments', {'name': 'signed-copy.pdf', 'content': 'JVBERi0='}))
    keep('invoice_attachments', editor('GET', f'{url}/attachments'))
    # The draft's activity so far: created, its lines added, the file.
    keep('invoice_draft_activity', editor('GET', f'{url}/activity?limit=50'))
    # The draft is issued and paid in part.
    keep('invoice_issued', write('POST', url, '/moves/issue', {}))
    keep('invoice_issued_detail', editor('GET', url))
    # Record payment has inputs: sent without them, it answers its prompt; the prompt's submit runs it.
    opened = keep('invoice_action_prompt', write('POST', url, '/actions/record_payment', {}))
    ticket = opened['_outcome']['prompt']['ticket']
    opened['_outcome']['prompt']['ticket'] = 'fixture-payment-ticket'
    keep('invoice_action_submit', editor('POST', f'/api/_prompts/{ticket}/submit', {'values': {'amount': '500.00', 'paid_on': '2026-11-10'}}))
    keep('invoice_action', editor('GET', url))
    payment = admin('POST', '/api/payment', {'invoice': int(url.rsplit('/', 1)[1]), 'amount': '500.00', 'paid_on': '2026-11-10'})[1]
    keep('invoice_payment', editor('GET', f"/api/payment/{payment['id']}"))
    keep('invoice_customer', editor('GET', f'/api/customer/{customer}'))
    keep('invoice_lines_page', editor('GET', f'{url}/lines/lines?limit=1&offset=1'))
    keep('invoice_record_measures', editor('GET', f'{url}/measures'))
    keep('invoice_related_payments', editor('GET', f'{url}/related/payment.invoice?limit=5&offset=0'))
    # Files of a locked record cannot change.
    keep('invoice_attachment_locked', editor('POST', f'{url}/attachments', {'name': 'receipt.pdf', 'content': 'JVBERi0='}))
    # People add to the activity of the locked invoice: a note, a follow up that is done, one that stays open.
    keep('invoice_activity_note', editor('POST', f'{url}/activity', {'kind': 'note', 'text': 'Customer asked for a copy by email'}))
    # Sara is account 2, after admin (the built-in Administrator).
    called = keep('invoice_activity_follow_up', editor('POST', f'{url}/activity', {'kind': 'follow_up', 'text': 'Call about the balance',
                                                                                'due': '2026-11-15', 'assignee': 2}))
    keep('invoice_activity_follow_up_done', editor('POST', f'{url}/activity', {'kind': 'follow_up_done', 'follow_up': called['id'],
                                                                             'text': 'Balance due by the end of the month'}))
    editor('POST', f'{url}/activity', {'kind': 'follow_up', 'text': 'Send the statement', 'due': '2026-11-30'})
    # A scheduled job logs a reminder: an entry without a signed in user (actor null).
    from evlet import activity
    from evlet.auth import User
    with app.business.context(User(0, 'schedule', 'admin')) as context:
        activity.post(context, Invoice, int(url.rsplit('/', 1)[1]), 'message', text='Payment reminder logged', subject='Balance due')
    keep('invoice_activity', editor('GET', f'{url}/activity?limit=50'))
    # The viewer cannot read ledger entries, so the posting entry is a partial `changed` entry for it.
    keep('invoice_viewer_session', viewer('GET', '/api/auth/session'))
    keep('invoice_viewer_schema', viewer('GET', '/api/schema'))
    keep('invoice_viewer_detail', viewer('GET', url))
    keep('invoice_viewer_activity', viewer('GET', f'{url}/activity?limit=50'))
    keep('invoice_viewer_note_refused', viewer('POST', f'{url}/activity', {'kind': 'note', 'text': 'Seen'}))
    # An admin reopens an issued invoice (a remark is required), which reverses its postings; the editor's
    # reopen is listed but blocked by role.
    def admin_write(method, record, route='', body=None):
        return admin(method, record + route, body, headers={b'if-match': admin('GET', record)[2][b'etag']})
    reopened = invoice(children={'lines': lines})
    assert write('POST', reopened, '/moves/issue', {})[0] == 200
    keep('invoice_reopen_before', admin('GET', reopened))
    keep('invoice_reopen_editor', editor('GET', reopened))
    keep('invoice_reopen_remark_missing', admin_write('POST', reopened, '/moves/reopen', {}))
    keep('invoice_reopen', admin_write('POST', reopened, '/moves/reopen', {'remark': 'Wrong customer'}))
    keep('invoice_admin_session', admin('GET', '/api/auth/session'))
    database.close()


class SalesSettings(AppSettings):
    editors = ('editor',)
    sections = {'Orders': ('terms', 'vat', 'lock'), 'Work week': ('days',)}
    terms = Integer(default=30, minimum=0, label='Default payment terms', suffix='days')
    vat = Decimal(scale=2, default='5', label='Default VAT rate', suffix='%')
    lock = Boolean(default=True, label='Lock orders once they are sent')
    days = MultiSelect(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'], default=['mon', 'tue', 'wed', 'thu', 'fri'], label='Working days')


class SalesPreferences(UserPreferences):
    print_format = Select(['standard', 'tax', 'simple'], default='standard', label='My default print format')
    cc_me = Boolean(default=False, label='Copy me on orders I send')


def settings_shape(payload):
    """Sessions carry random ids and times; the fixture keeps one fixed session."""
    payload['security']['sessions'] = [{'id': '0' * 16, 'current': True, 'started': 1793534400, 'expires': 1793563200, 'agent': 'Browser', 'realm': 'desk'}]
    return payload


class Quote(Model):
    """For the screens: a naming series names each quote when it is saved."""
    permissions = ALL
    number = Text(unique=True, max_length=40)
    customer = Link(Customer)
    issued = Date()

    class Meta:
        title_field = 'number'
        naming = Naming('number', Series('QT-{YYYY}-{#####}'), date_field='issued')


def record_screens(folder):
    """Responses the generated screens consume: first-run setup, list paging, search, sorting and
    filters, field permissions per role, and attachments."""
    database = Database(folder / 'screens.sqlite3', Registry(Customer, Product, Order, Contact, Quote))
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth, attachments=(Contact,))
    app.business.settings.register('sales', SalesSettings, SalesPreferences, (Order,))
    app.initialize()
    out = {}

    def keep(name, response):
        status, payload, headers = response
        if isinstance(payload, dict) and isinstance(payload.get('csrf'), str):
            payload['csrf'] = 'fixture-csrf-token'
        out[name] = {'status': status, 'body': payload, 'etag': headers.get(b'etag', b'').decode() or None}
        return payload

    keep('session_setup', http(app, 'GET', '/api/auth/session'))
    keep('setup', http(app, 'POST', '/api/auth/setup', {'username': 'owner', 'password': PASSWORD}))

    def login(username):
        status, data, headers = http(app, 'POST', '/api/auth/login', {'username': username, 'password': PASSWORD})
        assert status == 200, data
        cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
        return lambda method, path, body=None, **kwargs: http(app, method, path, body, cookie=cookie, csrf=csrf, **kwargs)

    admin = login('owner')
    keep('schema', admin('GET', '/api/schema'))
    names = ['Al Sahra Trading', 'Bayan Medical', 'Corniche Foods', 'Desert Rose Interiors', 'Emirates Glass', 'Falcon Logistics',
             'Gulf Pearl Hotels', 'Hamdan Engineering', 'Ibn Battuta Travel', 'Jumeirah Dental', 'Khalifa Steel', 'Lulu Packaging',
             'Marina Yachts', 'Noor Pharmacy', 'Oasis Water', 'Palm Realty', 'Qasr Events', 'Ras Al Khor Motors', 'Sahara Labs',
             'Tilal Farms', 'Umm Suqeim Bakery', 'Wadi Textiles', 'Yas Fitness', 'Zabeel Printing', 'Zayed Medical Supplies'] + [f'Trading house {number}' for number in range(26, 56)]
    for index, name in enumerate(names):
        assert admin('POST', '/api/customer', {'title': name, 'rate': f'{10 + index}.50', 'credit_days': 15 + index})[0] == 201
    keep('customers_page1', admin('GET', '/api/customer?limit=50&offset=0&order_by=title'))
    keep('customers_page2', admin('GET', '/api/customer?limit=50&offset=50&order_by=title'))
    keep('customers_by_rate_desc', admin('GET', '/api/customer?limit=50&offset=0&order_by=-rate'))
    keep('customers_search', admin('GET', '/api/customer?limit=50&offset=0&q=medical'))
    for title, stage in (('Office fit-out', 'open'), ('Annual support', 'won'), ('Warehouse racks', 'open'), ('Fleet tracking', 'lost')):
        status, body, _ = admin('POST', '/api/order', {'title': title, 'stage': stage, 'customer': 1, 'issued': '2026-10-20',
                                                       **({'reason': 'Budget moved'} if stage == 'lost' else {})})
        assert status == 201, body
    keep('orders_open', admin('GET', '/api/order?limit=20&offset=0&filters=%7B%22stage%22%3A%22open%22%7D'))
    contact = keep('contact_create', admin('POST', '/api/contact', {'title': 'Mariam Haddad', 'email': 'mariam@example.com',
                                                                   'phone': '+971 4 555 0101', 'notes': 'Prefers email.'}))
    url = f"/api/contact/{contact['id']}"
    keep('contact_detail', admin('GET', url))
    keep('attachments_empty', admin('GET', f'{url}/attachments'))
    keep('attachment_upload', admin('POST', f'{url}/attachments', {'name': 'brief.txt', 'content': 'SGVsbG8='}))
    keep('attachments', admin('GET', f'{url}/attachments'))
    # One byte over the framework maximum of 1 MiB: the record view shows why it was refused.
    keep('attachment_refused', admin('POST', f'{url}/attachments', {'name': 'scan.pdf', 'content': base64.b64encode(bytes(2**20 + 1)).decode()}))
    keep('contacts', admin('GET', '/api/contact?limit=20&offset=0'))
    quote = keep('quote_create', admin('POST', '/api/quote', {'customer': 1, 'issued': '2026-10-20'}))
    keep('quote_detail', admin('GET', f"/api/quote/{quote['id']}"))
    assert admin('PATCH', '/api/_settings/me/profile', {'full_name': 'Owner Admin', 'short_name': 'Owner', 'title': 'Managing Director'})[0] == 200
    out['settings_me'] = {'status': 200, 'body': settings_shape(admin('GET', '/api/_settings/me')[1]), 'etag': None}
    keep('settings_prefs', admin('PATCH', '/api/_settings/me/prefs', {'date': 'd MMM yyyy'}))
    keep('settings_app', admin('GET', '/api/_settings/app/sales'))
    keep('settings_app_saved', admin('PATCH', '/api/_settings/app/sales', {'values': {'terms': 45, 'days': ['mon', 'tue', 'wed', 'thu']}}))
    auth.create_user(username='viewer', password=PASSWORD, role='viewer')
    viewer = login('viewer')
    keep('viewer_settings_app', viewer('GET', '/api/_settings/app/sales'))
    keep('viewer_session', viewer('GET', '/api/auth/session'))
    keep('viewer_schema', viewer('GET', '/api/schema'))
    keep('viewer_contact_detail', viewer('GET', url))
    keep('viewer_contacts', viewer('GET', '/api/contact?limit=20&offset=0'))
    database.close()
    return out


class Stop(Child):
    place = Text(required=True)
    hours = Decimal(minimum='0', default='0')


class Account(Model):
    """A record whose action opens a prompt."""
    permissions = ALL
    title = Text(default='account', label='Account name')

    @action('Plan a visit')
    def plan_visit(self):
        return PlanVisit


class PlanVisit(Prompt):
    class Meta:
        title = 'Plan a visit'
        primary = 'Plan visit'
        layout = (Main(('account', 'visit_on', 'kind', 'rate', 'hours')), Main('stops'))
    account = Link(Account, read_only=True)
    visit_on = Date(required=True)
    kind = Select(['survey', 'install'], default='survey')
    rate = Currency()
    stops = Table(Stop, required=True)
    hours = Decimal(derived=True)

    def derive(self):
        self.hours = sum(stop.hours or 0 for stop in self.stops)

    @validate
    def an_installation_has_a_rate(self):
        if self.kind == 'install' and self.rate is None:
            raise ValidationError({'rate': 'This field is required'})

    def load(self, source):
        self.account = source.id

    def submit(self):
        return Outcome(f'Visit planned for {self.visit_on.isoformat()}', data={'hours': str(self.hours)})


def record_prompts(folder):
    """Prompts: an action that answers a prompt with its ticket, then submits of it, refused and done."""
    database = Database(folder / 'prompts.sqlite3', Registry(Account))
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth)
    app.initialize()
    out = {}

    def keep(name, response):
        status, payload, headers = response
        if isinstance(payload, dict) and isinstance(payload.get('csrf'), str):
            payload['csrf'] = 'fixture-csrf-token'
        out[name] = {'status': status, 'body': payload, 'etag': headers.get(b'etag', b'').decode() or None}
        return payload

    assert http(app, 'POST', '/api/auth/setup', {'username': 'owner', 'password': PASSWORD})[0] == 201
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': 'owner', 'password': PASSWORD})
    cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
    admin = lambda method, path, body=None, **kwargs: http(app, method, path, body, cookie=cookie, csrf=csrf, **kwargs)
    keep('prompt_session', admin('GET', '/api/auth/session'))
    keep('prompt_schema', admin('GET', '/api/schema'))
    assert admin('POST', '/api/account', {'title': 'Corniche Foods'})[0] == 201
    keep('prompt_record', admin('GET', '/api/account/0000000000001'))
    revision = {b'if-match': out['prompt_record']['etag'].encode()}
    opened = keep('prompt_open', admin('POST', '/api/account/0000000000001/actions/plan_visit', {}, headers=revision))
    # The ticket is random; the fixture names it, and the browser sends it back as given.
    ticket = opened['_outcome']['prompt']['ticket']
    opened['_outcome']['prompt']['ticket'] = 'fixture-prompt-ticket'
    keep('prompt_submit_invalid', admin('POST', f'/api/_prompts/{ticket}/submit', {'values': {
        'visit_on': None, 'kind': 'install', 'rate': None, 'children': {'stops': [{'_key': 'row-1', 'place': None, 'hours': '2.5'}]}}}))
    keep('prompt_submit', admin('POST', f'/api/_prompts/{ticket}/submit', {'values': {
        'visit_on': '2026-11-16', 'kind': 'install', 'rate': '350.00', 'children': {'stops': [{'_key': 'row-1', 'place': 'Warehouse', 'hours': '2.5'}]}}}))
    database.close()
    return out


class CustomerRates(Report):
    """A report for the report view tests: filters, a link column, a sortable total and a chart."""
    title = 'Customer rates'
    roles = ('admin', 'editor', 'viewer')
    group = 'Sales'
    model = Customer
    sortable = ('title', 'rate')
    chart = Chart('bar', x='title', y=('rate',))
    min_days = Integer(default=0, label='Credit days from')
    search = Text(default='', label='Name contains')
    columns = (Column('id', type='link', link='customer', label='Customer'), Column('title'),
               Column('credit_days', type='integer', label='Credit days'),
               Column('rate', type='currency', total=True, unit='AED', source='customer.rate'))

    def run(self):
        filters = {'credit_days__gte': self.min_days or 0}
        if self.search: filters['title__contains'] = self.search
        page = self.context.list(Customer, filters=filters, order_by=self.context.sort or ('title',), limit=self.context.limit, offset=self.context.offset)
        everything = self.context.aggregate(Customer, measures={'rate': Sum('rate')}, filters=filters)
        return {'rows': [{key: row.get(key) for key in ('id', 'title', 'credit_days', 'rate')} for row in page['rows']],
                'total': page['total'], 'totals': {'rate': everything[0]['rate'] or 0}}


class RatesByTerms(CustomerRates):
    """The same rows grouped by credit days, with each group's count and total over every row."""
    title = 'Rates by terms'
    group_by = 'credit_days'
    sortable = ('rate',)
    chart = None
    columns = (Column('credit_days', type='integer', label='Credit days'), Column('id', type='link', link='customer', label='Customer'),
               Column('rate', type='currency', total=True, unit='AED', source='customer.rate'))

    def run(self):
        filters = {'credit_days__gte': self.min_days or 0}
        page = self.context.list(Customer, filters=filters, order_by=self.context.sort, limit=self.context.limit, offset=self.context.offset)
        groups = self.context.aggregate(Customer, measures={'n': Count(), 'rate': Sum('rate')}, group_by=('credit_days',), filters=filters)
        return {'rows': [{key: row.get(key) for key in ('credit_days', 'id', 'rate')} for row in page['rows']], 'total': page['total'],
                'groups': [{'value': group['credit_days'], 'count': group['n'], 'totals': {'rate': group['rate']}} for group in groups]}


def record_reports(folder):
    """Reports: the schema that lists one, a filter check, a run, a sorted run and a run with an unfinished filter."""
    database = Database(folder / 'reports.sqlite3', Registry(Customer))
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth, reports=(CustomerRates, RatesByTerms))
    app.initialize()
    out = {}

    def keep(name, response):
        status, payload, headers = response
        if isinstance(payload, dict) and isinstance(payload.get('csrf'), str):
            payload['csrf'] = 'fixture-csrf-token'
        out[name] = {'status': status, 'body': payload, 'etag': headers.get(b'etag', b'').decode() or None}
        return payload

    assert http(app, 'POST', '/api/auth/setup', {'username': 'owner', 'password': PASSWORD})[0] == 201
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': 'owner', 'password': PASSWORD})
    cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
    admin = lambda method, path, body=None, **kwargs: http(app, method, path, body, cookie=cookie, csrf=csrf, **kwargs)
    for title, rate, days in (('Corniche Foods', '1250.00', 30), ('Al Noor Trading', '480.50', 45), ('Blue Dune Interiors', '2100.00', 15),
                              ('Oasis Water', '310.00', 30)):
        assert admin('POST', '/api/customer', {'title': title, 'rate': rate, 'credit_days': days})[0] == 201
    keep('report_session', admin('GET', '/api/auth/session'))
    keep('report_schema', admin('GET', '/api/schema'))
    keep('report_evaluate', admin('POST', '/api/_reports/CustomerRates/evaluate', {'filters': {'min_days': 20, 'search': ''}, 'revision': 1}))
    keep('report_evaluate_invalid', admin('POST', '/api/_reports/CustomerRates/evaluate', {'filters': {'min_days': 'many', 'search': ''}, 'revision': 1}))
    keep('report_run', admin('POST', '/api/_reports/CustomerRates', {'filters': {'min_days': 20, 'search': ''}, 'limit': 50, 'offset': 0, 'sort': None, 'revision': 1}))
    keep('report_run_sorted', admin('POST', '/api/_reports/CustomerRates', {'filters': {'min_days': 20, 'search': ''}, 'limit': 50, 'offset': 0, 'sort': '-rate', 'revision': 2}))
    keep('report_grouped_run', admin('POST', '/api/_reports/RatesByTerms', {'filters': {'min_days': 20, 'search': ''}, 'limit': 50, 'offset': 0, 'sort': None, 'revision': 1}))
    database.close()
    return out


class Site(Model):
    """For the screens: a record layout with Main and a Table in it, Related, Html and Chart blocks."""
    permissions = ALL
    title = Text(required=True, label='Site name')
    region = Select(('north', 'south'), default='north')
    notes = LongText()

    class Visit(Child):
        note = Text(default='')
        hours = Decimal(default=0, minimum='0')

    visits = Table(Visit)

    class Meta:
        layout = (
            Main(('title', 'region'), 'visits'),
            Html('<p>Work at <strong>{title}</strong> in {region}. Write {{braces}} as they are.</p>'),
            Chart('stat', y=('hours', 'jobs'), model='job', label='Totals'),
            Chart('bar', x='status', y='hours', model='job', label='Hours by status'),
            Related('job', label='Open jobs', filters={'status__ne': 'done'}, fields=('title', 'status', 'hours'), limit=2, order='-hours'),
            Related('job', label='Same region', filters={'region': Ref('region')}),
        )


class Job(Model):
    permissions = ALL
    site = Link(Site, required=True)
    title = Text(required=True)
    status = Select(('open', 'done'), default='open')
    region = Select(('north', 'south'), default='north')
    hours = Decimal(default=0, minimum='0')

    class Meta:
        measures = {'hours': Sum('hours'), 'jobs': Count()}


def record_layouts(folder):
    """Responses a declared record layout reads: the schema, a record whose title holds markup, its related
    jobs through the list route and its charts through the aggregate route."""
    database = Database(folder / 'layouts.sqlite3', Registry(Site, Job))
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth)
    app.initialize()
    http(app, 'POST', '/api/auth/setup', {'username': 'owner', 'password': PASSWORD})
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': 'owner', 'password': PASSWORD})
    cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
    admin = lambda method, path, body=None: http(app, method, path, body, cookie=cookie, csrf=csrf)  # noqa: E731
    out = {}

    def keep(name, response):
        status, payload, headers = response
        out[name] = {'status': status, 'body': payload, 'etag': headers.get(b'etag', b'').decode() or None}
        return payload

    keep('layout_schema', admin('GET', '/api/schema'))
    site = keep('layout_site', admin('POST', '/api/site', {'title': 'Dock <script>alert(1)</script> & Co', 'region': 'north',
                                                           'children': {'visits': [{'_key': 'visit-1', 'note': 'Survey', 'hours': '2'}]}}))
    keep('layout_site_detail', admin('GET', f"/api/site/{site['id']}"))
    for title, status, region, hours in (('Survey', 'open', 'north', '3.5'), ('Design', 'open', 'south', '8'),
                                         ('Build', 'done', 'north', '12'), ('Review', 'open', 'north', '1.5')):
        assert admin('POST', '/api/job', {'site': site['id'], 'title': title, 'status': status, 'region': region, 'hours': hours})[0] == 201
    query = lambda filters: quote(json.dumps(filters))  # noqa: E731
    keep('layout_open_jobs', admin('GET', f"/api/job?limit=2&offset=0&order_by=-hours&filters={query([['site', 'eq', site['id']], ['status', 'ne', 'done']])}"))
    keep('layout_same_region', admin('GET', f"/api/job?limit=5&offset=0&filters={query([['site', 'eq', site['id']], ['region', 'eq', 'north']])}"))
    keep('layout_totals', admin('GET', f"/api/job/aggregate?measures=hours,jobs&filters={query([['site', 'eq', site['id']]])}"))
    keep('layout_by_status', admin('GET', f"/api/job/aggregate?measures=hours&group_by=status&filters={query([['site', 'eq', site['id']]])}"))
    database.close()
    return out


class Shipment(Model):
    """For the screens: a compact record page (Main, Sections with descriptions, Meta.cards)."""
    permissions = ALL
    title = Text(required=True, label='Shipment')
    carrier = Text(default='')
    status = Select(('booked', 'sent'), default='booked')
    declared = Decimal(default=0, minimum='0', label='Declared value')
    fee = Decimal(default=0, minimum='0')
    # A derived field: a card may show it.
    total = Decimal(derived=True, label='Total')
    notes = LongText()

    class Stop(Child):
        place = Text(default='')

    stops = Table(Stop)

    def derive(self):
        self.total = (self.declared or 0) + (self.fee or 0)

    class Meta:
        status = 'status'
        key_fields = ('carrier', 'status')
        measures = {'parcels': Count('parcel', link='shipment'), 'weight': Sum('weight', model='parcel', link='shipment')}
        cards = ('total', 'parcels', 'weight')
        layout = (
            Main(('title', 'carrier', 'status'), 'stops'),
            Section('Charges', ('declared', 'fee', 'total'), description='What the shipment is worth and what it costs.'),
            Section('Notes', ('notes',), collapsed='empty'),
            Related('parcel', label='Parcels', fields=('label', 'weight')),
        )


class Parcel(Model):
    permissions = ALL
    shipment = Link(Shipment, required=True)
    label = Text(required=True)
    weight = Decimal(default=0, minimum='0')


def record_compact(folder):
    """Responses a compact record page reads: the schema, a record, its per-record measures and related parcels."""
    database = Database(folder / 'compact.sqlite3', Registry(Shipment, Parcel))
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth)
    app.initialize()
    http(app, 'POST', '/api/auth/setup', {'username': 'owner', 'password': PASSWORD})
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': 'owner', 'password': PASSWORD})
    cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
    admin = lambda method, path, body=None: http(app, method, path, body, cookie=cookie, csrf=csrf)  # noqa: E731
    out = {}

    def keep(name, response):
        status, payload, headers = response
        out[name] = {'status': status, 'body': payload, 'etag': headers.get(b'etag', b'').decode() or None}
        return payload

    keep('compact_schema', admin('GET', '/api/schema'))
    shipment = admin('POST', '/api/shipment', {'title': 'Spring order', 'carrier': 'Falcon Freight', 'declared': '1200', 'fee': '35.5',
                                               'children': {'stops': [{'_key': 'stop-1', 'place': 'Jebel Ali'}]}})[1]
    for label, weight in (('Box A', '4.5'), ('Box B', '7')):
        assert admin('POST', '/api/parcel', {'shipment': shipment['id'], 'label': label, 'weight': weight})[0] == 201
    keep('compact_shipment_detail', admin('GET', f"/api/shipment/{shipment['id']}"))
    keep('compact_measures', admin('GET', f"/api/shipment/{shipment['id']}/measures"))
    keep('compact_parcels', admin('GET', f"/api/parcel?limit=5&offset=0&filters={quote(json.dumps([['shipment', 'eq', shipment['id']]]))}"))
    database.close()
    return out


class Crew(Model):
    """For the screens: the two zones of a record layout. Four mains (fields, a table, a titled group, fields), two
    sections, a TableSection and a Related block; the row model lays out its row editor the same way."""
    permissions = ALL
    title = Text(required=True)
    site = Text(default='')
    lead = Text(default='')
    starts = Text(default='')
    ends = Text(default='')
    cost = Integer(default=0)
    permit = Text(required=True)
    notes = LongText()

    class Hand(Child):
        person = Text(default='')
        role = Text(default='')
        note = Text(default='')

        class Meta:
            layout = (Main(('person',)), Section('More', ('role', 'note')))

    class Tool(Child):
        tool = Text(default='')

    hands = Table(Hand)
    tools = Table(Tool)

    class Meta:
        layout = (
            Main(('title', 'site')),
            Main('hands'),
            Main(('lead',), title='People'),
            Main(('starts', 'ends')),
            Section('Costs', ('cost',)),
            Section('Permit', ('permit',), description='Needed before work starts.'),
            TableSection('tools', collapsed='empty'),
            Related('crewvisit', label='Visits'),
        )


class CrewVisit(Model):
    permissions = ALL
    crew = Link(Crew, required=True)
    note = Text(default='')


def record_zones(folder):
    """Responses the two-zone record layout reads: the schema and a crew with one hand and no tools."""
    database = Database(folder / 'zones.sqlite3', Registry(Crew, CrewVisit))
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth)
    app.initialize()
    http(app, 'POST', '/api/auth/setup', {'username': 'owner', 'password': PASSWORD})
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': 'owner', 'password': PASSWORD})
    cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
    admin = lambda method, path, body=None: http(app, method, path, body, cookie=cookie, csrf=csrf)  # noqa: E731
    out = {'zones_schema': dict(zip(('status', 'body'), admin('GET', '/api/schema')[:2]), etag=None)}
    crew = admin('POST', '/api/crew', {'title': 'Night shift', 'site': 'Dock 4', 'permit': 'P-17',
                                       'children': {'hands': [{'_key': 'hand-1', 'person': 'Lina', 'role': 'Rigger'}]}})[1]
    status, payload, headers = admin('GET', f"/api/crew/{crew['id']}")
    out['zones_crew_detail'] = {'status': status, 'body': payload, 'etag': headers.get(b'etag', b'').decode() or None}
    database.close()
    return out


class BillLine(Child):
    item = Text()
    qty = Decimal(default=1, minimum='0')
    rate = Currency(default=0)
    amount = Currency(derived=True)


class Bill(Model):
    """Declared totals under a table, with a typed discount between them."""
    permissions = ALL
    title = Text(default='bill')
    lines = Table(BillLine, sums=('amount',), totals=('net_total', 'discount_percent', 'discount', 'freight', 'grand_total'))
    net_total = Currency(derived=True, label='Net total')
    discount_percent = Percent(default='0', label='Discount %')
    discount = Currency(derived=True)
    freight = Currency(default=0)
    grand_total = Currency(derived=True, label='Grand total')

    def derive(self):
        for line in self.lines:
            line.amount = (line.qty or 0) * (line.rate or 0)
        self.net_total = sum(line.amount for line in self.lines)
        self.discount = self.net_total * (self.discount_percent or 0) / 100
        self.grand_total = self.net_total - self.discount + (self.freight or 0)

    @action('Quick bill')
    def quick_bill(self):
        return QuickBill


class QuickLine(Child):
    item = Text()
    amount = Currency(default=0)


class QuickBill(Prompt):
    class Meta:
        title = 'Quick bill'
    lines = Table(QuickLine, sums=('amount',), totals=('net_total', 'discount_percent', 'grand_total'))
    net_total = Currency(derived=True, label='Net total')
    discount_percent = Percent(default='0', label='Discount %')
    grand_total = Currency(derived=True, label='Grand total')

    def derive(self):
        self.net_total = sum(line.amount or 0 for line in self.lines)
        self.grand_total = self.net_total * (100 - (self.discount_percent or 0)) / 100

    def submit(self):
        return Outcome('Billed')


def record_totals(folder):
    """Table(totals=...): the schema, a bill with two lines, and the prompt its action opens."""
    database = Database(folder / 'totals.sqlite3', Registry(Bill))
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth)
    app.initialize()
    http(app, 'POST', '/api/auth/setup', {'username': 'owner', 'password': PASSWORD})
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': 'owner', 'password': PASSWORD})
    cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
    admin = lambda method, path, body=None, **kwargs: http(app, method, path, body, cookie=cookie, csrf=csrf, **kwargs)  # noqa: E731
    out = {}

    def keep(name, response):
        status, payload, headers = response
        out[name] = {'status': status, 'body': payload, 'etag': headers.get(b'etag', b'').decode() or None}
        return payload

    keep('totals_session', admin('GET', '/api/auth/session'))['csrf'] = 'fixture-csrf-token'
    keep('totals_schema', admin('GET', '/api/schema'))
    rows = [{'_key': 'a', 'item': 'Survey', 'qty': '2', 'rate': '100.00'}, {'_key': 'b', 'item': 'Report', 'qty': '1', 'rate': '50.00'}]
    bill = admin('POST', '/api/bill', {'title': 'Harbour works', 'children': {'lines': rows}})[1]
    keep('totals_bill', admin('GET', f"/api/bill/{bill['id']}"))
    keep('totals_draft', admin('POST', '/api/_draft/bill', {'id': bill['id'], 'values': {'discount_percent': '10.00'}}))
    keep('totals_empty', admin('GET', f"/api/bill/{admin('POST', '/api/bill', {'title': 'Empty'})[1]['id']}"))
    revision = {b'if-match': out['totals_bill']['etag'].encode()}
    opened = keep('totals_prompt', admin('POST', f"/api/bill/{bill['id']}/actions/quick_bill", {}, headers=revision))
    opened['_outcome']['prompt']['ticket'] = 'fixture-totals-ticket'
    database.close()
    return out


def generate():
    """Both fixtures, recorded from fresh databases. Ids count up per table so the recording is stable."""
    with TemporaryDirectory() as directory, sequential_ids(), fixed_times():
        return {OUTPUT.name: record_api(Path(directory)), SCREENS.name: {**record_screens(Path(directory)), **record_prompts(Path(directory)), **record_reports(Path(directory)),
                                                                          **record_layouts(Path(directory)), **record_compact(Path(directory)),
                                                                          **record_zones(Path(directory)), **record_totals(Path(directory))}}


def main():
    for name, value in generate().items():
        OUTPUT.with_name(name).write_text(json.dumps(value, indent=1, sort_keys=True) + '\n')
        print('Updated', name)


if __name__ == '__main__':
    main()

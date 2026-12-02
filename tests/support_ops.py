"""Helpers for the ops tests: raw job rows, hosts that resolve here, and small site applications."""

import asyncio
import json
import time

from evlet import AppDefinition, Application, Database, Frontend, Host, LocalAuth, Registry
from evlet.routing import resolve_routes

HERE = [(2, 1, 6, '', ('203.0.113.7', 0))]
PAGE = '<!doctype html><html><head><title>{}</title></head><body>{}</body></html>'


def here(host, port, **options):
    """A resolver for which every host points at this server's address."""
    return HERE


def on(host):
    return {b'host': host.encode() if isinstance(host, str) else host}


def row(database, table, **where):
    """One row of an Evlet table as a dict, or None."""
    clause = ' AND '.join(f'{key}=?' for key in where)
    with database._connection() as db:
        found = db.execute(f'SELECT * FROM {table} WHERE {clause}', tuple(where.values())).fetchone()
    return None if found is None else dict(found)


def job(jobs, job_id):
    return row(jobs.database, 'evlet_jobs', id=job_id)


def progress(jobs, job_id):
    return row(jobs.database, 'evlet_job_progress', job_id=job_id)


def shop_routes(tmp_path, code_hosts=()):
    """Routes with a primary host erp.acme.com and a public static frontend shop.shop."""
    dist = tmp_path / 'shop/dist'
    dist.mkdir(parents=True, exist_ok=True)
    (dist / 'index.html').write_text(PAGE.format('Shop', 'Shop'))
    shop = Frontend('shop', kind='static', dist='dist', path='/shop', auth=None)
    portal = Frontend('portal', kind='static', dist='dist', path='/portal', auth='portal')
    definition = AppDefinition(frontends=(shop, portal, Frontend('crm', path='/crm')))
    module = {'primary': Host('erp.acme.com'), 'hosts': tuple(code_hosts)}
    return resolve_routes([('shop', definition)], None, module, roots={'shop': tmp_path / 'shop'})


def live_app(tmp_path, registry=None, **options):
    """An application on erp.acme.com whose sites live in tmp_path/sites."""
    routes = shop_routes(tmp_path)
    database = Database(tmp_path / 'live.sqlite3', registry or Registry())
    auth = LocalAuth(database, origins=routes.origins(), realms=routes.realms(), cookie_name='__Host-evlet_session')
    app = Application(database, auth=auth, routes=routes, **options)
    app.initialize()
    return app


def wait_for(check, seconds=5, interval=0.02):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, 'timed out'
        time.sleep(interval)


async def asgi_call(app, host, method, path, data=None, *, cookie='', csrf=''):
    """One request through an ASGI app inside a running event loop."""
    events = [{'type': 'http.request', 'body': json.dumps({} if data is None else data).encode()}]
    sent = []

    async def receive():
        return events.pop(0) if events else {'type': 'http.disconnect'}

    async def send(event):
        sent.append(event)
    headers = [(b'host', host.encode()), (b'content-type', b'application/json'), (b'x-evlet-request', b'1'),
               (b'cookie', cookie.encode()), (b'x-csrf-token', csrf.encode())]
    await app({'type': 'http', 'method': method, 'path': path, 'query_string': b'', 'headers': headers,
               'client': ('127.0.0.1', 1)}, receive, send)
    body = b''.join(event.get('body', b'') for event in sent[1:])
    return sent[0]['status'], json.loads(body) if body else None, dict(sent[0]['headers'])


class Lifespan:
    """Drive an ASGI app's lifespan the way Uvicorn does."""

    def __init__(self, app):
        self.app, self.inbox, self.outbox = app, asyncio.Queue(), asyncio.Queue()

    async def __aenter__(self):
        self.task = asyncio.create_task(self.app({'type': 'lifespan'}, self.inbox.get, self.outbox.put))
        await self.inbox.put({'type': 'lifespan.startup'})
        assert (await self.outbox.get())['type'] == 'lifespan.startup.complete'
        return self

    async def __aexit__(self, *exc):
        await self.inbox.put({'type': 'lifespan.shutdown'})
        assert (await asyncio.wait_for(self.outbox.get(), 10))['type'] == 'lifespan.shutdown.complete'
        await self.task


async def until(check, seconds=10):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, 'timed out'
        await asyncio.sleep(0.02)


# ---- printing ------------------------------------------------------------------------------------

from evlet import (ChildTable, Column as ReportColumn, Currency, Date, Decimal, Link, Model, Naming,  # noqa: E402
                   Policy, PrintDesign, Report, Rule, Select, Text, User)
from evlet.printing import (Column, Fields, Footnote, Heading, PageNumber, Table, Text as Words,  # noqa: E402
                            Totals, Watermark, document_context)
from support import PASSWORD, http  # noqa: E402


class Customer(Model):
    class Meta:
        title_field = 'customer_name'
    customer_name = Text(required=True)
    note = Text(default='')


class SalesInvoice(Model):
    class Meta:
        # The invoice number is typed in; the title falls back to it.
        naming = Naming(manual=True)
    customer = Link(Customer, required=True)
    posting_date = Date()
    status = Select(['draft', 'issued'], default='draft')
    grand_total = Currency(currency='AED', default='0')
    cost = Currency(currency='AED', default='0')


class InvoiceLine(Model):
    invoice = Link(SalesInvoice, required=True)
    item = Text(required=True, max_length=600)
    qty = Decimal(scale=2, default='1')
    amount = Currency(currency='AED', default='0')


class InvoiceTotals(Report):
    title = 'Invoices by customer'
    roles = ('admin', 'editor')
    status = Select(['draft', 'issued'], default='draft')
    columns = (ReportColumn('name'), ReportColumn('grand_total', type='currency', total=True, unit='AED'))

    def run(self):
        return self.context.list(SalesInvoice, filters={'status': self.status}, limit=self.context.limit, offset=self.context.offset)


class TaxInvoicePrint(PrintDesign):
    model = SalesInvoice
    title = 'Tax invoice'
    default = True
    header = (Words('Sample Trading LLC · {{ doc.name }}', weight='bold'),)
    main = (Heading('Tax Invoice'), Fields(('name', 'Invoice no.'), 'posting_date', 'customer', 'cost'),
            Table('lines', columns=(Column('item', width='60%'), Column('qty'), Column('amount'))),
            Totals(('grand_total', 'Total')))
    footnote = Footnote(Words('Received by ____________'), Words('Signature ____________'))
    footer = (PageNumber('Page {page} of {pages}', align='right'),)
    watermark = Watermark(text='DRAFT', size=50, show_if="doc.status == 'draft'")


class ShortPrint(PrintDesign):
    model = SalesInvoice
    title = 'Short'
    main = (Words('Customer: {{ doc.customer.title }} {{ doc.customer.note }}'),
            Words(html='<p class="x">{{ doc.customer.customer_name }} {{ doc.cost }}</p>'),
            Words('Hidden', show_if='doc.status == "issued"'))
    footer = (PageNumber('{0}/{1}'),)


class ReportPrint(PrintDesign):
    report = InvoiceTotals
    roles = ('admin', 'editor')
    main = (Heading('{{ report.title }}'), Fields('status'), Table('rows'))
    footer = (PageNumber('Page {page}'),)


DESIGNS = (TaxInvoicePrint, ShortPrint, ReportPrint)
LONG_ITEM = 'Supply and installation of cable tray, brackets and fixings {i} as per drawing rev. C'


def print_app(folder, designs=DESIGNS, rules=None):
    """An application with invoices, their lines, a report and print designs; admin, editor and viewer sign in."""
    from evlet import Application, Database, LocalAuth, Registry
    registry = Registry(Customer, SalesInvoice, InvoiceLine)
    database = Database(folder / 'print.sqlite3', registry)
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    policy = Policy(registry, rules=rules if rules is not None else {
        ('editor', SalesInvoice): Rule(('read', 'create', 'update', 'print'),
                                       read_fields=('name', 'title', 'customer', 'posting_date', 'status', 'grand_total')),
        ('editor', InvoiceLine): Rule(('read', 'create', 'update')),
        ('viewer', SalesInvoice): Rule(('read',)),
    })
    app = Application(database, auth=auth, policy=policy, reports=(InvoiceTotals,), prints=designs, attachments=(SalesInvoice,),
                      children=(ChildTable(SalesInvoice, 'lines', InvoiceLine, 'invoice', 'Lines'),))
    app.initialize()
    http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})
    for role in ('editor', 'viewer'):
        app.business.auth.create_user(username=role, password=PASSWORD, role=role)
    return app


def signed_in(app, role='admin'):
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': role, 'password': PASSWORD})
    assert status == 200, data
    cookie, csrf = headers[b'set-cookie'].decode().split(';')[0], data['csrf']
    return lambda method, path, body=None, **options: http(app, method, path, body, cookie=cookie, csrf=csrf, **options)


def add_invoice(call, lines=3, *, name='Gulf Horizon', status='draft', item='Item {i}', number='INV-2026-00042'):
    code, customer, _ = call('POST', '/api/customer', {'customer_name': name, 'note': 'private'})
    assert code == 201, customer
    code, record, _ = call('POST', '/api/salesinvoice', {
        'name': number, 'customer': customer['id'], 'posting_date': '2026-11-03', 'status': status,
        'grand_total': '5616.35', 'cost': '1200.00',
        'children': {'lines': [{'item': item.format(i=i), 'qty': '2', 'amount': '10.00'} for i in range(lines)]}})
    assert code == 201, record
    return record


def account(app, role='admin'):
    with app.database.transaction() as tx:
        found = tx.connection.execute('SELECT id, username, role FROM evlet_users WHERE username=?', (role,)).fetchone()
    return User(found['id'], found['username'], found['role'])


def print_context(app, model, record_id, role='admin'):
    """The template context a design gets for one record, as role reads it."""
    business, person = app.business, account(app, role)
    with business.database.transaction() as tx:
        return document_context(business, tx, person, model, business.policy.record(tx, person, model, record_id))


def print_html(app, design, model, record_id, role='admin'):
    from evlet.printing import Compiler
    return Compiler(design, print_context(app, model, record_id, role), app.business).html()

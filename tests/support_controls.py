"""Helpers for the Controls area: small applications on real SQLite, override saves, schema and audit lookups."""

import json
import sys
from types import SimpleNamespace

from evlet import Application, Database, LocalAuth, Registry
from support import PASSWORD, http

ORIGINS = ('http://127.0.0.1:8000',)
DESK, PORTAL = b'127.0.0.1:8000', b'portal.localhost:8000'
_hashed = []


def password_hash():
    """PASSWORD hashed once per process (at the test cost conftest sets)."""
    if not _hashed:
        from evlet.auth import password_hash as make
        _hashed.append(make(PASSWORD))
    return _hashed[0]


def add_user(app, username, role):
    with app.database.transaction() as tx:
        tx.connection.execute('INSERT INTO evlet_users(username,password,role) VALUES (?,?,?) '
                              'ON CONFLICT(username) DO UPDATE SET password=excluded.password', (username, password_hash(), role))


def local_auth(database, **options):
    return LocalAuth(database, origins=ORIGINS, secure_cookies=False, **options)


def build(path, *classes, name='custom.sqlite3', roles=('admin', 'editor', 'viewer'), **options):
    """An initialized Application over classes with local sign-in and one account per role (password PASSWORD)."""
    database = Database(path / name, Registry(*classes))
    app = Application(database, auth=local_auth(database), **options)
    app.initialize()
    for role in roles:
        add_user(app, role, role)
    return app


def save(call, *changes, **options):
    """POST /api/_controls/overrides with (kind, key, value) changes."""
    return call('POST', '/api/_controls/overrides',
                {'changes': [{'kind': kind, 'key': key, 'value': value} for kind, key, value in changes]}, **options)


def overrides(call):
    """The saved overrides by (kind, key)."""
    return {(item['kind'], item['key']): item for item in call('GET', '/api/_controls/overrides')[1]['items']}


def version(app):
    with app.database._connection() as db:
        return db.execute('SELECT version FROM evlet_config').fetchone()[0]


def stale(app, kind, key, value):
    """Store an override as an older version or a hand edit would, bypassing the checks of a save."""
    with app.database.transaction() as tx:
        tx.connection.execute('INSERT INTO evlet_overrides(kind,key,value) VALUES (?,?,?) '
                              'ON CONFLICT(kind,key) DO UPDATE SET value=excluded.value', (kind, key, json.dumps(value)))
        tx.connection.execute('UPDATE evlet_config SET version=version+1')


def audit_rows(app, *columns, where='1=1'):
    with app.database._connection() as db:
        return [tuple(row) for row in db.execute(f"SELECT {', '.join(columns)} FROM evlet_audit WHERE {where} ORDER BY id")]


def user_id(call, name):
    return next(user['id'] for user in call('GET', f'/api/_controls/users?q={name}')[1]['items'] if user['username'] == name)


def schema_of(call, name):
    return next(entry for entry in call('GET', '/api/schema')[1]['models'] if entry['name'] == name)


def field_of(entry, name):
    return next(field for field in entry['fields'] if field['name'] == name)


def attention(call):
    return call('GET', '/api/_controls/state')[1]['attention']


def on_host(app, username, host):
    """Sign in on host and return call(method, path, body=None, **kw) that keeps sending that host."""
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': username, 'password': PASSWORD},
                                 headers={b'host': host})
    assert status == 200, data
    cookie = headers[b'set-cookie'].decode().split(';')[0]

    def call(method, path, body=None, **kwargs):
        return http(app, method, path, body, cookie=cookie, csrf=data['csrf'],
                    headers={b'host': host, **kwargs.pop('headers', {})}, **kwargs)
    call.cookie, call.set_cookie = cookie, headers[b'set-cookie'].decode()
    return call


def start(path, *classes, name='app.sqlite3', **options):
    """An application whose admin was made by the first-run setup route, as a new instance starts."""
    database = Database(path / name, Registry(*classes))
    app = Application(database, auth=local_auth(database, allow_setup=True), **options)
    app.initialize()
    assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    return app


def runtime(root, name='acme'):
    """The instance's application, loaded from the project as the server does."""
    from evlet.instances import load_runtime
    app = load_runtime(root, name)
    app.initialize()
    return app


def forget_apps(*names):
    """Drop imported project apps, so the next project imports its own copy."""
    for name in list(sys.modules):
        if name.split('.')[0] in names:
            del sys.modules[name]


def models(lead_meta=None):
    """Customer, Lead, Invoice (two naming series) and Order (a State and a naming series), fresh classes per call.
    lead_meta is Lead's Meta."""
    from evlet import Date, Decimal, Link, LongText, Model, Naming, Select, Series, State, Text

    class Customer(Model):
        customer_name = Text(required=True)

    class Lead(Model):
        title = Text(required=True)
        source = Select(('web', 'walk_in', 'referral'))
        value = Decimal(scale=2)
        customer = Link(Customer)
        notes = LongText()
        if lead_meta is not None:
            Meta = lead_meta

    class Invoice(Model):
        reference = Text(unique=True)
        customer = Text(required=True)
        total = Decimal(scale=2, default='0')
        tax_rate = Decimal(scale=2, default='5')
        status = Select(('draft', 'sent'), default='draft')
        posting_date = Date()

        class Meta:
            naming = Naming('reference', Series('ZR-{YYYY}-{####}', when='tax_rate == 0', label='Zero-rated', id='zero'),
                            Series('INV-{YYYY}-{####}', label='Invoices'), date_field='posting_date')

    class Order(Model):
        reference = Text(unique=True)
        amount = Decimal(scale=2)
        docstate = State(State.Step('draft'), State.Step('done'), rules=(State.Move('draft', 'done', 'Finish', key='done'),))

        class Meta:
            naming = Naming('reference', Series('ORD-{#####}'))

    return Customer, Lead, Invoice, Order


# ---------- workspaces ----------

def _workspace_declarations():
    from evlet import (Child, Column, Date, Decimal, Link, Model, NavGroup, Prompt, Report, Rule, Select, Shortcut,
                       State, Table, Text, Workspace)
    from evlet.services import Endpoint
    everything = Rule(('read', 'create', 'update', 'delete'))

    class Client(Model):
        permissions = {'admin': everything, 'editor': everything, 'viewer': Rule(('read',), read_fields=('title', 'region'))}
        title = Text(required=True)
        region = Select(('north', 'south'), default='north')
        notes = Text(default='')

    class Deal(Model):
        """A document: a State with a board and child rows."""
        permissions = {'admin': everything, 'editor': everything, 'viewer': Rule(('read',), read_fields=('title', 'client', 'amount'))}
        title = Text(required=True)
        client = Link(Client)
        amount = Decimal(scale=2, default='0')
        docstate = State(State.Step('open'), State.Step('won'), State.Step('lost'),
                         rules=(State.Move('open', 'won', 'Win', key='won'), State.Move('open', 'lost', 'Lose', key='lost')))

        class Line(Child):
            item = Text(required=True)

        lines = Table(Line)

        class Meta:
            board = 'docstate'

    class Payroll(Model):
        """Only admins read it."""
        permissions = {'admin': everything, 'editor': Rule(()), 'viewer': Rule(())}
        person = Text(required=True)

    class Secret(Model):
        class Meta:
            api = None
        code = Text(default='')

    class PointMove(Model):
        client = Link(Client, required=True)
        on_date = Date(required=True)
        points = Decimal(scale=2, required=True)

        class Meta:
            ledger = True

    def empty(self):
        return {'rows': [], 'total': 0}

    class ClientList(Report):
        title = 'Client list'
        roles = ('admin', 'editor', 'viewer')
        model = Client
        group = 'Sales'
        columns = (Column('title'),)
        run = empty

    class PointTotals(Report):
        title = 'Point totals'
        roles = ('admin',)
        model = PointMove
        columns = (Column('points', type='decimal'),)
        run = empty

    class Overview(Report):
        title = 'Overview'
        roles = ('admin', 'editor')
        columns = (Column('label'),)
        run = empty

    class QuickDeal(Prompt):
        title_text = Text(required=True)

        def submit(self):
            return None

    sales = Workspace('Sales', icon='receipt', groups=(
        NavGroup('Clients', icon='users', items=(
            'client',
            Shortcut(Client, filters={'region': 'north'}, label='North clients'),
            Shortcut('client', filters={'notes__icontains': 'vip'}, label='VIP clients'),
        )),
        NavGroup('Deals', items=(
            'deal',
            Shortcut('deal', view='board'),
            Shortcut('deal', filters=[['amount', 'gt', '1000']], label='Large deals'),
            Shortcut(api='test.quick_deal', label='Quick deal'),
        )),
        NavGroup('Reports', items=(Shortcut(report=ClientList), Shortcut(report='PointTotals'),
                                   Shortcut(url='https://example.com/help', label='Help'))),
    ))
    people = Workspace('People', key='hr', groups=(NavGroup('Payroll', items=('payroll',)),))
    return SimpleNamespace(Client=Client, Deal=Deal, Payroll=Payroll, Secret=Secret, PointMove=PointMove, ClientList=ClientList,
                           PointTotals=PointTotals, Overview=Overview, MODELS=(Client, Deal, Payroll, Secret, PointMove),
                           REPORTS=(ClientList, PointTotals, Overview),
                           APIS=(Endpoint('test.quick_deal', lambda context: QuickDeal, 'POST', (Deal, 'create')),),
                           SALES=sales, PEOPLE=people)


WORKSPACES = _workspace_declarations()


def workspace_app(path, workspaces=None, name='workspaces.sqlite3'):
    """Clients, deals, payroll and reports with the Sales and People workspaces (or the ones given); accounts
    admin (from first-run setup), editor and viewer."""
    w = WORKSPACES
    app = start(path, *w.MODELS, name=name, reports=w.REPORTS, apis=w.APIS,
                workspaces=(w.SALES, w.PEOPLE) if workspaces is None else workspaces)
    for role in ('editor', 'viewer'):
        add_user(app, role, role)
    return app


def shape(found):
    """{workspace: {group: [item keys]}}"""
    return {workspace['key']: {group['key']: [item['key'] for item in group['items']] for group in workspace['groups']}
            for workspace in found}


def workspaces_of(call):
    status, schema, _ = call('GET', '/api/schema')
    assert status == 200, schema
    return schema['workspaces']

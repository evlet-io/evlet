"""Helpers for tests/states: apps built once per module and copied per test, and short move/etag callers."""

from contextlib import contextmanager
from decimal import Decimal as D

from evlet import (Application, Child, Currency, Database, Decimal, LocalAuth, Model, Registry, Rule, Table, Text,
                   ValidationError, action, depends, validate)
from evlet.auth import User
from support import PASSWORD, client, copy_storage, http

ADMIN = User(1, 'admin', 'admin')
FULL = Rule(('read', 'create', 'update', 'delete'))
ALL = {'admin': FULL, 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}
FILE = 'app.sqlite3'


def build(database, **options):
    """An initialized application on database with the built-in Administrator, admin."""
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth, **options)
    app.initialize()
    return app


def start(path, *models, database=Database, **options):
    app = build(database(path, Registry(*models)), **options)
    assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    return app


def user_id(app, name):
    with app.database.transaction() as tx:
        return tx.connection.execute('SELECT id FROM evlet_users WHERE username=?', (name,)).fetchone()[0]


class Template:
    """An application built once (schema, accounts, sessions, seed records), copied into each test's own folder."""

    def __init__(self, folder, models, database, options, data, sessions):
        self.folder, self.models, self.database, self.options, self.data = folder, models, database, options, data
        self.sessions = sessions

    @contextmanager
    def open(self, tmp_path):
        copy_storage(self.folder, tmp_path)
        app = build(self.database(tmp_path / FILE, Registry(*self.models)), **self.options)
        app.sessions = self.sessions
        try:
            yield app
        finally:
            app.database.close()


def signed(app, name='admin'):
    """A caller for an account, reusing the session the template signed in (sessions live in the database)."""
    if name not in getattr(app, 'sessions', {}):
        return client(app, name)
    cookie, csrf = app.sessions[name]

    def call(method, path, data=None, **kwargs):
        return http(app, method, path, data, cookie=cookie, csrf=csrf, **kwargs)
    return call


def template(factory, *models, roles=(), users=(), seed=None, database=Database, **options):
    """Build the app once: custom roles (based on editor), accounts (a role, named after it, or (name, role)),
    seed(app), and a signed-in session for each account."""
    folder = factory.mktemp('states')
    app = start(folder / FILE, *models, database=database, **options)
    admin = client(app)
    for role in roles:
        assert admin('POST', '/api/_controls/roles', {'id': role, 'base': 'editor'})[0] == 201
    users = [(user, user) if isinstance(user, str) else user for user in users]
    for name, role in users:
        assert admin('POST', '/api/auth/users', {'username': name, 'password': PASSWORD, 'role': role})[0] == 201
    data = seed(app) if seed else None
    sessions = {}
    for name in ('admin', *(name for name, _ in users)):
        call = client(app, name)
        sessions[name] = (call.cookie, call.csrf)
    app.database.close()
    return Template(folder, models, database, options, data, sessions)


def etag(c, url):
    return {b'if-match': c('GET', url)[2][b'etag']}


def move(c, url, key, body=None):
    """POST a move at the record's current revision."""
    return c('POST', f'{url}/moves/{key}', body or {}, headers=etag(c, url))


def patch(c, url, body):
    return c('PATCH', url, body, headers=etag(c, url))


def record_id(url):
    return url.rsplit('/', 1)[1]


def schema_model(c, name):
    return next(model for model in c('GET', '/api/schema')[1]['models'] if model['name'] == name)


class Counting(Database):
    """Real SQLite that counts the statements its connections run."""
    statements = 0

    @contextmanager
    def _connection(self):
        with super()._connection() as connection:
            connection.set_trace_callback(self._count)
            yield connection

    def _count(self, statement):
        type(self).statements += 1


def counted(call, *args, **kwargs):
    """Run one request and return (its result, the statements it ran)."""
    Counting.statements = 0
    result = call(*args, **kwargs)
    return result, Counting.statements


# The document recorded in tests/fixtures/document-contract.json (scripts/generate_document_fixtures.py).

class Order(Model):
    permissions = {'admin': FULL, 'editor': Rule(('read', 'create', 'update'))}
    title = Text(required=True)
    status = Text(default='Draft', read_only=True)

    class Item(Child):
        qty = Decimal(required=True, default='1', minimum='0')
        rate = Currency(required=True, default='0')
        amount = Currency(derived=True)

        @depends('qty')
        def available(self):
            return self.qty + D(2)
        stock = Decimal(query=available, stored=False)

        @validate
        def validate(self):
            if self.qty <= 0:
                raise ValidationError({'qty': 'Enter a positive quantity'})
    items = Table(Item, required=True)
    total = Currency(derived=True)

    def derive(self):
        for item in self.items:
            item.amount = (item.qty or 0) * (item.rate or 0)
        self.total = sum(item.amount for item in self.items)

    @validate
    def validate(self):
        if not self.items:
            raise ValidationError({'items': 'Add an item'})

    @action
    def confirm(self, note: str = ''):
        if self.status != 'Draft':
            raise ValidationError({'status': 'Already confirmed'})
        self.status = 'Confirmed'


def collect(app):
    """The responses the contract records: the schema, a preview, a create and its reload."""
    c = client(app)
    models = c('GET', '/api/schema')[1]['models']
    values = {'title': 'Contract', 'children': {'items': [{'_key': 'first', 'qty': '3', 'rate': '0.10'},
                                                          {'_key': 'second', 'qty': '2', 'rate': '1.25'}]}}
    status, result, _ = c('POST', '/api/_draft/order', {'values': values, 'revision': 4})
    assert status == 200
    result['values'].pop('_key')
    status, created, _ = c('POST', '/api/order', values)
    assert status == 201
    _, saved, headers = c('GET', f"/api/order/{created['id']}")
    return {'models': models, 'input': values, 'preview': result, 'saved': saved, 'etag': headers[b'etag'].decode()}

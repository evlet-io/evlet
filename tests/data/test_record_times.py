"""When and by whom records were created and last changed (evlet/audit.py): every write path, `_audit` in details, and the framework step."""

import sqlite3

import pytest

from evlet import (Activity, Child, Currency, Database, Decimal, Link, Model, Registry, Rule, State, Table, Text, action, audit,
                   release)
from evlet.auth import User
from evlet.documents import Context
from evlet.framework import STEPS, upgrade
from evlet.identity import RecordId, new_id
from support import client
from support_data import ALL, add_user, etag, move, start

ADMIN, EDITOR = User(1, 'admin', 'admin'), User(2, 'editor', 'editor')


class Note(Model):
    """A plain model: no State, no activity, written by raw Session or the plain record routes."""
    permissions = {**ALL, 'portal': Rule(('read',))}
    title = Text(default='')


class Memo(Model):
    """No State: the activity alone makes the model a document."""
    class Meta:
        activity = Activity()
    permissions = ALL
    title = Text(default='')


class Account(Model):
    permissions = ALL
    title = Text(default='')


class LedgerEntry(Model):
    """People read it; the invoice's release hook writes it."""
    class Meta:
        api = 'read'
    permissions = {'admin': Rule(('read',)), 'editor': Rule(('read',))}
    account = Link(Account, required=True)
    amount = Currency(default=0)


class InvoiceLine(Child):
    item = Text(default='')
    qty = Decimal(default=1)


class Invoice(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update'))}
    title = Text(default='')
    account = Link(Account)
    lines = Table(InvoiceLine)
    docstate = State(
        State.Step('draft'),
        State.Step('issued', release=True),
        State.Step('void', final=True),
        rules=(State.Move('draft', 'issued', 'Issue', key='issued'),
               State.Move('issued', 'void', 'Void', key='void', by=('admin', 'editor'), remark='required')))

    @release
    def post(self):
        self.context.session.create(LedgerEntry, account=self.account, amount='1.00')

    @release.exit
    def unpost(self):
        self.context.session.create(LedgerEntry, account=self.account, amount='-1.00')

    @action('Rename', inputs={'value': Text(required=True)})
    def rename(self, value):
        self.title = value


MODELS = (Note, Memo, Account, LedgerEntry, Invoice)


@pytest.fixture
def clock(monkeypatch):
    """Each stamp is one second after the last, so the order of writes shows in the times."""
    ticks = (f'2026-11-04T08:{minute:02d}:{second:02d}.000Z' for minute in range(60) for second in range(60))
    monkeypatch.setattr(audit, 'now', lambda: next(ticks))


@pytest.fixture
def app(tmp_path, clock):
    # The admin is the built-in Administrator (account 1), so the editor is 2.
    app = start(Database(tmp_path / 'database.sqlite3', Registry(*MODELS)))
    add_user(app, 'editor')
    yield app
    app.database.close()


def stamps(app, table, record_id):
    with app.database.transaction() as tx:
        row = tx.connection.execute(f'SELECT {", ".join(audit.COLUMNS)} FROM {table} WHERE id=?', (RecordId(record_id),)).fetchone()
    return tuple(row)


def test_plain_routes_record_who_and_when_and_details_show_it(app):
    admin, editor = client(app), client(app, 'editor')
    status, note, _ = admin('POST', '/api/note', {'title': 'First'})
    assert status == 201
    url = f"/api/note/{note['id']}"
    assert stamps(app, 'note', note['id']) == ('2026-11-04T08:00:00.000Z', 1, '2026-11-04T08:00:00.000Z', 1)
    assert note['_audit'] == {'created_at': '2026-11-04T08:00:00.000Z', 'created_by': {'id': 1, 'name': 'Administrator'},
                              'modified_at': '2026-11-04T08:00:00.000Z', 'modified_by': {'id': 1, 'name': 'Administrator'}}
    assert editor('PATCH', url, {'title': 'Second'}, headers=etag(editor, url))[0] == 200
    created_at, created_by, modified_at, modified_by = stamps(app, 'note', note['id'])
    assert (created_at, created_by, modified_by) == ('2026-11-04T08:00:00.000Z', 1, 2) and modified_at > created_at
    # The display name is the short name, then the full name, then the username.
    assert editor('PATCH', '/api/_settings/me/profile', {'full_name': 'Priya Sharma', 'short_name': 'Priya S.'})[0] == 200
    before = editor('GET', url)
    assert before[1]['_audit']['modified_by'] == {'id': 2, 'name': 'Priya S.'}
    assert before[1]['_audit']['created_by'] == {'id': 1, 'name': 'Administrator'}
    # Times and names are outside the ETag: a new display name does not make open records stale.
    assert editor('PATCH', '/api/_settings/me/profile', {'short_name': 'P. Sharma'})[0] == 200
    after = editor('GET', url)
    assert after[1]['_audit']['modified_by']['name'] == 'P. Sharma' and after[2][b'etag'] == before[2][b'etag']
    # Lists do not carry them.
    assert '_audit' not in admin('GET', '/api/note')[1]['items'][0]
    # Discovery describes them, so MCP and connector clients validate record output that has them.
    schema = admin('GET', '/api/_discovery/note')[1]['schemas']['read']
    assert schema['properties']['_audit']['required'] == ['created_at', 'created_by', 'modified_at', 'modified_by']
    pytest.importorskip('jsonschema').validate(admin('GET', url)[1], schema)


def test_the_columns_are_not_fields_and_cannot_be_written(app):
    c = client(app)
    assert all(column not in Note.__fields__ for column in audit.COLUMNS)
    assert c('POST', '/api/note', {'title': 'x', 'evlet_created_by': 7})[:2] == (
        403, {'error': 'Unknown field or not yours to write: evlet_created_by'})
    with pytest.raises(Exception, match='Unknown field'):
        with app.database.transaction() as tx:
            tx.create(Note, title='x', evlet_created_by=7)
    fields = next(model for model in c('GET', '/api/schema')[1]['models'] if model['name'] == 'note')['fields']
    assert not any(field['name'].startswith('evlet_') for field in fields)
    with pytest.raises(ValueError, match='evlet_modified_at is reserved'):
        Registry(type('Clash', (Model,), {'evlet_modified_at': Text()}))


def test_python_sessions_record_the_engine_or_the_actor_they_are_given(app):
    with app.database.transaction() as tx:
        engine = tx.create(Note, title='Engine')
        tx.actor = 2
        mine = tx.create(Note, title='Mine')
        tx.update(Note, engine.id, title='Touched')
    assert stamps(app, 'note', engine.id) == ('2026-11-04T08:00:00.000Z', None, '2026-11-04T08:00:02.000Z', 2)
    assert stamps(app, 'note', mine.id)[1] == 2
    # A Python session read shows the engine as no one.
    with app.database.transaction() as tx:
        detail = app.business.detail(tx, ADMIN, tx.get(Note, engine.id))
    assert detail['_audit']['created_by'] is None and detail['_audit']['modified_by'] == {'id': 2, 'name': 'editor'}
    # An update that changes nothing writes nothing, so it keeps the times.
    with app.database.transaction() as tx:
        tx.update(Note, mine.id)
    assert stamps(app, 'note', mine.id)[2] == '2026-11-04T08:00:01.000Z'
    # Portal roles see the times but not who.
    with app.database.transaction() as tx:
        app.business.controls.roles.setdefault('portal', {'realm': 'portal'})
        detail = app.business.detail(tx, User(9, 'customer', 'portal'), tx.get(Note, mine.id))
    assert detail['_audit']['created_at'] and detail['_audit']['created_by'] is None and detail['_audit']['modified_by'] is None


def test_document_writes_moves_effects_and_void_record_the_person(app):
    c, editor = client(app), client(app, 'editor')
    account = c('POST', '/api/account', {'title': 'Sales'})[1]['id']
    status, record, _ = editor('POST', '/api/invoice', {'title': 'Invoice', 'account': account,
                                                        'children': {'lines': [{'item': 'a', 'qty': '1'}]}})
    assert status == 201, record
    url = f"/api/invoice/{record['id']}"
    created = stamps(app, 'invoice', record['id'])
    assert created[1] == created[3] == 2
    # A row change is a change of the document.
    rows = editor('GET', url)[1]['children']['lines']
    assert editor('PATCH', url, {'children': {'lines': {'update': [{'id': rows[0]['id'], 'qty': '3'}]}}}, headers=etag(editor, url))[0] == 200
    changed = stamps(app, 'invoice', record['id'])
    assert changed[:2] == created[:2] and changed[2] > created[2] and changed[3] == 2
    # A move by admin posts effect rows created by admin, in the same write.
    assert move(c, url, 'issued')[0] == 200
    moved = stamps(app, 'invoice', record['id'])
    assert moved[3] == 1 and moved[2] > changed[2]
    with app.database.transaction() as tx:
        entries = [dict(row) for row in tx.connection.execute('SELECT * FROM ledgerentry').fetchall()]
    assert len(entries) == 1 and entries[0]['evlet_created_by'] == 1 and entries[0]['evlet_created_at'] > changed[2]
    # A void changes only the state, and still counts as a change by whoever voided.
    assert move(editor, url, 'void', {'remark': 'Wrong'})[0] == 200
    voided = stamps(app, 'invoice', record['id'])
    assert voided[3] == 2 and voided[2] > moved[2] and voided[:2] == created[:2]


def test_contexts_and_actions_in_python_record_their_user(app):
    with app.business.context(EDITOR) as context:
        memo = context.create(Memo, title='From Python')
        invoice = context.create(Invoice, title='Draft')
    assert stamps(app, 'memo', memo['id'])[1] == 2
    with app.business.context(ADMIN) as context:
        context.action(Invoice, invoice['id'], 'rename', value='Renamed')
    assert stamps(app, 'invoice', invoice['id'])[1::2] == (2, 1)
    # Two contexts in one transaction: each write is recorded under its own context's user.
    with app.database.transaction() as tx:
        first = Context(app.business, tx, ADMIN).create(Memo, title='a')
        second = Context(app.business, tx, EDITOR).create(Memo, title='b')
        Context(app.business, tx, ADMIN).update(Memo, second['id'], title='c')
    assert stamps(app, 'memo', first['id'])[1] == 1
    assert stamps(app, 'memo', second['id'])[1::2] == (2, 1)


def test_the_upgrade_adds_and_fills_the_columns_from_the_activity_and_the_id(tmp_path):
    path = tmp_path / 'old.sqlite3'
    old = Database(path, Registry(Note))
    old.initialize()
    upgrade(old)
    old.close()
    recent = int(new_id())
    with sqlite3.connect(path) as connection:
        # A database from before this release: no time columns, a legacy id, a time-ordered id, and one with an activity.
        for column in audit.COLUMNS:
            connection.execute(f'ALTER TABLE note DROP COLUMN {column}')
        # Roll the framework ledger back to before 0004, so the later steps run again too.
        connection.execute("DELETE FROM evlet_framework_migrations WHERE position >= (SELECT position FROM evlet_framework_migrations WHERE name='0004_record_times')")
        connection.execute("INSERT INTO note (id, title) VALUES (42, 'Legacy')")
        connection.execute("INSERT INTO note (id, title) VALUES (?, 'Recent')", (recent,))
        connection.execute("INSERT INTO note (id, title) VALUES (?, 'Recorded')", (recent + 1,))
        connection.execute('CREATE TABLE evlet_journal (id INTEGER PRIMARY KEY AUTOINCREMENT, model TEXT NOT NULL, record_id INTEGER NOT NULL, '
                           'kind TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL, data TEXT NOT NULL, prev_hash TEXT, hash TEXT)')
        for kind, actor, at in (('created', '3', '2026-10-01T10:00:00.000Z'), ('note', '5', '2026-10-02T10:00:00.000Z'),
                                ('changed', 'engine', '2026-10-03T10:00:00.000Z'), ('moved', '4', '2026-10-04T10:00:00.000Z'),
                                ('file', '6', '2026-10-05T10:00:00.000Z')):
            connection.execute("INSERT INTO evlet_journal (model, record_id, kind, actor, at, data) VALUES ('note', ?, ?, ?, ?, '{}')",
                               (recent + 1, kind, actor, at))
    database = Database(path, Registry(Note))
    database.initialize()  # A table without the time columns is accepted until the framework step runs.
    names = [step.name for step in STEPS]
    assert upgrade(database) == names[names.index('0004_record_times'):]
    with sqlite3.connect(path) as connection:
        rows = {row[0]: row[1:] for row in connection.execute(f'SELECT id, {", ".join(audit.COLUMNS)} FROM note')}
    assert rows[42] == (None, None, None, None)
    at = audit.id_time(recent)
    assert rows[recent] == (at, None, at, None) and at.startswith('2026-')
    # Created by the first entry, changed by the last move or change; notes and files are not changes.
    assert rows[recent + 1] == ('2026-10-01T10:00:00.000Z', 3, '2026-10-04T10:00:00.000Z', 4)
    assert upgrade(database) == []
    # New writes fill them.
    assert database.create(Note, title='New')._audit[0] is not None
    database.close()


def test_some_but_not_all_columns_is_a_schema_error(tmp_path):
    path = tmp_path / 'db.sqlite3'
    database = Database(path, Registry(Note))
    database.initialize()
    with sqlite3.connect(path) as connection:
        connection.execute('ALTER TABLE note DROP COLUMN evlet_modified_by')
    with pytest.raises(Exception, match='record time columns are incomplete'):
        database.initialize()
    database.close()


def test_id_time_reads_the_time_in_an_id():
    assert audit.id_time(42) is None
    assert audit.id_time(1 << 21) == '2026-01-01T00:00:00.001Z'
    assert audit.id_time(RecordId('01hc1sd9vc1ye')).endswith('Z')

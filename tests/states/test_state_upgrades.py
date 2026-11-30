"""The framework step that brings databases from before the state manager up to date: activity columns and releases."""

import json
import sqlite3

import pytest

from evlet import Child, Database, Model, Registry, Rule, State, Table, Text, framework
from evlet.identity import RecordId
from evlet.migrations import SchemaError
from support_states import ADMIN, signed, start

Step, Move = State.Step, State.Move
ALL = {'admin': Rule(('read', 'create', 'update', 'delete'))}
REVISIONS = ('CREATE TABLE evlet_document_revisions (model TEXT NOT NULL, record_id INTEGER NOT NULL, revision INTEGER NOT NULL, '
             'execution_id TEXT NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, data TEXT NOT NULL, hash TEXT NOT NULL, '
             'PRIMARY KEY (model, record_id, revision))')


class Note(Model):
    permissions = ALL
    text = Text(default='')


class BillLine(Child):
    item = Text(default='')


class Bill(Model):
    permissions = ALL
    title = Text(default='')
    secret = Text(default='')
    note = Text(versioned=False)
    lines = Table(BillLine)
    docstate = State(Step('draft'), Step('issued', lock=True, release=True),
                     rules=(Move('draft', 'issued', 'Issue', key='issue'), Move('issued', 'draft', 'Reopen', key='reopen')))


def step(database):
    with database.schema_transaction() as connection:
        framework._state_manager(connection, database.registry)


def releases(database, record):
    with database.transaction() as tx:
        return [tuple(row) for row in tx.connection.execute(
            'SELECT number, snapshot, data FROM evlet_releases WHERE record_id=? ORDER BY number, snapshot', (int(RecordId(record)),))]


def test_an_activity_table_from_before_the_state_manager_gains_its_columns(tmp_path):
    from evlet import activity
    path = tmp_path / 'old.sqlite3'
    with sqlite3.connect(path) as raw:
        raw.execute('CREATE TABLE evlet_journal (id INTEGER PRIMARY KEY AUTOINCREMENT, model TEXT NOT NULL, record_id INTEGER NOT NULL, '
                    'kind TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL, data TEXT NOT NULL, prev_hash TEXT, hash TEXT)')
        raw.execute("INSERT INTO evlet_journal (model, record_id, kind, actor, at, data) VALUES ('bill', 1, 'created', '1', 'now', '{}')")
    raw.close()
    database = Database(path, Registry(Note, Bill))
    with database.schema_transaction() as connection:
        framework._state_manager(connection, database.registry)
        assert set(activity.SCALARS) <= set(connection.columns('evlet_journal'))
        # The step is idempotent, and the old entry keeps its values.
        framework._state_manager(connection, database.registry)
        assert connection.run(activity.qb.select('evlet_journal', 'kind', 'rule')).all()[0][:] == ('created', None)
    database.close()


def test_the_step_converts_lifecycle_rows_and_revisions_and_backfills_v0(tmp_path):
    path = tmp_path / 'old.sqlite3'
    app = start(path, Bill)
    with app.business.context(ADMIN) as context:
        issued, draft = (context.create(Bill, title=title, children={'lines': [{'item': 'a'}]}).id for title in ('Issued before', 'Revised before'))
    with app.database.transaction() as tx, tx.maintenance():
        tx.update(Bill, issued, docstate='issued')
    with sqlite3.connect(path) as raw:
        # A 0.4.4 database: no releases yet, a confirmable lifecycle row and a revision.
        raw.execute('DROP TABLE evlet_releases')
        raw.execute('CREATE TABLE evlet_document_lifecycle (model TEXT NOT NULL, record_id INTEGER NOT NULL, state TEXT NOT NULL, '
                    'revision INTEGER NOT NULL, confirmation_id TEXT, PRIMARY KEY (model, record_id))')
        raw.execute(REVISIONS)
        raw.execute("INSERT INTO evlet_document_lifecycle VALUES ('bill', ?, 'draft', 1, 'x')", (int(draft),))
        document = {'id': str(draft), 'title': 'Revised before', 'secret': '', 'note': 'n', 'children': {}}
        raw.execute("INSERT INTO evlet_document_revisions VALUES ('bill', ?, 1, 'e1', 'now', '1', ?, 'h')",
                    (int(draft), json.dumps({'document': document})))
    raw.close()
    with app.database.schema_transaction() as connection:
        framework._state_manager(connection, app.database.registry)
        assert not connection.table_exists('evlet_document_revisions') and not connection.table_exists('evlet_document_lifecycle')
    assert [row[:2] for row in releases(app.database, issued)] == [(0, 0)]
    assert [row[:2] for row in releases(app.database, draft)] == [(0, 0), (0, 1)]
    assert 'note' not in json.loads(releases(app.database, draft)[1][2])
    assert signed(app)('GET', f'/api/bill/{issued}')[1]['_version'] == {'number': 0, 'released': True, 'state': 'issued'}
    # A lifecycle state the model's State does not have is refused, so nothing is lost.
    with sqlite3.connect(path) as raw:
        raw.execute('CREATE TABLE evlet_document_lifecycle (model TEXT, record_id INTEGER, state TEXT, revision INTEGER, confirmation_id TEXT)')
        raw.execute("INSERT INTO evlet_document_lifecycle VALUES ('bill', 1, 'confirmed', 1, 'x')")
    raw.close()
    with pytest.raises(SchemaError, match='no State with those steps'):
        step(app.database)
    app.database.close()


def test_the_step_names_revisions_it_cannot_convert(tmp_path):
    path = tmp_path / 'old.sqlite3'
    database = Database(path, Registry(Bill, Note))
    database.initialize()
    with sqlite3.connect(path) as raw:
        raw.execute(REVISIONS)
        for model in ('gone', 'note'):
            raw.execute("INSERT INTO evlet_document_revisions VALUES (?, 1, 1, ?, 'now', '1', '{\"document\": {}}', 'h')", (model, model))
    raw.close()
    with pytest.raises(SchemaError, match='gone or have no State: gone, note'):
        step(database)
    database.close()

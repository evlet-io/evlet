"""DeleteModel: a whole model removed in one migration, with its Table rows and every framework row keyed by its name."""

import json
import sqlite3

import pytest

from evlet import (Activity, AnyLink, Application, Child, Database, DeleteModel, Integer, Link, LocalFileStorage, Migration, Model,
                   Registry, RetireField, Rule, SchemaError, Sequence, Table, Text)
from evlet import qb
from evlet.migrations import describe
from evlet.writes import files
from support import client
from support_controls import add_user, local_auth, save

FULL = {'admin': Rule(('read', 'create', 'update', 'delete', 'activity'))}
PLAIN = {'admin': Rule(('read', 'create', 'update', 'delete'))}
GONE = ('transitarrival', 'transitarrival_lines')
DELETE = [Migration('0001_delete_transit_arrival', DeleteModel('transitarrival'))]


class Line(Child):
    qty = Integer(default=0)


def arrival(api=True):
    """The model finance_v1 keeps registered with Meta.api = None only because it could not be deleted."""
    meta = {'activity': Activity()} if api else {'activity': Activity(), 'api': None}
    return type('TransitArrival', (Model,), {'__module__': __name__, 'Meta': type('Meta', (), meta), 'permissions': FULL,
                                             'code': Sequence('TA-{n:04}'), 'ref': Text(default=''), 'lines': Table(Line)})


def shipment(**fields):
    return type('Shipment', (Model,), {'__module__': __name__, 'permissions': PLAIN, 'label': Text(default=''), **fields})


def build(path, *classes):
    database = Database(path, Registry(*classes))
    app = Application(database, auth=local_auth(database), attachments=tuple(item for item in classes if item.__name__ == 'TransitArrival'))
    app.initialize()
    storage = LocalFileStorage(path.parent / f'{path.stem}-files')
    storage.initialize(database)
    app.business.storage = storage
    return app, storage


def leftovers(path):
    """(file, table, column, value) of every stored value naming a deleted model, in all four SQLite files.

    The audit log keeps its entry about the deletion; the saved schema and migration history are the framework's own."""
    found = []
    for item in files(path):
        connection = sqlite3.connect(item)
        try:
            for (table,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                if table in GONE:
                    found.append((item.name, table, None, 'table'))
                    continue
                if table in ('evlet_audit', 'evlet_schema', 'evlet_migrations'):
                    continue
                columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
                for row in connection.execute(f'SELECT * FROM "{table}"'):
                    for column, value in zip(columns, row):
                        if isinstance(value, str) and (value in GONE or value.startswith(('TransitArrival', 'transitarrival.'))
                                                       or '"transitarrival"' in value or '|TransitArrival' in value):
                            found.append((item.name, table, column, value))
        finally:
            connection.close()
    return found


def test_delete_model_removes_records_rows_attachments_and_every_keyed_row(tmp_path):
    path = tmp_path / 'data' / 'database.sqlite3'
    path.parent.mkdir()
    Arrival, Shipment = arrival(), shipment(source=AnyLink())
    app, storage = build(path, Arrival, Shipment)
    add_user(app, 'admin', 'admin')
    admin = client(app)
    # Instance customization of the model: a custom field and overrides keyed by its class name.
    assert admin('POST', '/api/_controls/fields/TransitArrival', {'name': 'port', 'type': 'Text', 'label': 'Port'})[0] == 201
    saved = save(admin, ('field', 'TransitArrival.ref', {'label': 'Reference'}), ('list', 'TransitArrival', {'columns': ['ref'], 'page_size': 25, 'sort': '-id'}))
    assert saved[0] == 200, saved
    status, record, _ = admin('POST', '/api/transitarrival', {'ref': 'A-1', 'x_port': 'Jebel Ali', 'children': {'lines': [{'qty': 1}, {'qty': 2}]}})
    assert status == 201, record
    record_id = record['id']
    assert record['code'] == 'TA-0001'
    assert admin('POST', f'/api/transitarrival/{record_id}/attachments', {'name': 'bill.txt', 'content': 'YmlsbA=='})[0] == 201
    assert admin('POST', f'/api/transitarrival/{record_id}/activity', {'kind': 'note', 'text': 'Arrived late'})[0] == 201
    # A record of the model that stays: kept, and its Reference points elsewhere.
    assert admin('POST', '/api/shipment', {'label': 'Kept'})[0] == 201
    with app.database.transaction() as tx:
        tx.connection.run(qb.insert('evlet_user_prefs', user_id=1, scope='remember', key='transitarrival.ref', value='"A"'))
    file_paths = [item for item in storage.root.iterdir() if len(item.name) == 64]
    assert len(file_paths) == 1
    assert leftovers(path)  # The scan sees the rows before the deletion.
    app.database.close()

    after = Registry(shipment(source=AnyLink()))
    database = Database(path, after, migrations=DELETE)
    with pytest.raises(SchemaError, match='DeleteModel deletes stored data; back the database up and migrate with allow_destructive=True'):
        database.migrate(DELETE, storage=storage)
    assert file_paths[0].exists()
    applied = database.migrate(DELETE, allow_destructive=True, storage=storage)
    assert list(applied) == ['0001_delete_transit_arrival'] and len(applied.files) == 1
    # Records, Table rows, attachment rows and the file on disk, activity, custom field, overrides, sequence counter, prefs.
    assert leftovers(path) == []
    assert not file_paths[0].exists()
    with database._connection() as connection:
        assert [tuple(row) for row in connection.execute("SELECT actor, target, detail FROM evlet_audit WHERE detail LIKE '%deleted%'")] == [
            ('cli', 'transitarrival', 'Model TransitArrival deleted with its records, rows and attachments (row tables transitarrival_lines)')]
        assert [tuple(row) for row in connection.execute('SELECT label FROM shipment')] == [('Kept',)]
    database.close()
    # The app starts and works without the model; the plan has nothing left to do.
    database = Database(path, after, migrations=DELETE)
    app = Application(database, auth=local_auth(database))
    app.initialize()
    add_user(app, 'admin', 'admin')
    assert client(app)('POST', '/api/shipment', {'label': 'New'})[0] == 201
    assert Database(path, after).plan(DELETE).text().endswith('The migrations produce the current models.')


def test_files_already_missing_are_fine_and_a_failed_migration_keeps_them(tmp_path):
    path = tmp_path / 'data' / 'database.sqlite3'
    path.parent.mkdir()
    app, storage = build(path, arrival(), shipment())
    add_user(app, 'admin', 'admin')
    admin = client(app)
    first = admin('POST', '/api/transitarrival', {'ref': 'A'})[1]['id']
    second = admin('POST', '/api/transitarrival', {'ref': 'B'})[1]['id']
    for record_id in (first, second):
        assert admin('POST', f'/api/transitarrival/{record_id}/attachments', {'name': 'a.txt', 'content': 'YQ=='})[0] == 201
    stored = sorted(item for item in storage.root.iterdir() if len(item.name) == 64)
    app.database.close()
    # A migration that fails after DeleteModel rolls everything back and deletes no file.
    failing = [Migration('0001', DeleteModel('transitarrival'), RetireField('shipment', 'missing'))]
    with pytest.raises(SchemaError, match='RetireField names a field that does not exist'):
        Database(path, Registry(shipment())).migrate(failing, allow_destructive=True, storage=storage)
    assert all(item.exists() for item in stored)
    stored[0].unlink()
    Database(path, Registry(shipment())).migrate(DELETE, allow_destructive=True, storage=storage)
    assert not any(item.exists() for item in stored)


def test_delete_model_is_refused_while_the_app_defines_it(tmp_path):
    path = tmp_path / 'still.sqlite3'
    build(path, arrival(), shipment())[0].database.close()
    with pytest.raises(SchemaError, match=r'transitarrival: DeleteModel is refused while the app still defines the model \(TransitArrival\)'):
        Database(path, Registry(arrival(), shipment())).migrate(DELETE, allow_destructive=True)


def test_delete_model_is_refused_while_a_field_links_to_it_until_the_field_is_retired(tmp_path):
    path = tmp_path / 'linked.sqlite3'
    build(path, arrival(), shipment(arrival=Link('transitarrival')))[0].database.close()
    with pytest.raises(SchemaError, match=r'transitarrival: DeleteModel is refused while other fields link to it \(shipment.arrival\)'):
        Database(path, Registry(shipment())).migrate(DELETE, allow_destructive=True)
    # A child table of another model counts too.
    other = tmp_path / 'child.sqlite3'
    row = type('Stop', (Child,), {'__module__': __name__, 'arrival': Link('transitarrival')})
    build(other, arrival(), shipment(stops=Table(row)))[0].database.close()
    # The app's Stop rows no longer declare the link; the migrations still have it, as when RetireField was forgotten.
    plain = type('Stop', (Child,), {'__module__': __name__, 'note': Text(default='')})
    with pytest.raises(SchemaError, match=r'other fields link to it \(shipment_stops.arrival\)'):
        Database(other, Registry(shipment(stops=Table(plain)))).migrate(DELETE, allow_destructive=True)
    # Retired first, the link no longer holds the model back.
    retired = [Migration('0001_retire_link', RetireField('shipment', 'arrival')), Migration('0002_delete', DeleteModel('transitarrival'))]
    Database(path, Registry(shipment())).migrate(retired, allow_destructive=True)
    # Only shipment's own retired column remembers where it pointed; DropField deletes it with the column.
    assert [item[1:3] for item in leftovers(path)] == [('evlet_retired_fields', 'definition')]


def test_delete_model_is_refused_while_a_reference_holds_its_records(tmp_path):
    path = tmp_path / 'reference.sqlite3'
    Arrival, Shipment = arrival(), shipment(source=AnyLink())
    app, _ = build(path, Arrival, Shipment)
    database = app.database
    record = database.create(Arrival, ref='A')
    database.create(Shipment, label='S', source={'model': 'transitarrival', 'id': str(record.id)})
    database.close()
    with pytest.raises(SchemaError, match=r'1 record of shipment.source still refer to it'):
        Database(path, Registry(shipment(source=AnyLink()))).migrate(DELETE, allow_destructive=True)


def test_retired_api_model_like_finance_v1_is_deleted(tmp_path):
    """finance_v1 keeps TransitArrival registered with Meta.api = None, with no screens and no API, only because a
    model could not be removed. DeleteModel removes it and its rows, and makemigration writes the step."""
    path = tmp_path / 'finance.sqlite3'
    Arrival = arrival(api=False)
    app, _ = build(path, Arrival, shipment())
    record = app.database.create(Arrival, ref='Old')
    with app.database.transaction() as tx:
        assert tx.connection.execute('SELECT COUNT(*) FROM transitarrival').fetchone()[0] == 1
    assert record.code == 'TA-0001'
    app.database.close()
    plan = Database(path, Registry(shipment())).plan([])
    assert plan.differences == (('transitarrival', None, 'transitarrival: model is in the migrations but not in the models'),
                                ('transitarrival_lines', None, 'transitarrival_lines: model is in the migrations but not in the models'))
    assert "    DeleteModel('transitarrival'),\n" in plan.suggestion
    assert 'DeleteModel(\'transitarrival_lines\')' not in plan.suggestion
    assert ('# WARNING transitarrival: DeleteModel deletes the model\'s records, its Table rows (transitarrival_lines), attachments, '
            'activity, comments and settings for good.') in plan.suggestion
    assert plan.suggestion.startswith('from evlet import DeleteModel, Migration\n')
    namespace = {}
    exec(plan.suggestion, namespace)
    migration = namespace['migration']
    Database(path, Registry(shipment())).migrate([migration], allow_destructive=True)
    assert leftovers(path) == []
    assert describe(DeleteModel('transitarrival')) == 'delete model transitarrival (deletes its records, Table rows, attachments and history)'


def test_append_only_ledgers_and_bad_names_are_refused(tmp_path):
    path = tmp_path / 'ledger.sqlite3'
    ledger = type('Tally', (Model,), {'__module__': __name__, 'Meta': type('Meta', (), {'ledger': True, 'append_only': True}),
                                      'amount': Integer()})
    Database(path, Registry(ledger, shipment())).initialize()
    with pytest.raises(SchemaError, match='tally is append only, so DeleteModel cannot delete its rows'):
        Database(path, Registry(shipment())).migrate([Migration('0001', DeleteModel('tally'))], allow_destructive=True)
    with pytest.raises(SchemaError, match='DeleteModel: nothing is not in the schema'):
        Database(path, Registry(shipment())).migrate([Migration('0001', DeleteModel('nothing'))], allow_destructive=True)
    with pytest.raises(ValueError):
        Migration('0001', DeleteModel('Bad Name')).checksum()
    assert json.loads(json.dumps(DeleteModel('tally').signature())) == {'operation': 'delete_model', 'table': 'tally'}

"""Framework step 0016_activity on a database written before it (tests/fixtures/sqlite-before-activity), and the old Journal names."""

import importlib
import json
import shutil
import sqlite3
import warnings

import pytest

from evlet import Application, Database, LocalAuth, Model, Policy, Registry, Rule, Text, User, activity
from evlet.cli.main import main
from evlet.framework import STEPS, upgrade
from evlet.identity import text
from support import FIXTURES, PASSWORD, client
from support_data import ORIGIN

with warnings.catch_warnings():
    warnings.simplefilter('ignore', DeprecationWarning)  # the fixture's models keep the State.Rule they were written with
    import history_fixture as fixture

FIXTURE = FIXTURES / 'sqlite-before-activity'
HASHED = 9  # Entries of the tamper-evident Order and Tally in the fixture.
SINCE = [step.name for step in STEPS][[step.name for step in STEPS].index('0016_activity'):]


def restore(folder):
    """The fixture's files, restored from their SQL dumps.

    The dumps predate the reserved State name, so Order's State column is still called status. Restoring renames it
    to docstate, with the saved schema and the clerk's override, as RenameField("order", "status", "docstate") does,
    so these tests stay about the Activity rename. Entries written before keep the name they were hashed with."""
    for name in fixture.FILES:
        with sqlite3.connect(folder / (name + '.sqlite3')) as connection:
            connection.executescript((FIXTURE / (name + '.sql')).read_text())
    with sqlite3.connect(folder / 'database.sqlite3') as connection:
        connection.execute('ALTER TABLE "order" RENAME COLUMN "status" TO "docstate"')
        definition = json.loads(connection.execute('SELECT definition FROM evlet_schema').fetchone()[0])
        for field in next(model for model in definition['models'] if model['name'] == 'order')['fields']:
            if field['name'] == 'status':
                field['name'] = 'docstate'
        connection.execute('UPDATE evlet_schema SET definition = ?', (json.dumps(definition, sort_keys=True, separators=(',', ':')),))
        value = json.loads(connection.execute("SELECT value FROM evlet_overrides WHERE key = 'clerk|Order'").fetchone()[0])
        value['read'] = ['docstate' if item == 'status' else item for item in value['read']]
        connection.execute("UPDATE evlet_overrides SET value = ? WHERE key = 'clerk|Order'", (json.dumps(value, sort_keys=True),))
    return folder / 'database.sqlite3'


def schema(path):
    """(type, name, table, sql) of every schema object of a file, sorted."""
    with sqlite3.connect(path) as connection:
        return sorted(connection.execute('SELECT type, name, tbl_name, sql FROM sqlite_master'), key=repr)


def rows(path, table):
    with sqlite3.connect(path) as connection:
        return connection.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall()


def application(path):
    database = Database(path, fixture.registry())
    return Application(database, auth=LocalAuth(database, origins=(ORIGIN,), secure_cookies=False))


def instance(tmp_path, database):
    """A project with one instance, acme, whose database is a copy of `database`."""
    root = tmp_path / 'project'
    (root / 'apps').mkdir(parents=True)
    folder = root / 'instances' / 'acme'
    (folder / 'data').mkdir(parents=True)
    (folder / 'config.py').write_text("from evlet import Instance\n\ninstance = Instance(name='acme', domain=None)\n")
    shutil.copy(database, folder / 'data' / 'database.sqlite3')
    return root, folder / 'data' / 'database.sqlite3'


@pytest.fixture
def restored(tmp_path, hashed):
    path = restore(tmp_path)
    # The stored hashes use the production scrypt cost; give the accounts this process's cheap one.
    with sqlite3.connect(path) as connection:
        connection.execute('UPDATE evlet_users SET password = ?', (hashed,))
    return path


def test_the_step_renames_the_tables_in_place_and_keeps_every_row(restored, tmp_path):
    path = restored
    entries, hashed = rows(path, 'evlet_journal'), rows(path, 'evlet_journal_hashed')
    assert len(entries) == 11 and hashed == [('order',), ('tally',)]
    database = Database(path, fixture.registry())
    assert upgrade(database) == SINCE
    database.close()
    # Same ids, hashes and chains under the new names; nothing is left under the old ones.
    assert rows(path, 'evlet_activity') == entries and rows(path, 'evlet_activity_hashed') == hashed
    objects = schema(path)
    assert not [item for item in objects if 'journal' in (item[1] + item[2] + (item[3] or '')).lower()]
    names = {item[1] for item in objects if item[2] == 'evlet_activity'}
    assert {'evlet_activity_record', 'evlet_activity_no_update', 'evlet_activity_no_delete', 'evlet_activity_no_replace'} <= names
    assert ('evlet_activity', 11) in rows(path, 'sqlite_sequence')
    # The Controls override of the custom role names the new operation.
    stored = dict((row[1], json.loads(row[2])) for row in rows(path, 'evlet_overrides') if row[0] == 'perm')
    assert stored['clerk|Order'] == {'ops': ['read', 'activity'], 'read': ['title', 'docstate'], 'scope': None, 'write': None}
    # Its index, triggers and columns are those a new database gets.
    fresh = tmp_path / 'fresh'
    fresh.mkdir()
    made = application(fresh / 'database.sqlite3')
    made.initialize()
    made.database.close()
    created = schema(fresh / 'database.sqlite3')

    def pick(items):
        return sorted(item for item in items if item[2].startswith('evlet_activity') and item[0] in ('index', 'trigger'))
    assert pick(objects) == pick(created) and len(pick(objects)) == 5

    def columns(file, table):
        with sqlite3.connect(file) as connection:
            return [row[1:] for row in connection.execute(f'PRAGMA table_info("{table}")')]
    for table in ('evlet_activity', 'evlet_activity_hashed'):
        assert columns(path, table) == columns(fresh / 'database.sqlite3', table)
    # Opened again, the upgraded database stays exactly as it is.
    def contents():
        return {name: (objects, {item[1]: rows(file, item[1]) for item in objects if item[0] == 'table'})
                for name in fixture.FILES for file in (path.with_name(name + '.sqlite3'),) for objects in (schema(file),)}
    before = contents()
    app = application(path)
    app.initialize()
    assert upgrade(app.database) == [] and app.database.migrate(()) == []
    app.database.close()
    assert contents() == before


def test_chains_written_before_the_rename_verify_and_tampering_still_shows(restored, tmp_path, capsys):
    path = restored
    # Before the step runs, the CLI refuses to verify the instance.
    pending, _ = instance(tmp_path / 'pending', path)
    with pytest.raises(SystemExit):
        main(['activity', 'verify', 'acme', '--project', str(pending)])
    assert 'framework migrations pending; run evlet migrate acme first' in capsys.readouterr().err
    app = application(path)
    app.initialize()  # Runs the pending framework step, as an application outside an instance does.
    assert activity.verify(app.database) == (HASHED, [])
    app.database.close()
    root, copy = instance(tmp_path, path)
    main(['activity', 'verify', 'acme', '--project', str(root)])
    assert capsys.readouterr().out == f'Activity verified: {HASHED} hashed entries, no breaks\n'
    # A new entry extends the record's chain from the hash stored before the rename.
    app = application(path)
    app.initialize()
    admin = client(app)
    order = next(row for row in rows(path, 'order') if row[1] == 'Spices and tea')
    last = rows(path, 'evlet_activity')[7]
    assert (last[0], last[2]) == (8, order[0])
    status, note, _ = admin('POST', f'/api/order/{text(order[0])}/activity', {'kind': 'note', 'text': 'After the rename'})
    assert status == 201, note
    assert rows(path, 'evlet_activity')[-1][7] == last[8]
    assert activity.verify(app.database) == (HASHED + 1, [])
    # The custom role keeps its migrated override: it adds notes but no longer reads the amount.
    assert admin('POST', '/api/auth/users', {'username': 'casey', 'password': PASSWORD, 'role': 'clerk'})[0] == 201
    casey = client(app, 'casey')
    assert casey('POST', f'/api/order/{text(order[0])}/activity', {'kind': 'note', 'text': 'From the clerk'})[0] == 201
    assert 'amount' not in casey('GET', f'/api/order/{text(order[0])}')[1]
    # The old route and operation name their replacements.
    for method, body in (('GET', None), ('POST', {'kind': 'note', 'text': 'Hi'})):
        assert admin(method, f'/api/order/{text(order[0])}/journal', body)[:2] == (
            410, {'error': '/api/order/{id}/journal was renamed: use /api/order/{id}/activity'})
    change = {'kind': 'perm', 'key': 'clerk|Order', 'value': {'ops': ['read', 'journal'], 'read': None, 'write': None, 'scope': None}}
    status, payload, _ = admin('POST', '/api/_controls/overrides', {'changes': [change]})
    assert status == 422 and 'The operation journal was renamed; use activity.' in json.dumps(payload)
    app.database.close()
    # Still append only, under the new trigger names.
    with sqlite3.connect(path) as connection, pytest.raises(sqlite3.IntegrityError, match='Activity is append only'):
        connection.execute("UPDATE evlet_activity SET data='{}' WHERE id=2")
    # An entry from before the rename that is changed behind the engine's back is a break.
    with sqlite3.connect(copy) as connection:
        connection.execute('DROP TRIGGER evlet_activity_no_update')
        connection.execute('''UPDATE evlet_activity SET data='{"text":"Seen by nobody"}' WHERE id=8''')
    with pytest.raises(SystemExit) as exit:
        main(['activity', 'verify', 'acme', '--project', str(root)])
    assert exit.value.code == 1
    output = capsys.readouterr()
    assert output.out == f'Entry 8 (order {text(order[0])}): the hash does not match the entry\n'
    assert output.err == f'1 break in {HASHED} hashed entries\n'


def test_an_app_migration_before_the_step_writes_to_the_renamed_table(restored):
    """evlet migrate runs app migrations before the framework steps; their entries must join the old chains."""
    database = Database(restored, fixture.registry())
    entries = rows(restored, 'evlet_journal')
    database.migrate(())
    assert rows(restored, 'evlet_activity') == entries
    with database.transaction() as tx:
        tx.create(fixture.Tally, amount=3)
    assert upgrade(database) == SINCE
    assert activity.verify(database) == (HASHED + 1, [])
    database.close()


# The old names

def test_the_old_declarations_imports_and_operation_name_their_replacements():
    with pytest.raises(ValueError, match=r'Meta.journal was renamed: use Meta.activity = Activity\(...\)'):
        type('Old', (Model,), {'Meta': type('Meta', (), {'journal': None}), 'title': Text(default='')})
    base = type('Base', (), {'journal': None})
    with pytest.raises(ValueError, match='Meta.journal was renamed'):
        type('Inherited', (Model,), {'title': Text(), 'Meta': type('Meta', (base,), {})})
    with pytest.raises(ImportError, match='evlet.Journal was renamed: use evlet.Activity'):
        from evlet import Journal  # noqa: F401
    with pytest.raises(ImportError, match='evlet.journal was renamed: use evlet.activity'):
        from evlet import journal  # noqa: F401
    for name, replacement in (('evlet.journal', 'evlet.activity'), ('evlet.cli.journal', 'evlet.cli.activity')):
        with pytest.raises(ImportError, match=f'{name} was renamed: use {replacement}'):
            importlib.import_module(name)
    import evlet
    assert not hasattr(evlet, 'Activities') and 'Journal' not in evlet.__all__
    with pytest.raises(ValueError, match="the Rule operation 'journal' was renamed; use 'activity'"):
        Policy(fixture.registry(), rules={('viewer', fixture.Order): Rule(('read', 'journal'))})
    plain = type('Plain', (Model,), {'permissions': {'admin': Rule(('read',))}, 'title': Text()})
    with pytest.raises(ValueError, match="'journal' operation was renamed: use 'activity'"):
        Policy(Registry(plain)).allows(User(1, 'admin', 'admin'), plain, 'journal')


@pytest.mark.parametrize('argv', [['journal', 'verify', 'acme'], ['--project', '/nowhere', 'journal', 'verify', 'acme']])
def test_the_journal_command_names_its_replacement(argv, capsys):
    with pytest.raises(SystemExit) as exit:
        main(argv)
    assert exit.value.code == 2
    assert "'evlet journal' was renamed: use 'evlet activity verify INSTANCE'" in capsys.readouterr().err

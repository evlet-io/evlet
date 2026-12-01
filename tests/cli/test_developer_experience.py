"""Developer experience: a second app on an installed instance, makemigration, the instance argument, grouped help,
and evlet.testing on a scaffolded app, including the scaffold's own tests run with pytest."""

import sqlite3
import subprocess
import sys

import pytest

from evlet import User
from evlet.cli.app import create_app
from evlet.cli.install import install, migration_label
from evlet.cli.main import main, move_instance_option, parser
from evlet.instances import load_runtime
from evlet.testing import TestApp
from support_cli import SUBPROCESS_ENV, forget

SALES = '''from evlet import Currency, Model, Rule, Text


class Customer(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    customer_name = Text(required=True, max_length=120)


class Invoice(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    reference = Text(required=True)
    total = Currency()
'''


def tables(root):
    connection = sqlite3.connect(root / 'instances/acme/data/database.sqlite3')
    try:
        return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}, \
            [row[0] for row in connection.execute('SELECT name FROM evlet_migrations ORDER BY position')]
    finally:
        connection.close()


def sales_app(root):
    create_app(root, 'sales')
    (root / 'apps/sales/models/item.py').unlink()
    (root / 'apps/sales/models/sales.py').write_text(SALES)


def test_a_new_app_on_an_installed_instance_gets_its_tables_then_needs_migrations(flat, capsys):
    sales_app(flat)
    main(['install', 'sales', '--instance', 'acme', '--trust', '--no-host', '--project', str(flat)])
    out = capsys.readouterr().out
    assert 'Instance acme: installed notes, sales' in out and 'Backup: ' in out
    assert 'Tables created from the models of sales.' in out and 'evlet makemigration APP --instance acme' in out
    found, history = tables(flat)
    assert {'notesitem', 'customer', 'invoice'} <= found and history == []
    forget()
    app = load_runtime(flat, 'acme')
    try:
        app.initialize()
        with app.business.context(User(1, 'admin', 'admin')) as ctx:
            assert ctx.create(app.registry.models['customer'], customer_name='Studio')['customer_name'] == 'Studio'
            assert ctx.create(app.registry.models['invoice'], reference='INV-1', total='12.50')['total'] == '12.50'
    finally:
        app.database.close()
    forget()
    (flat / 'apps/sales/models/sales.py').write_text(SALES + '    notes = Text()\n')
    main(['makemigration', 'sales', 'acme', '--trust', '--project', str(flat)])
    assert (flat / 'apps/sales/migrations/m0001_changes.py').is_file()
    capsys.readouterr()
    forget()
    main(['migrate', '--instance', 'acme', '--trust', '--project', str(flat)])
    out = capsys.readouterr().out
    assert 'Instance acme: apps notes, sales' in out and 'Applied migrations: sales 0001_changes' in out and 'Tables created' not in out
    assert tables(flat)[1] == ['app5_sales__0001_changes']


def test_a_new_app_with_migrations_records_them_without_running_them(flat):
    sales_app(flat)
    # An app that already shipped migrations elsewhere: its first one adds a field the models do not have.
    (flat / 'apps/sales/migrations').mkdir()
    (flat / 'apps/sales/migrations/__init__.py').write_text('')
    (flat / 'apps/sales/migrations/m0001_add.py').write_text(
        'from evlet import AddField, Migration, Text\n\nmigration = Migration("0001_add", AddField("customer", "unused", Text()))\n')
    install(flat, 'acme', app_name='sales', trust=True)
    found, history = tables(flat)
    assert {'customer', 'invoice'} <= found and history == ['app5_sales__0001_add']
    connection = sqlite3.connect(flat / 'instances/acme/data/database.sqlite3')
    try:
        columns = {row[1] for row in connection.execute('PRAGMA table_info(customer)')}
    finally:
        connection.close()
    assert 'customer_name' in columns and 'unused' not in columns


def test_makemigration_for_an_app_that_is_not_installed_says_to_install_it(flat, capsys):
    create_app(flat, 'sales')
    with pytest.raises(SystemExit):
        main(['makemigration', 'sales', '--instance', 'acme', '--trust', '--project', str(flat)])
    assert 'Install it first with evlet install sales --instance acme' in capsys.readouterr().err


def test_install_and_migrate_use_the_only_instance_and_summarise_the_framework_steps(tmp_path, capsys):
    from support_cli import new_project
    root = new_project(tmp_path / 'project', legacy=False)
    main(['install', 'notes', '--trust', '--no-host', '--project', str(root)])
    out = capsys.readouterr().out
    assert 'Instance acme: installed notes' in out and 'Tables created from the models of notes.' in out
    assert 'Framework tables: created (' in out and 'Framework migrations:' not in out
    forget()
    main(['migrate', '--trust', '--project', str(root)])
    assert 'Instance acme: apps notes' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(['dev', 'acme', '--instance', 'beta', '--project', str(root)])
    assert 'Two instances given' in capsys.readouterr().err


def test_migration_labels_drop_the_internal_prefix():
    assert migration_label('app5_notes__0001_changes') == 'notes 0001_changes'
    assert migration_label('app9_long_name__0002_x') == 'long_name 0002_x'
    assert migration_label('0001_initial') == '0001_initial'


@pytest.mark.parametrize('values', [
    ['dev', 'acme'], ['dev', '--instance', 'acme'], ['install', 'notes', 'acme'], ['install', 'notes', '--instance', 'acme'],
    ['makemigration', 'notes', 'acme'], ['backup', 'acme'], ['jobs', 'list', 'acme'], ['ledger', 'list', '--instance', 'acme'],
    ['restore', 'set.sqlite3', 'acme'], ['serve', 'acme'], ['serve', '--instance', 'acme'], ['serve', '--instance=acme'],
    ['migrate', '--instance', 'acme', '--plan'], ['routes', '--instance', 'acme'], ['users', 'set-password', '--instance', 'acme', 'mariam'],
    ['--project', 'p', 'link-user', '--instance', 'acme', 'buyer', 'customer', '42'], ['host', 'list', '--instance', 'acme'],
])
def test_every_instance_command_takes_the_name_either_way(values):
    args = parser().parse_args(move_instance_option(values))
    assert (getattr(args, 'instance_arg', None) or args.instance) == 'acme'
    if values[-3:] == ['buyer', 'customer', '42']:
        assert (args.username, args.model) == ('buyer', 'customer')
    if 'mariam' in values:
        assert args.username == 'mariam'


def test_help_lists_every_command_in_a_group(capsys):
    with pytest.raises(SystemExit):
        main(['--help'])
    out = capsys.readouterr().out
    for title in ('Start:', 'Develop:', 'Change:', 'Operate:', 'Recover:', 'Connector:'):
        assert title in out
    assert out.index('Start:') < out.index('  install ') < out.index('Develop:') < out.index('  dev ') < out.index('Recover:')
    assert '{setup,app' not in out and 'evlet dev acme or evlet dev --instance acme' in out


def test_the_testing_client_runs_the_real_permission_checks(flat):
    with TestApp(flat / 'apps/notes') as app:
        directory = app.directory
        editor = app.client(role='editor')
        created = editor.post('/api/notesitem', {'title': 'First'})
        assert created.status == 201 and created.data['_audit']['created_by']['name'] == 'editor'
        assert editor.delete('/api/notesitem/' + created.data['id']).status == 403
        viewer = app.client(role='viewer')
        assert viewer.post('/api/notesitem', {'title': 'No'}).status == 403
        assert [item['title'] for item in viewer.get('/api/notesitem').data['items']] == ['First']
        assert app.client().get('/api/notesitem').status == 401
        refused = app.as_admin().post('/api/notesitem', {})
        assert refused.status == 422 and 'title' in refused.data['fields']
        # Without the request protection header a write is refused, as for a browser.
        assert app.as_admin().request('POST', '/api/notesitem', {'title': 'x'}, headers={'x-evlet-request': '0'}).status == 403
        # Signing in goes through the real sign-in route.
        app.user('owner', role='admin', password='a long enough password')
        assert app.client().sign_in('owner', 'a long enough password').get('/api/notesitem').status == 200
        with pytest.raises(AssertionError):
            app.client().sign_in('owner', 'wrong password!')
        with app.context(role='admin') as ctx:
            assert ctx.create(app.model('NotesItem'), title='Python')['title'] == 'Python'
        assert app.model('notesitem') is app.model('NotesItem')
    assert not directory.exists()


def test_the_testing_app_takes_a_project_and_one_of_its_instances_and_writes_nothing_there(tmp_path):
    from support_cli import new_project
    root = new_project(tmp_path / 'project', legacy=False)
    config = root / 'instances/acme/config.py'
    config.write_text(config.read_text().replace("domain=None", "domain=None, timezone='Asia/Dubai'"))
    with TestApp(root, instance='acme') as app:
        assert app.apps == ['notes'] and app.business.timezone == 'Asia/Dubai'
        assert app.as_admin().post('/api/notesitem', {'title': 'x'}).status == 201
    assert not (root / 'instances/acme/data').exists()


@pytest.mark.slow
def test_the_scaffolded_app_tests_pass_with_pytest(tmp_path):
    from support_cli import new_project
    root = new_project(tmp_path / 'project', legacy=False)
    tests = root / 'apps/notes/tests'
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-p', 'no:xdist', str(tests)],
                            cwd=root, capture_output=True, text=True, timeout=300, env=SUBPROCESS_ENV)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '3 passed' in result.stdout

"""evlet migrate --plan, evlet makemigration and evlet migrate --allow-destructive on an instance of a flat app."""

import shutil
import sqlite3

import pytest

from evlet import SchemaError, User
from evlet.cli.app import create_app
from evlet.cli.instance import create_instance
from evlet.cli.install import install
from evlet.cli.main import main
from evlet.cli.setup import setup
from evlet.framework import version as framework_version
from evlet.instances import load_runtime
from support_data import forget, installed_distributions

ADMIN = User(1, 'admin', 'admin')

MODELS = '''from evlet import Integer, Activity, Model, Rule, State, Text{imports}

RULES = {{'admin': Rule(('read', 'create', 'update', 'delete'))}}
{child}

class Employee(Model):
    permissions = RULES
    full_name = Text(required=True, max_length=120)
{employee}

class LeaveApplication(Model):
    permissions = RULES
    docstate = State(State.Step('draft'), State.Step('confirmed', lock=True, release=True),
                     rules=(State.Move('draft', 'confirmed', 'Confirm', key='confirm'),))
    employee = Text(required=True)
    days = Integer(default=0)
    reason = Text()

    class Meta:
        activity = Activity(tamper_evident=True)
'''

DEPENDENT = """    class Dependent(Child):
        full_name = Text(required=True, max_length=120)
        age = Integer()

    dependents = Table(Dependent)
"""


def write_models(root, *, employee='', child='', imports=''):
    models = root / 'apps/people/models'
    for path in models.glob('*.py'):
        path.unlink()
    (models / '__init__.py').write_text('')
    (models / 'hr.py').write_text(MODELS.format(employee=employee, child=child, imports=imports))


def runtime(root):
    forget('people')
    app = load_runtime(root, 'acme')
    app.initialize()
    return app


@pytest.fixture(scope='module')
def _people(tmp_path_factory):
    """The people app installed on acme, with an employee and a confirmed leave application (hashed activity)."""
    import importlib
    folder = tmp_path_factory.mktemp('people')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(importlib.import_module('evlet.cli.setup'), 'create_environment', lambda root, framework: (root / '.venv').mkdir())
        patch.setattr(importlib.import_module('importlib.metadata'), 'packages_distributions', installed_distributions)
        root = setup(folder / 'project').resolve()
        create_app(root, 'people')
        write_models(root)
        create_instance(root, 'acme')
        install(root, 'acme', app_name='people', trust=True)
        app = runtime(root)
        with app.business.context(ADMIN) as context:
            employee = context.create(app.registry.models['employee'], full_name='Mariam')['id']
            leave = context.create(app.registry.models['leaveapplication'], employee='Mariam', days=3, reason='Annual')['id']
            context.move(app.registry.models['leaveapplication'], leave, 'confirm')
        app.database.close()
    forget('people')
    return root, employee, leave


@pytest.fixture
def people(tmp_path, monkeypatch, environment_stub, _people):
    template, employee, leave = _people
    root = tmp_path / 'project'
    shutil.copytree(template, root, symlinks=True)
    monkeypatch.chdir(root)
    yield root.resolve(), employee, leave
    forget('people')


def database_bytes(root):
    path = root / 'instances/acme/data/database.sqlite3'
    return path.read_bytes(), sorted(item.name for item in path.parent.iterdir())


def test_plan_names_each_difference_writes_nothing_and_its_suggestion_migrates(people, capsys):
    project, employee, leave = people
    write_models(project, employee="    nationality = Text(default='AE')\n" + DEPENDENT, imports=', Child, Table')
    with pytest.raises(SchemaError) as error:
        install(project, 'acme', trust=True)
    assert 'employee.nationality: field is in the models but not in the migrations' in str(error.value)
    assert 'employee_dependents: model is in the models but not in the migrations' in str(error.value)
    before = database_bytes(project)
    lock = (project / 'instances/acme/apps.lock').read_text()

    main(['migrate', 'acme', '--plan', '--trust'])
    output = capsys.readouterr().out
    assert 'plan only; nothing was written' in output
    assert f'Planned with Evlet {framework_version()}' in output
    assert 'employee.nationality: field is in the models but not in the migrations' in output
    assert "AddTable('employee', 'dependents', Dependent)" in output
    assert "AddField('employee', 'nationality', Text(default='AE'))" in output
    assert 'apps/people/migrations/m0001_changes.py' in output
    assert database_bytes(project) == before
    assert (project / 'instances/acme/apps.lock').read_text() == lock

    main(['makemigration', 'people', '--instance', 'acme', '--name', 'dependents', '--trust'])
    written = project / 'apps/people/migrations/m0001_dependents.py'
    assert 'Wrote' in capsys.readouterr().out and "'0001_dependents'" in written.read_text()
    assert database_bytes(project) == before

    main(['migrate', 'acme', '--trust'])
    assert 'Applied migrations: people 0001_dependents' in capsys.readouterr().out
    main(['migrate', 'acme', '--plan', '--trust'])
    assert 'The migrations produce the current models.' in capsys.readouterr().out

    app = runtime(project)
    try:
        employees, leaves = app.registry.models['employee'], app.registry.models['leaveapplication']
        with app.business.context(ADMIN) as context:
            assert context.get(employees, employee).nationality == 'AE'
            context.update(employees, employee, children={'dependents': [{'full_name': 'Omar', 'age': 7}]})
        with app.database.transaction() as tx:
            rows = tx.connection.execute('SELECT evlet_owner, full_name, age FROM employee_dependents').fetchall()
        assert [tuple(row) for row in rows] == [(employee, 'Omar', 7)]
        with app.business.context(ADMIN) as context:
            assert (context.get(leaves, leave).docstate, context.get(leaves, leave).reason) == ('confirmed', 'Annual')
    finally:
        app.database.close()
    main(['activity', 'verify', 'acme'])
    assert 'no breaks' in capsys.readouterr().out


def test_plan_suggests_a_rename_and_flags_removals(people, capsys):
    project, _, _ = people
    text = (project / 'apps/people/models/hr.py').read_text()
    (project / 'apps/people/models/hr.py').write_text(text.replace('    reason = Text()\n', '    purpose = Text()\n'))
    main(['migrate', 'acme', '--plan', '--trust'])
    output = capsys.readouterr().out
    assert 'leaveapplication.reason: field is in the migrations but not in the models' in output
    assert "RenameField('leaveapplication', 'reason', 'purpose')" in output
    (project / 'apps/people/models/hr.py').write_text(text.replace('    reason = Text()\n', ''))
    main(['migrate', 'acme', '--plan', '--trust'])
    assert "RetireField('leaveapplication', 'reason')" in capsys.readouterr().out


def test_makemigration_refuses_when_nothing_changed(people, capsys):
    project, _, _ = people
    with pytest.raises(SystemExit):
        main(['makemigration', 'people', '--instance', 'acme', '--trust'])
    assert 'already produce the current models' in capsys.readouterr().err
    assert not (project / 'apps/people/migrations').exists()


def test_migrate_allow_destructive_keeps_a_backup(people, capsys):
    project, _, _ = people
    text = (project / 'apps/people/models/hr.py').read_text()
    (project / 'apps/people/models/hr.py').write_text(text.replace('    reason = Text()\n', ''))
    main(['makemigration', 'people', '--instance', 'acme', '--name', 'retire_reason', '--trust'])
    main(['migrate', 'acme', '--trust'])
    capsys.readouterr()
    (project / 'apps/people/migrations/m0002_drop_reason.py').write_text(
        'from evlet import DropField, Migration\n\nmigration = Migration("0002_drop_reason", DropField("leaveapplication", "reason"))\n')
    with pytest.raises(SystemExit):
        main(['migrate', 'acme', '--trust'])
    assert '--allow-destructive' in capsys.readouterr().err
    main(['migrate', 'acme', '--trust', '--allow-destructive'])
    output = capsys.readouterr().out
    assert 'Applied migrations: people 0002_drop_reason' in output and 'Backup: ' in output
    backup = output.split('Backup: ')[1].strip()
    with sqlite3.connect(backup) as connection:
        assert connection.execute('SELECT reason FROM leaveapplication').fetchall() == [('Annual',)]
    with sqlite3.connect(project / 'instances/acme/data/database.sqlite3') as connection:
        assert 'reason' not in {row[1] for row in connection.execute('PRAGMA table_info(leaveapplication)')}


def test_makemigration_writes_delete_model_for_a_removed_model(people, capsys):
    project, employee, _ = people
    app = runtime(project)
    try:
        # An attachment file on the instance, under the model that goes.
        with app.database.transaction() as tx:
            app.business.storage.add(tx, 'employee', employee, 'cv.txt', b'curriculum')
        stored = [item for item in app.business.storage.root.iterdir() if len(item.name) == 64]
        assert len(stored) == 1
    finally:
        app.database.close()
    text = (project / 'apps/people/models/hr.py').read_text()
    start = text.index('class Employee(Model):')
    (project / 'apps/people/models/hr.py').write_text(text[:start] + text[text.index('class LeaveApplication'):])
    main(['makemigration', 'people', '--instance', 'acme', '--name', 'remove_employee', '--trust'])
    output = capsys.readouterr().out
    assert 'Warning: it deletes a removed model with all of its records' in output
    written = (project / 'apps/people/migrations/m0001_remove_employee.py').read_text()
    assert "    DeleteModel('employee'),\n" in written
    assert "# WARNING employee: DeleteModel deletes the model's records, attachments, activity, comments and settings for good." in written
    with pytest.raises(SystemExit):
        main(['migrate', 'acme', '--trust'])
    assert 'DeleteModel deletes stored data' in capsys.readouterr().err
    assert stored[0].exists()
    main(['migrate', 'acme', '--trust', '--allow-destructive'])
    output = capsys.readouterr().out
    assert 'Applied migrations: people 0001_remove_employee' in output and 'Backup: ' in output
    assert not stored[0].exists()
    with sqlite3.connect(project / 'instances/acme/data/database.sqlite3') as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert 'employee' not in tables and 'leaveapplication' in tables
        assert connection.execute("SELECT COUNT(*) FROM evlet_attachments WHERE model = 'employee'").fetchone() == (0,)
    main(['migrate', 'acme', '--plan', '--trust'])
    assert 'The migrations produce the current models.' in capsys.readouterr().out

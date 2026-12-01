"""evlet install and evlet migrate on real projects: trust, dependencies, migrations, recovery and the instance lock."""

import gc
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys

import pytest

from evlet import AppDefinition, User
from evlet.cli.app import create_app
from evlet.cli.instance import create_instance
from evlet.cli.install import install
from evlet.cli.project import instance_guard
from evlet.instances import database_state, read_lock
from evlet.packages import read_package, resolve_packages
from support import http
from support_cli import add_dependency, change_model, forget, runtime


def legacy_app(root, name):
    return create_app(root, name, legacy=True)


def test_untrusted_install_and_static_metadata_run_no_app_code(project, tmp_path):
    marker = tmp_path / 'executed'
    hooks = project / 'apps/notes/notes/hooks.py'
    hooks.write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\nraise RuntimeError("do not import")\n')
    with pytest.raises(ValueError, match='explicit trust'):
        install(project, 'acme', app_name='notes')
    assert read_package(project / 'apps/notes').name == 'notes'
    assert resolve_packages(project, ['notes'])[0].name == 'notes'
    assert not marker.exists() and not (project / 'instances/acme/data').exists()


def test_two_instances_of_one_app_keep_separate_records_files_and_queues(installed):
    hooks = installed / 'apps/notes/notes/hooks.py'
    hooks.write_text('''from evlet import AppDefinition, Task
from .models import models, NotesItem
from .migrations import migrations

def rename(tx, context, payload):
    tx.update(NotesItem, payload['id'], title='Completed job')

app = AppDefinition(models=models, migrations=migrations, tasks=(Task('notes_rename', rename),))
''')
    install(installed, 'acme', trust=True)
    create_instance(installed, 'beta')
    install(installed, 'beta', app_name='notes', trust=True)
    first, second = runtime(installed), runtime(installed, 'beta')
    model = first.registry.models['notesitem']
    record = first.database.create(model, title='Only Acme')
    assert second.database.count(second.registry.models['notesitem']) == 0
    with first.database.transaction() as tx:
        file_id = first.business.storage.add(tx, 'notesitem', record.id, 'private.txt', b'private bytes')
        row = tx.connection.execute('SELECT * FROM evlet_attachments WHERE id=?', (file_id,)).fetchone()
        assert first.business.storage.read(row) == b'private bytes'
        with pytest.raises(Exception):
            second.business.storage.read(row)
    assert first.business.storage.root != second.business.storage.root
    assert first.business.auth.database.path != second.business.auth.database.path
    with first.database.transaction() as tx:
        assert first.business.jobs.enqueue(tx, 'notes_rename', {'id': record.id}, target=(model, record.id)).state == 'queued'
    assert first.business.jobs.run_one() and first.database.get(model, record.id).title == 'Completed job'
    assert not second.business.jobs.run_one()
    # Each instance has its own name and application id.
    one, two = (http(app, 'GET', '/api/auth/session')[1]['application'] for app in (first, second))
    assert (one['name'], two['name']) == ('Acme', 'Beta') and not one['playground'] and one['id'] != two['id']
    assert http(runtime(installed), 'GET', '/api/auth/session')[1]['application']['id'] == one['id']


def test_a_second_app_keeps_records_and_backs_up_first(installed):
    app = runtime(installed)
    app.database.create(app.registry.models['notesitem'], title='Keep me')
    legacy_app(installed, 'crm')
    result = install(installed, 'acme', app_name='crm', trust=True)
    app = runtime(installed)
    assert set(app.registry.models) == {'notesitem', 'crmitem'}
    assert app.database.list(app.registry.models['notesitem'])[0].title == 'Keep me'
    assert Path(result['backup']).is_file() and set(read_lock(installed / 'instances/acme')['apps']) == {'notes', 'crm'}


def test_dependencies_install_local_apps_first_and_refuse_missing_or_circular_ones(project):
    legacy_app(project, 'crm')
    add_dependency(project, 'notes', 'missing_evlet_test_dependency>=1')
    with pytest.raises(ValueError, match='Missing dependency'):
        install(project, 'acme', app_name='notes', trust=True)
    assert not (project / 'instances/acme/data').exists()
    (project / 'apps/notes/pyproject.toml').write_text((project / 'apps/notes/pyproject.toml').read_text()
                                                       .replace('"missing_evlet_test_dependency>=1"', '"crm>=0.1"'))
    add_dependency(project, 'crm', 'notes>=0.1')
    with pytest.raises(ValueError, match='Circular'):
        install(project, 'acme', app_name='notes', trust=True)
    (project / 'apps/crm/pyproject.toml').write_text((project / 'apps/crm/pyproject.toml').read_text().replace(', "notes>=0.1"', ''))
    assert install(project, 'acme', app_name='notes', trust=True)['apps'] == ['crm', 'notes']
    assert set(runtime(project).registry.models) == {'crmitem', 'notesitem'}


def test_a_model_change_needs_its_migration_and_keeps_the_data(installed):
    app = runtime(installed)
    app.database.create(app.registry.models['notesitem'], title='Original')
    path = installed / 'instances/acme/data/backups'
    before = list(path.glob('*'))
    unchanged = install(installed, 'acme')
    assert unchanged['backup'] is None and unchanged['migrations'] == [] and list(path.glob('*')) == before
    change_model(installed)
    with pytest.raises(ValueError, match='differs from apps.lock'):
        runtime(installed)
    assert len(install(installed, 'acme', trust=True)['migrations']) == 1
    app = runtime(installed)
    record = app.database.list(app.registry.models['notesitem'])[0]
    assert record.title == 'Original' and record.done is False


def test_a_failed_migration_keeps_the_database_lock_and_files(installed):
    app = runtime(installed)
    item = app.database.create(app.registry.models['notesitem'], title='Do not lose me')
    path = installed / 'instances/acme'
    before = (path / 'apps.lock').read_bytes()
    change_model(installed, fail=True)
    with pytest.raises(ValueError, match='Migrations do not match'):
        install(installed, 'acme', trust=True)
    assert (path / 'apps.lock').read_bytes() == before and not (path / '.install-journal.json').exists()
    with sqlite3.connect(path / 'data/database.sqlite3') as connection:
        assert connection.execute('SELECT title FROM notesitem WHERE id=?', (item.id,)).fetchone()[0] == 'Do not lose me'
        assert 'done' not in [row[1] for row in connection.execute('PRAGMA table_info(notesitem)')]


def test_two_apps_append_migrations_in_the_order_they_ran(installed):
    legacy_app(installed, 'crm')
    install(installed, 'acme', app_name='crm', trust=True)
    change_model(installed)
    install(installed, 'acme', trust=True)
    app = runtime(installed)
    assert 'done' in app.registry.models['notesitem'].__fields__
    with app.database.transaction() as tx:
        names = [row[0] for row in tx.connection.execute('SELECT name FROM evlet_migrations ORDER BY position')]
    assert names == ['app5_notes__0001_initial', 'app3_crm__0001_initial', 'app5_notes__0002_done']


def test_install_closes_its_connections_without_garbage_collection(installed):
    gc.collect()
    gc.disable()
    try:
        app = runtime(installed)
        record = app.database.create(app.registry.models['notesitem'], title='No implicit cleanup')
        app.database.close()
        change_model(installed)
        install(installed, 'acme', trust=True)
        app = runtime(installed)
        assert app.database.get(app.registry.models['notesitem'], record.id).title == 'No implicit cleanup'
        app.database.close()
    finally:
        gc.enable()
        gc.collect()


def test_a_commit_interrupted_between_database_and_lock_is_finished_by_the_next_install(project, monkeypatch):
    import evlet.cli.install as installer
    original = installer.atomic_json

    def fail_lock(path, value):
        if path.name == 'apps.lock':
            raise OSError('simulated disk failure')
        original(path, value)
    monkeypatch.setattr(installer, 'atomic_json', fail_lock)
    with pytest.raises(OSError, match='disk failure'):
        install(project, 'acme', app_name='notes', trust=True)
    with pytest.raises(ValueError, match='Interrupted'):
        runtime(project)
    monkeypatch.setattr(installer, 'atomic_json', original)
    assert install(project, 'acme', trust=True)['apps'] == ['notes']
    assert read_lock(project / 'instances/acme') == database_state(project / 'instances/acme/data/database.sqlite3')
    assert runtime(project).registry.models['notesitem']


def test_an_install_interrupted_before_the_database_is_published_starts_over(project, monkeypatch):
    import evlet.cli.install as installer
    original = installer.os.replace

    def fail_database(source, target):
        if Path(target).name == 'database.sqlite3':
            raise OSError('simulated failure before publish')
        return original(source, target)
    monkeypatch.setattr(installer.os, 'replace', fail_database)
    with pytest.raises(OSError, match='before publish'):
        install(project, 'acme', app_name='notes', trust=True)
    monkeypatch.setattr(installer.os, 'replace', original)
    install(project, 'acme', app_name='notes', trust=True)
    assert runtime(project).registry.models['notesitem']


def test_a_failed_first_install_publishes_no_database(project):
    (project / 'apps/notes/notes/hooks.py').write_text('raise ValueError("invalid app registration")\n')
    with pytest.raises(ValueError, match='invalid app registration'):
        install(project, 'acme', app_name='notes', trust=True)
    assert not (project / 'instances/acme/data/database.sqlite3').exists() and not (project / 'instances/acme/files').exists()
    assert read_lock(project / 'instances/acme') == {'apps': {}}


@pytest.mark.parametrize('change', ['serving', 'symlink'])
def test_install_refuses_a_served_instance_or_a_redirected_data_folder(project, tmp_path, change):
    if change == 'serving':
        with instance_guard(project / 'instances/acme', serving=True), pytest.raises(ValueError, match='in use'):
            install(project, 'acme', app_name='notes', trust=True)
        assert not (project / 'instances/acme/data').exists()
    else:
        outside = tmp_path / 'outside'
        outside.mkdir()
        (project / 'instances/acme/data').symlink_to(outside, target_is_directory=True)
        with pytest.raises(ValueError, match='symbolic link'):
            install(project, 'acme', app_name='notes', trust=True)
        assert not list(outside.iterdir())


def test_a_lock_that_disagrees_with_the_database_fails_closed(installed):
    path = installed / 'instances/acme/apps.lock'
    value = json.loads(path.read_text())
    value['apps']['notes']['version'] = '99.0'
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='differs from apps.lock'):
        runtime(installed)


def test_permissions_and_schedules_register_without_running_jobs(project):
    (project / 'apps/notes/notes/hooks.py').write_text('''from evlet import AppDefinition, Rule, Schedule, Task
from .models import models, NotesItem
from .migrations import migrations

app = AppDefinition(models=models, migrations=migrations, permissions={('viewer', NotesItem): Rule(operations=())},
    tasks=(Task("notes_task", lambda tx, context, payload: None),), schedules=(Schedule("notes_hourly", "notes_task", 3600),))
''')
    install(project, 'acme', app_name='notes', trust=True)
    install(project, 'acme', trust=True)
    app = runtime(project)
    assert not app.business.policy.allows(User(1, 'read', 'viewer'), app.registry.models['notesitem'], 'read')
    with app.database.transaction() as tx:
        assert tx.connection.execute("SELECT COUNT(*) FROM evlet_schedules WHERE name<>'evlet_unsaved_purge'").fetchone()[0] == 1
        assert tx.connection.execute('SELECT COUNT(*) FROM evlet_jobs').fetchone()[0] == 0
    # AppDefinition(actions=...) was removed with Action(...): actions are @action on the model.
    with pytest.raises(TypeError):
        AppDefinition(actions=())


def test_registration_reads_source_not_stale_bytecode_with_the_same_timestamp(project):
    import py_compile
    file = project / 'apps/notes/notes/models/__init__.py'
    py_compile.compile(str(file), doraise=True)
    before = file.stat()
    file.write_text(file.read_text().replace("label = 'Item'", "label = 'Note'"))
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    install(project, 'acme', app_name='notes', trust=True)
    assert runtime(project).registry.ui_schema()['models'][0]['label'] == 'Note'


HELPER_HOOKS = '''from evlet import AppDefinition, Task
from .models import models, NotesItem
from .migrations import migrations


def task(module):
    def work(tx, context, payload):
        from importlib import import_module
        tx.update(NotesItem, payload['id'], title=import_module('notes.' + module).title())
    return Task('notes_' + module.replace('.', '_'), work, max_attempts=1)


app = AppDefinition(models=models, migrations=migrations, tasks=tuple(task(name) for name in (
    'stale', 'sourceless', 'pkg.stale', 'pkg.sourceless', 'space.stale', 'space.sourceless')))
'''


def test_late_app_imports_load_source_never_stale_or_sourceless_bytecode(project):
    """A module that tasks import after install runs from its source, in a plain, package or namespace folder."""
    import py_compile
    package = project / 'apps/notes/notes'
    (package / 'hooks.py').write_text(HELPER_HOOKS)
    for folder in (package / 'pkg', package / 'space'):
        folder.mkdir()
    (package / 'pkg/__init__.py').write_text('')
    for folder in (package, package / 'pkg', package / 'space'):
        stale = folder / 'stale.py'
        stale.write_text("def title():\n    return 'Before'\n")
        py_compile.compile(str(stale), doraise=True)
        before = stale.stat()
        stale.write_text("def title():\n    return 'After!'\n")
        os.utime(stale, ns=(before.st_atime_ns, before.st_mtime_ns))
    install(project, 'acme', app_name='notes', trust=True)
    locked = read_package(project / 'apps/notes').locked()
    for folder in (package, package / 'pkg', package / 'space'):
        source = folder / 'sourceless.py'
        source.write_text("def title():\n    return 'Untracked bytecode'\n")
        py_compile.compile(str(source), cfile=str(folder / 'sourceless.pyc'), doraise=True)
        source.unlink()
    assert read_package(project / 'apps/notes').locked() == locked
    app = runtime(project)
    model = app.registry.models['notesitem']
    for module in ('stale', 'sourceless', 'pkg.stale', 'pkg.sourceless', 'space.stale', 'space.sourceless'):
        assert 'notes.' + module not in sys.modules
        record = app.database.create(model, title='Original')
        with app.database.transaction() as tx:
            receipt = app.business.jobs.enqueue(tx, 'notes_' + module.replace('.', '_'), {'id': record.id}, target=(model, record.id))
        assert app.business.jobs.run_one()
        with app.database.transaction() as tx:
            state = tx.connection.execute('SELECT state,error FROM evlet_jobs WHERE id=?', (receipt.id,)).fetchone()
        if module.endswith('sourceless'):
            assert (state['state'], state['error'], app.database.get(model, record.id).title) == ('failed', 'ModuleNotFoundError', 'Original')
        else:
            assert (state['state'], app.database.get(model, record.id).title) == ('succeeded', 'After!')


def test_the_source_policy_leaves_unrelated_packages_alone(installed, tmp_path, monkeypatch):
    import importlib
    import py_compile
    runtime(installed)
    package = tmp_path / 'unmanaged_package'
    package.mkdir()
    (package / '__init__.py').write_text('')
    helper = package / 'helper.py'
    helper.write_text("value = 'ordinary dependency'\n")
    py_compile.compile(str(helper), cfile=str(package / 'helper.pyc'), doraise=True)
    helper.unlink()
    monkeypatch.syspath_prepend(str(tmp_path))
    assert importlib.import_module('unmanaged_package.helper').value == 'ordinary dependency'


def test_app_root_helpers_are_not_importable_during_registration(project):
    helper = project / 'apps/notes/outside_lock_helper.py'
    helper.write_text('value = 1\n')
    hooks = project / 'apps/notes/notes/hooks.py'
    hooks.write_text('import outside_lock_helper\n' + hooks.read_text())
    with pytest.raises(ValueError, match='outside_lock_helper'):
        install(project, 'acme', app_name='notes', trust=True)
    assert str(helper.parent) not in sys.path


def test_a_moved_project_keeps_its_data_and_an_absolute_legacy_lock_is_rewritten(installed, tmp_path):
    from contextlib import closing
    from evlet.cli.project import atomic_json, json_text
    app = runtime(installed)
    app.database.create(app.registry.models['notesitem'], title='Portable')
    app.database.close()
    path = installed / 'instances/acme'
    assert read_lock(path)['apps']['notes']['source'] == 'apps/notes'
    moved = shutil.copytree(installed, tmp_path / 'moved')
    forget()
    other = runtime(moved)
    assert other.database.list(other.registry.models['notesitem'])[0].title == 'Portable'
    other.database.close()
    # A lock from before relative sources still loads, and the next migrate rewrites it without asking for trust.
    old = read_lock(path)
    old['apps']['notes']['source'] = '/previous/machine/project/apps/notes'
    atomic_json(path / 'apps.lock', old)
    with closing(sqlite3.connect(path / 'data/database.sqlite3')) as connection:
        connection.execute('UPDATE evlet_installed_apps SET manifest=? WHERE id=1', (json_text(old),))
        connection.commit()
    forget()
    assert runtime(installed).registry.models['notesitem']
    install(installed, 'acme', confirm=lambda message: pytest.fail('Relocation alone must not request trust'))
    assert read_lock(path)['apps']['notes']['source'] == 'apps/notes'

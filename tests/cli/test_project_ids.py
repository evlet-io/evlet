"""Project ids (project.json), instance ids (evlet_instance), evlet project, and the copied-folder check."""

import json
import shutil
import sqlite3
import subprocess
import sys

import pytest

from evlet import identity
from evlet.cli.backup import backup, restore
from evlet.cli.instance import create_instance
from evlet.cli.install import install
from evlet.cli.main import main
from evlet.cli.project import instance_guard
from evlet.instances import check_identity, instance_identity, load_runtime, read_project
from support import http
from support_cli import SUBPROCESS_ENV


def text_id(value):
    assert isinstance(value, str) and len(value) == 13 and value == value.lower()
    assert identity.encode(identity.decode(value)) == value
    return value


def bare(tmp_path):
    root = tmp_path / 'old'
    (root / 'apps').mkdir(parents=True)
    (root / 'instances').mkdir()
    return root


def test_setup_writes_project_json(flat):
    record = json.loads((flat / 'project.json').read_text())
    assert set(record) == {'id', 'created', 'mode'} and record['mode'] == 'development' and record['created'].startswith('20')
    text_id(record['id'])
    assert read_project(flat) == record


def test_an_existing_project_gets_an_id_once_and_an_unwritable_one_still_runs(tmp_path, capsys, monkeypatch):
    root = bare(tmp_path)
    main(['--project', str(root), 'instance', '--list'])
    record = read_project(root)
    assert capsys.readouterr().err.strip() == f'Project id: {record["id"]}'
    main(['--project', str(root), 'instance', '--list'])
    assert capsys.readouterr().err == '' and read_project(root) == record
    import evlet.cli.project as module
    readonly = bare(tmp_path / 'readonly')

    def refuse(path, value):
        raise PermissionError('read only')
    monkeypatch.setattr(module, 'atomic_json', refuse)
    main(['--project', str(readonly), 'instance', '--list'])
    assert capsys.readouterr().err == '' and read_project(readonly) is None


def test_an_invalid_project_json_is_refused_by_project_and_noted_by_the_others(flat, capsys):
    (flat / 'project.json').write_text(json.dumps({'id': 'not an id', 'created': 'x', 'mode': 'development'}))
    with pytest.raises(SystemExit):
        main(['--project', str(flat), 'project'])
    assert 'project.json must hold' in capsys.readouterr().err
    main(['--project', str(flat), 'instance', '--list'])
    captured = capsys.readouterr()
    assert captured.out.startswith('acme\t') and 'project.json must hold' in captured.err


def test_an_instance_id_is_made_once_and_kept_by_migrate_backup_and_restore(flat, capsys):
    found = instance_identity(flat / 'instances/acme')
    text_id(found['id'])
    assert found['name'] == 'acme' and found['created'] > 0
    main(['--project', str(flat), 'instance', '--list'])
    assert capsys.readouterr().out.strip() == f'acme\tnotes\t{found["id"]}'
    install(flat, 'acme', trust=True)
    assert instance_identity(flat / 'instances/acme') == found
    restore(flat, 'acme', backup(flat, 'acme')[0])
    assert instance_identity(flat / 'instances/acme') == found


def test_the_project_command_lists_ids_and_switches_mode_and_project_id(flat, capsys):
    create_instance(flat, 'empty')
    main(['--project', str(flat), 'project'])
    out = capsys.readouterr().out
    before = read_project(flat)
    acme = instance_identity(flat / 'instances/acme')['id']
    assert f'Project id: {before["id"]}\n' in out and 'Mode: development\n' in out and 'Endpoint: none\n' in out
    assert f'  acme   {acme}\n' in out and 'empty  no id yet' in out
    main(['--project', str(flat), 'project', 'mode', 'production'])
    assert read_project(flat)['mode'] == 'production' and read_project(flat)['id'] == before['id']
    main(['--project', str(flat), 'project', 'new-id'])
    after = read_project(flat)
    assert after['id'] != before['id'] and after['mode'] == 'production' and f'(was {before["id"]})' in capsys.readouterr().out
    assert instance_identity(flat / 'instances/acme')['id'] == acme
    with pytest.raises(SystemExit):
        main(['--project', str(flat), 'instance', 'new-id', 'empty'])
    assert 'no database yet' in capsys.readouterr().err


def test_a_copied_instance_refuses_to_serve_until_it_gets_a_new_id(flat, capsys):
    shutil.copytree(flat / 'instances/acme', flat / 'instances/copy', ignore=shutil.ignore_patterns('.evlet.lock'))
    config = flat / 'instances/copy/config.py'
    config.write_text(config.read_text().replace("name='acme'", "name='copy'"))
    original = instance_identity(flat / 'instances/acme')
    assert instance_identity(flat / 'instances/copy') == original
    check_identity(flat, 'acme')  # the original keeps serving
    with pytest.raises(ValueError, match='evlet instance new-id copy'):
        load_runtime(flat, 'copy', serving=True)
    # Other commands on the copy still work, so it can be inspected and fixed.
    load_runtime(flat, 'copy').database.close()
    main(['--project', str(flat), 'project'])
    assert 'a copied folder; run evlet instance new-id copy' in capsys.readouterr().out
    with instance_guard(flat / 'instances/copy', serving=True), pytest.raises(SystemExit):
        main(['--project', str(flat), 'instance', 'new-id', 'copy'])
    capsys.readouterr()
    main(['--project', str(flat), 'instance', 'new-id', 'copy'])
    assert f'(was {original["id"]})' in capsys.readouterr().out
    copied = instance_identity(flat / 'instances/copy')
    assert copied['id'] != original['id'] and copied['name'] == 'copy' and instance_identity(flat / 'instances/acme') == original
    load_runtime(flat, 'copy', serving=True).database.close()


def test_an_older_database_gets_an_id_when_it_migrates(flat):
    database = flat / 'instances/acme/data/database.sqlite3'
    connection = sqlite3.connect(database)
    connection.execute('DROP TABLE evlet_instance')
    connection.execute("DELETE FROM evlet_framework_migrations WHERE name IN ('0018_instance_id', '0019_hosts', '0021_sites', '0022_manage_sites', '0023_cloud_origin', '0024_key_expiry', '0025_no_calculation_versions')")
    lock = json.loads((flat / 'instances/acme/apps.lock').read_text())
    lock['evlet']['schema'] = '0017_prompt_tickets'
    (flat / 'instances/acme/apps.lock').write_text(json.dumps(lock))
    connection.execute('UPDATE evlet_installed_apps SET manifest = ?', (json.dumps(lock),))
    connection.commit()
    connection.close()
    assert instance_identity(flat / 'instances/acme') is None
    with pytest.raises(ValueError, match='evlet migrate acme'):
        load_runtime(flat, 'acme')
    assert install(flat, 'acme', trust=True)['framework'] == ['0018_instance_id', '0019_hosts', '0021_sites', '0022_manage_sites', '0023_cloud_origin', '0024_key_expiry', '0025_no_calculation_versions']
    found = instance_identity(flat / 'instances/acme')
    assert text_id(found['id']) and found['name'] == 'acme'


def test_an_application_outside_a_project_has_an_unnamed_id(tmp_path):
    from evlet import Application, Database, Model, Registry, Text
    from evlet.framework import instance_identity as identity_of

    class Note(Model):
        title = Text()
    database = Database(tmp_path / 'app.sqlite3', Registry(Note))
    Application(database).initialize()
    with database.transaction() as tx:
        found = identity_of(tx.connection)
    database.close()
    assert text_id(found['id']) and found['name'] is None


def test_controls_shows_the_ids_to_admins_only(flat):
    from evlet import User
    app = load_runtime(flat, 'acme')
    try:
        app.initialize()
        state = app.business.controls.state(User(1, 'admin', 'admin'), {'type': 'http', 'headers': [], 'client': ('127.0.0.1', 1)})['instance']
        assert state['id'] == instance_identity(flat / 'instances/acme')['id'] and state['project'] == read_project(flat)['id']
        # Signed out, and on the pages anyone can open: never.
        for path in ('/api/_controls/state', '/health', '/api/auth/me', '/'):
            _, payload, _ = http(app, 'GET', path)
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            assert state['id'].encode() not in body and state['project'].encode() not in body
    finally:
        app.database.close()


@pytest.mark.slow
def test_the_project_command_in_a_real_process(flat):
    result = subprocess.run([sys.executable, '-m', 'evlet', '--project', str(flat), 'project'], capture_output=True, text=True,
                            env=SUBPROCESS_ENV, timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f'Project id: {read_project(flat)["id"]}\n')

"""The project endpoint in this process (docs/operations/project-endpoint.md): project.db and the operation log, the
project mode, the operate and develop tools for the owner and MCP clients, approvals, the file tools, tests_run, app
updates from Git and evlet setup --endpoint. Real SQLite throughout; the instances are not started here."""

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from evlet.cli import core, endpoint, oplog
from evlet.cli.main import main
from evlet.cli.project import atomic_json, set_project_mode
from evlet.cli.project_tools import ALWAYS_ASK, PRODUCTION_REFUSAL, TIERS
from evlet.instances import read_project
from support import PASSWORD, client, http
from support_cli import approve, commit_all, connect, copy_project, free_port, git, pending, template, tool, tool_result

DEVELOP = {'files_list', 'file_read', 'file_write', 'file_delete', 'app_create', 'app_fetch', 'makemigration', 'migrate',
           'build', 'tests_run', 'instance_create', 'controls_override_set', 'settings_set',
           'site_files_write', 'site_publish', 'site_rollback'}


def with_endpoint(root):
    endpoint.create(root, port=8000)
    endpoint.set_owner_password(root, PASSWORD)


@pytest.fixture(scope='module')
def _endpoint_project(tmp_path_factory):
    root = template(tmp_path_factory, 'endpoint', legacy=False, install=True)
    with_endpoint(root)
    return root


@pytest.fixture
def runtime(tmp_path, _endpoint_project):
    """The endpoint Application of a copy of the flat project, answering on 127.0.0.1:8000 like the other ASGI tests."""
    root = copy_project(_endpoint_project, tmp_path / 'project')
    _, served = endpoint.application(root)
    served.app.initialize()
    yield served
    served.wait()
    served.app.database.close()


def set_mode(root, mode, **extra):
    """Write project.json's mode as evlet project mode does once its checks pass."""
    atomic_json(root / 'project.json', {**read_project(root), 'mode': mode, **extra})


def services(app, token):
    return {item['name'] for item in tool(app, token, 'list_services', {})['structuredContent']['services']}


def test_without_an_endpoint_nothing_is_logged(flat, capsys):
    assert not oplog.exists(flat) and not (flat / '.evlet/endpoint.json').exists()
    assert core.backup_create(flat, 'acme').ok and not oplog.exists(flat)
    main(['--project', str(flat), 'project'])
    assert 'Endpoint: none\n' in capsys.readouterr().out


def test_project_db_holds_credentials_and_an_append_only_operation_log(flat, capsys):
    assert endpoint.create(flat) is True and endpoint.create(flat) is False
    settings = endpoint.read_settings(flat)
    assert oplog.exists(flat) and settings['port'] == endpoint.DEV_PORT and settings['instances'] == {'acme': 8000}
    # The CLI's lifecycle functions append to the log once project.db exists.
    outcome = core.backup_create(flat, 'acme')
    with pytest.raises(ValueError):
        core.backup_restore(flat, 'acme', 'missing.sqlite3', yes=True)
    rows = oplog.operations(flat)
    assert [(row['kind'], row['result'], row['origin']) for row in rows] == [('backup_restore', 'failed', 'cli'), ('backup_create', 'ok', 'cli')]
    assert rows[1]['instance'] == 'acme' and rows[1]['output'] == list(outcome.messages) and rows[1]['before'] == outcome.before
    assert rows[1]['arguments'] == {'instance': 'acme'} and rows[0]['error'] and rows[0]['finished']
    with sqlite3.connect(oplog.database_path(flat)) as connection, pytest.raises(sqlite3.DatabaseError):
        connection.execute('UPDATE operation SET result = ? WHERE id = 1', ('ok',))
    main(['--project', str(flat), 'project'])
    assert 'Endpoint: http://127.0.0.1:7999 (not running' in capsys.readouterr().out
    (flat / '.evlet/endpoint.json').write_text('{"port": "x"}')
    with pytest.raises(ValueError, match='must hold'):
        endpoint.read_settings(flat)


def test_production_needs_a_public_host_and_two_step_sign_in(flat):
    from evlet import qb
    from evlet.writes import shell_transaction
    endpoint.create(flat)
    with pytest.raises(ValueError, match='no public host'):
        set_project_mode(flat, 'production')
    endpoint.create(flat, host='project.example.com')
    with pytest.raises(ValueError, match='two-step sign-in'):
        set_project_mode(flat, 'production')
    assert read_project(flat)['mode'] == 'development' and not endpoint.two_step_ready(flat)
    with shell_transaction(oplog.database_path(flat)) as connection:
        owner = connection.run(qb.select('evlet_users', 'id').where(username='admin')).one()['id']
        connection.run(qb.update('evlet_user_profile', two_step_secret=b'sealed').where(user_id=owner))
    assert set_project_mode(flat, 'production') and read_project(flat)['mode'] == 'production'
    assert endpoint.url(flat) == 'https://project.example.com'


def test_the_operate_tools_are_owner_only_and_a_restore_asks_first(runtime):
    project, app = runtime.root, runtime.app
    status, data, _ = http(app, 'GET', '/api/_services/project_status')
    assert status == 401 and 'acme' not in json.dumps(data)
    owner = client(app)
    status, data, _ = owner('GET', '/api/_services/project_status')
    assert status == 200 and data['id'] == read_project(project)['id'] and data['mode'] == 'development'
    assert data['mcp'] == 'http://127.0.0.1:8000/_/mcp' and set(data['tools']) == set(TIERS)
    acme, = data['instances']
    assert acme['name'] == 'acme' and len(acme['id']) == 13 and acme['apps'] == {'notes': '0.1.0'} and acme['status'] == 'stopped'
    status, data, _ = owner('POST', '/api/_tools/execute', {'tool': 'list_services', 'arguments': {}})
    assert {item['name'] for item in data['result']['services']} == set(TIERS) and set(TIERS.values()) == {'operate', 'develop'}
    owner('POST', '/api/_services/backup_create', {'instance': 'acme'})
    runtime.wait()
    backups = owner('GET', '/api/_services/backup_list?instance=acme')[1]['backups']
    # A destructive restore always asks first, and says what is lost.
    status, data, _ = owner('POST', '/api/_services/backup_restore', {'instance': 'acme', 'backup': backups[0]['name']})
    assert status == 422 and 'is lost' in data['fields']['confirm']
    status, data, _ = owner('POST', '/api/_services/backup_restore', {'instance': 'acme', 'backup': '../../secret.key', 'confirm': True})
    assert status == 422 and 'no backup named' in data['fields']['backup']
    status, data, _ = owner('POST', '/api/_services/backup_restore', {'instance': 'acme', 'backup': backups[0]['name'], 'confirm': True})
    assert status == 200 and data['result'] == 'started'
    runtime.wait()
    found = owner('GET', f'/api/_services/operation_status?operation={data["operation"]}')[1]
    assert found['kind'] == 'backup_restore' and found['result'] == 'ok' and found['origin'] == 'portal'
    assert any('restored from' in line for line in found['output'])
    assert [row['kind'] for row in owner('GET', '/api/_services/operation_log')[1]['operations']] == ['backup_restore', 'backup_create']
    assert owner('GET', '/api/_services/instance_logs?instance=acme')[0] == 200
    # In development an app may come from apps/; production takes only the sources in project.json.
    status, data, _ = owner('POST', '/api/_services/app_install', {'instance': 'acme', 'source': 'crm'})
    assert status == 422 and 'no app named crm' in data['fields']['source']
    set_mode(project, 'production', sources=['https://git.example.com/acme/'])
    status, data, _ = owner('POST', '/api/_services/app_install', {'instance': 'acme', 'source': 'https://github.com/someone/crm.git'})
    assert status == 422 and 'https://git.example.com/acme/' in data['fields']['source']


def test_the_portal_page_shows_no_ids_and_answers_only_its_host(runtime):
    served = endpoint.Endpoint(runtime.app, runtime.supervisor)
    status, body, headers = http(served, 'GET', '/', headers={b'accept': b'text/html'})
    assert status == 200 and b"script-src 'self'" in headers[b'content-security-policy'], 'the portal is built by the frontend build'
    assert read_project(runtime.root)['id'].encode() not in body
    assert http(served, 'GET', '/', headers={b'host': b'evil.example'})[0] in (400, 403, 404, 421)
    # The shell's control routes answer only the control token, on loopback.
    assert http(served, 'POST', '/_/project/restart', {'instance': 'acme'})[0] == 404
    token = {b'authorization': b'Bearer ' + endpoint.control_token(runtime.root).encode()}
    assert http(served, 'POST', '/_/project/restart', {'instance': 'acme'}, headers=token, client='10.0.0.5')[0] == 404
    served.runtime = runtime
    status, data, _ = http(served, 'GET', '/_/project/operation?id=999', headers=token)
    assert status == 404 and data == {'error': 'No such operation'}


def test_each_tool_has_a_tier_and_there_is_no_shell_or_mode_tool():
    from evlet.cli.project_tools import endpoints
    endpoints(SimpleNamespace(root=Path('.')))
    assert {name for name, tier in TIERS.items() if tier == 'develop'} == DEVELOP
    assert {'host_add', 'host_remove', 'host_check', 'instance_restart', 'app_update', 'app_install', 'instance_archive',
            'instance_unarchive', 'instance_provision', 'instance_signin_link'} <= \
        {name for name, tier in TIERS.items() if tier == 'operate'}
    assert not [name for name in TIERS if re.search(r'mode|shell|exec|command|run_|records?$', name)]
    assert ALWAYS_ASK == {'app_install', 'app_update_plan', 'app_update', 'evlet_upgrade_plan', 'evlet_upgrade',
                          'backup_restore', 'instance_archive', 'instance_unarchive', 'export_create', 'instance_provision'}
    assert 'instance_delete' not in TIERS  # nothing at any level deletes an instance


def test_mcp_clients_reach_the_tools_as_the_owner_and_the_develop_tier_follows_project_json(runtime):
    project, app = runtime.root, runtime.app
    token, owner = connect(app)
    assert DEVELOP <= services(app, token)
    status = tool_result(tool(app, token, 'call_service', {'service': 'project_status', 'arguments': {}}))
    assert status['id'] == read_project(project)['id'] and status['instances'][0]['name'] == 'acme'
    read = tool_result(tool(app, token, 'call_service', {'service': 'file_read', 'arguments': {'path': 'apps/notes/pyproject.toml'}}))
    assert 'name = "notes"' in read['text']
    # A tool that changes something waits for the owner's approval, then runs as an operation from mcp.
    waiting = tool(app, token, 'call_service', {'service': 'backup_create', 'arguments': {'instance': 'acme'}})
    assert waiting.get('isError') and 'approv' in json.dumps(waiting).lower()
    approve(owner)
    started = tool_result(tool(app, token, 'call_service', {'service': 'backup_create', 'arguments': {'instance': 'acme'}}))
    runtime.wait()
    found = oplog.operation(project, started['operation'])
    assert (found['origin'], found['result'], found['kind']) == ('mcp', 'ok', 'backup_create')
    # The shell switches the mode; the next call follows it. The client has no say.
    set_mode(project, 'production')
    listed = services(app, token)
    assert not DEVELOP & listed and {'project_status', 'app_update', 'host_add'} <= listed
    refused = tool(app, token, 'call_service', {'service': 'file_read', 'arguments': {'path': 'apps/notes/pyproject.toml'}})
    assert refused['isError'] and PRODUCTION_REFUSAL in json.dumps(refused) and '403' in json.dumps(refused)
    status, data, _ = owner('GET', '/api/_services/file_read?path=apps/notes/pyproject.toml')
    assert status == 403 and data['error'] == PRODUCTION_REFUSAL
    status, data, _ = owner('POST', '/api/_services/file_write', {'path': 'apps/notes/x.py', 'text': ''})
    assert status == 403 and not (project / 'apps/notes/x.py').exists()
    assert not DEVELOP & set(owner('GET', '/api/_services/project_status')[1]['tools'])
    set_mode(project, 'development')
    assert DEVELOP <= services(app, token)


def test_production_always_asks_for_the_locked_tools_and_never_ask_holds_for_the_others(runtime):
    project, app = runtime.root, runtime.app
    token, owner = connect(app)
    settings = endpoint.read_settings(project)
    endpoint.save_settings(project, {**settings, 'never_ask': ['backup_create', 'app_update', 'instance_restart', 'file_write']})
    # Development: never_ask is honoured, except for the tools that always ask.
    started = tool_result(tool(app, token, 'call_service', {'service': 'file_write', 'arguments': {'path': 'apps/notes/extra.py', 'text': 'X = 1\n'}}))
    assert started['result'] == 'ok' and (project / 'apps/notes/extra.py').read_text() == 'X = 1\n' and not pending(owner)
    asked = tool(app, token, 'call_service', {'service': 'instance_archive', 'arguments': {'instance': 'acme'}})
    assert asked['isError'] and pending(owner)[0]['summary']['warning'].startswith('Archiving acme')
    approve(owner, False)
    assert (project / 'instances/acme/config.py').is_file()
    set_mode(project, 'production')
    started = tool_result(tool(app, token, 'call_service', {'service': 'backup_create', 'arguments': {'instance': 'acme'}}))
    runtime.wait()
    assert started['result'] == 'started' and not pending(owner)
    # app_update always asks in production, though endpoint.json says never.
    arguments = {'instance': 'acme', 'app': 'notes', 'ref': 'v2'}
    asked = tool(app, token, 'call_service', {'service': 'app_update', 'arguments': arguments})
    assert asked['isError'] and 'approv' in json.dumps(asked).lower()
    waiting, = pending(owner)
    assert waiting['tool'] == 'call_service' and waiting['summary']['service'] == 'app_update' and 'always asks' in waiting['summary']['warning']
    approve(owner)
    ran = tool_result(tool(app, token, 'call_service', {'service': 'app_update', 'arguments': arguments}))
    runtime.wait()
    assert oplog.operation(project, ran['operation'])['result'] == 'failed'  # notes has no Git source; the approval was used
    backup = owner('GET', '/api/_services/backup_list?instance=acme')[1]['backups'][0]['name']
    asked = tool(app, token, 'call_service', {'service': 'backup_restore', 'arguments': {'instance': 'acme', 'backup': backup, 'confirm': True}})
    assert asked['isError'] and 'is lost' in pending(owner)[0]['summary']['warning']



def test_the_plans_run_new_code_so_they_ask_and_are_not_get(runtime):
    """app_update_plan builds an app at any ref and evlet_upgrade_plan stages packages: they are not reads."""
    project, app = runtime.root, runtime.app
    token, owner = connect(app)
    methods = {item.name: item.method for item in app.business.apis}
    assert methods['app_update_plan'] == methods['evlet_upgrade_plan'] == 'POST'
    set_mode(project, 'production')
    asked = tool(app, token, 'call_service', {'service': 'app_update_plan', 'arguments': {'instance': 'acme', 'app': 'notes', 'ref': 'branch'}})
    assert asked['isError'] and pending(owner)[0]['summary']['service'] == 'app_update_plan'
    assert all(row['kind'] != 'app_update_plan' for row in oplog.operations(project, limit=5))  # nothing ran


def test_a_missing_project_json_does_not_unlock_the_develop_tools(runtime):
    project, app = runtime.root, runtime.app
    token, owner = connect(app)
    (project / 'project.json').unlink()
    assert not DEVELOP & services(app, token)
    status, _, _ = owner('POST', '/api/_services/file_write', {'path': 'apps/notes/x.py', 'text': ''})
    assert status == 403 and not (project / 'apps/notes/x.py').exists()


def test_a_child_that_cannot_start_is_tried_again_and_the_watcher_lives_on(runtime):
    from evlet.cli.channel import token
    from evlet.cli.supervisor import Supervisor
    project = runtime.root
    supervisor = Supervisor(project, {'acme': free_port()}, development=False, python=str(project / 'missing-python'), backoff=(0,))
    acme = supervisor.child('acme')
    acme.wanted, acme.next_start = True, 0.0
    supervisor._check(acme)  # the spawn fails (no such program) and must not raise
    assert acme.state == 'restarting' and acme.next_start is not None and 'could not start' in acme.lines[-1]
    assert not [path for path in (project / '.evlet/control').iterdir() if path.name.endswith('.tmp')]
    assert token(project, 'acme') == token(project, 'acme')  # the token written before the spawn is kept

REFUSED_PATHS = ['.venv/bin/python', '.evlet/project.sqlite3', '.evlet/control/acme.token', 'instances/acme/data/database.sqlite3',
                 'instances/acme/secret.key', 'instances/acme/control.key', 'instances/acme/apps.lock', 'project.json', '../outside.py',
                 '/etc/passwd', 'apps/../project.json', 'apps/notes/.git/config', 'apps/notes/.env', 'apps\\notes\\x.py', 'apps/notes//x.py',
                 'instances/other/config.py', 'apps/linked/x.py']


def test_the_file_tools_reach_only_apps_and_the_instance_files(runtime):
    project = runtime.root
    owner = client(runtime.app)
    (project / 'apps/linked').symlink_to(project / 'instances')
    for path in REFUSED_PATHS:
        status, data, _ = owner('GET', '/api/_services/file_read?path=' + path)
        assert status == 422, (path, data)
        status, data, _ = owner('POST', '/api/_services/file_write', {'path': path, 'text': 'x'})
        assert status == 422, (path, data)
    assert oplog.operations(project) == []  # a refused path writes nothing, not even a log row
    status, data, _ = owner('POST', '/api/_services/file_write', {'path': 'apps/notes/tests/test_more.py', 'text': 'def test_more():\n    assert True\n'})
    assert status == 200 and data['result'] == 'ok' and data['bytes'] == 33
    assert owner('GET', '/api/_services/file_read?path=apps/notes/tests/test_more.py')[1]['text'].startswith('def test_more')
    listed = owner('GET', '/api/_services/files_list?path=apps/notes')[1]
    assert 'apps/notes/tests/test_more.py' in listed['files'] and not [item for item in listed['files'] if '/.' in item]
    assert owner('GET', '/api/_services/files_list?path=instances')[1]['files'] == ['instances/acme/config.py']
    assert 'name' in owner('GET', '/api/_services/file_read?path=instances/acme/config.py')[1]['text']
    status, data, _ = owner('POST', '/api/_services/file_write', {'path': 'instances/acme/routes.py', 'text': 'routes = {}\n'})
    assert status == 200 and (project / 'instances/acme/routes.py').read_text() == 'routes = {}\n'
    status, data, _ = owner('POST', '/api/_services/file_delete', {'path': 'instances/acme/config.py'})
    assert data['result'] == 'failed' and 'keeps its config.py' in data['error']
    assert owner('POST', '/api/_services/file_delete', {'path': 'apps/notes/tests/test_more.py'})[1]['result'] == 'ok'
    assert [(row['kind'], row['result'], row['origin']) for row in oplog.operations(project)] == [
        ('file_delete', 'ok', 'portal'), ('file_delete', 'failed', 'portal'), ('file_write', 'ok', 'portal'), ('file_write', 'ok', 'portal')]


def test_instance_create_and_the_archive_tools(runtime):
    from evlet.cli import archives
    project = runtime.root
    owner = client(runtime.app)
    started = owner('POST', '/api/_services/instance_create', {'name': 'beta'})[1]
    runtime.wait()
    assert oplog.operation(project, started['operation'])['result'] == 'ok' and 'beta' in runtime.supervisor.children
    assert 'beta' in endpoint.read_settings(project)['instances']
    # beta has no database yet: no data and no id, so it is not archived.
    started = owner('POST', '/api/_services/instance_archive', {'instance': 'beta'})[1]
    runtime.wait()
    assert 'no database yet' in oplog.operation(project, started['operation'])['error'] and (project / 'instances/beta').is_dir()
    identity = archives.instance_id(project / 'instances/acme')
    started = owner('POST', '/api/_services/instance_archive', {'instance': 'acme', 'reason': 'moved to beta'})[1]
    runtime.wait()
    done = oplog.operation(project, started['operation'])
    assert done['result'] == 'ok' and f'Restore it with: evlet archives restore {identity["id"]}' in done['output']
    assert not (project / 'instances/acme').exists() and not (project / '.evlet/deleted').exists()
    assert 'acme' not in runtime.supervisor.children and 'acme' not in endpoint.read_settings(project)['instances']
    listed = owner('GET', '/api/_services/project_status')[1]['archived']
    assert [(item['archive'], item['name'], item['by'], item['reason']) for item in listed] == [(identity['id'], 'acme', 'portal', 'moved to beta')]
    found, = archives.scan()
    assert found.project == read_project(project)['id'] and (found.content / 'data/backups').is_dir()
    # Back under another name; the id is the same, and a second restore of it is refused.
    started = owner('POST', '/api/_services/instance_unarchive', {'archive': identity['id'][:6], 'name': 'gamma'})[1]
    runtime.wait()
    assert oplog.operation(project, started['operation'])['result'] == 'ok'
    assert archives.instance_id(project / 'instances/gamma')['id'] == identity['id'] and 'gamma' in runtime.supervisor.children
    assert archives.scan() == []


@pytest.mark.slow
def test_tests_run_runs_pytest_in_the_project_environment_with_a_time_limit(flat):
    python = flat / '.venv/bin/python'
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')
    python.chmod(0o755)
    tests = flat / 'apps/notes/tests'
    (tests / 'test_project.py').write_text('def test_passes():\n    assert 1 + 1 == 2\n')
    outcome = core.tests_run(flat, 'notes/tests/test_project.py')
    assert outcome.ok and outcome.value == 0 and any('1 passed' in line for line in outcome.messages)
    (tests / 'test_project.py').write_text('def test_fails():\n    assert 1 + 1 == 3\n')
    outcome = core.tests_run(flat, 'notes/tests/test_project.py')
    assert not outcome.ok and outcome.value == 1 and any('1 failed' in line for line in outcome.messages)
    (tests / 'test_project.py').write_text('import time\n\ndef test_sleeps():\n    time.sleep(60)\n')
    outcome = core.tests_run(flat, 'notes/tests/test_project.py', seconds=1)
    assert not outcome.ok and outcome.value is None and 'was stopped' in outcome.messages[-1]
    with pytest.raises(ValueError, match='relative path'):
        core.tests_run(flat, '../..')


# ---------- app updates from Git ----------

@pytest.fixture
def from_git(flat, tmp_path, monkeypatch):
    """flat, whose notes app is a Git checkout of a bare origin with a v2 tag, and an endpoint (so operations are logged)."""
    monkeypatch.setattr(core, 'GIT_PROTOCOLS', ())  # the test's origin is a local folder
    app = flat / 'apps/notes'
    commit_all(app, 'v1')
    git(app, 'tag', 'v1')
    origin = tmp_path / 'origin.git'
    subprocess.run(['git', 'clone', '--quiet', '--bare', str(app), str(origin)], check=True)
    git(app, 'remote', 'add', 'origin', str(origin))
    work = tmp_path / 'work'
    subprocess.run(['git', 'clone', '--quiet', str(origin), str(work)], check=True)
    readme = work / 'README.md'
    readme.write_text(readme.read_text() + '\nVersion two.\n')
    git(work, 'commit', '--quiet', '-am', 'v2')
    git(work, 'tag', 'v2')
    git(work, 'push', '--quiet', 'origin', 'HEAD:main', 'v2')
    # The committed source is what acme runs.
    core.migrate(flat, 'acme', trust=True)
    endpoint.create(flat)
    return flat, git(app, 'rev-parse', 'HEAD'), git(work, 'rev-parse', 'HEAD')


def test_app_update_moves_an_app_to_a_tag_and_logs_it_once(from_git):
    root, v1, v2 = from_git
    plan = core.app_update_plan(root, 'acme', 'notes', 'v2', trust=True)
    assert plan.value['target'] == v2 and len(plan.value['commits']) == 1 and 'plan only' in '\n'.join(plan.messages)
    assert git(root / 'apps/notes', 'rev-parse', 'HEAD') == v1  # the plan leaves the checkout where it was
    events = []
    outcome = core.app_update(root, 'acme', 'notes', 'v2', trust=True, stop=lambda: events.append('stop'),
                              start=lambda: events.append('start'), healthy=lambda: True)
    assert outcome.ok and events == ['stop', 'start'] and outcome.backup
    assert outcome.after['apps']['notes']['commit'] == v2 and outcome.before['apps']['notes']['commit'] == v1
    assert [step for step in outcome.steps if step in ('plan', 'stop', 'migrate', 'start', 'health')] == ['plan', 'stop', 'migrate', 'start', 'health']
    kinds = [row['kind'] for row in oplog.operations(root)]
    assert kinds[:2] == ['app_update', 'app_update_plan'] and 'migrate' not in kinds[:2]
    assert core.app_update(root, 'acme', 'notes', 'v2', trust=True).value['current'] == v2


def test_a_failed_app_update_brings_back_the_old_commit_and_the_backup(from_git):
    root, v1, _ = from_git
    events = []
    outcome = core.app_update(root, 'acme', 'notes', 'v2', trust=True, stop=lambda: events.append('stop'),
                              start=lambda: events.append('start'), healthy=lambda: False)
    assert not outcome.ok and outcome.value['restored'] and events == ['stop', 'start', 'stop', 'start']
    assert git(root / 'apps/notes', 'rev-parse', 'HEAD') == v1 and outcome.after['apps']['notes']['commit'] == v1
    assert any('did not answer /health' in line for line in outcome.messages)
    assert oplog.operations(root)[0]['result'] == 'failed'
    with pytest.raises(ValueError, match='Name a tag'):
        core.app_update(root, 'acme', 'notes', '--upload-pack=x')
    (root / 'apps/notes/README.md').write_text('changed here')
    with pytest.raises(ValueError, match='local changes'):
        core.app_update(root, 'acme', 'notes', 'v2')



def test_a_failed_rollback_still_starts_the_instance_and_raises(from_git, monkeypatch):
    root, _, _ = from_git
    events = []

    def broken(*args, **options):
        raise ValueError('the disk is full')
    monkeypatch.setattr(core, 'backup_restore', broken)
    with pytest.raises(ValueError, match='the disk is full'):
        core.app_update(root, 'acme', 'notes', 'v2', trust=True, stop=lambda: events.append('stop'),
                        start=lambda: events.append('start'), healthy=lambda: False)
    assert events == ['stop', 'start', 'stop', 'start']

# ---------- evlet setup --endpoint ----------

def test_setup_endpoint_host_prepares_the_one_unit_and_the_caddy_site(flat, monkeypatch, capsys):
    from evlet.cli import site
    monkeypatch.setattr(os, 'geteuid', lambda: 1000)
    monkeypatch.setattr(site, 'ask_admin', lambda: PASSWORD)
    command = ['--project', str(flat), 'setup', '--endpoint', '--endpoint-host', 'project.example.com', '--service-user', 'evlet']
    main(command)
    out = capsys.readouterr().out
    assert 'Endpoint created' in out and 'Password set for the owner' in out and 'evlet project mode production' in out
    unit = (flat / 'deploy/evlet-project.service').read_text()
    assert f'-m evlet endpoint --project {flat}' in unit and 'User=evlet' in unit
    assert (flat / 'deploy/evlet-project.caddy').read_text().startswith('project.example.com {')
    assert 'sudo systemctl enable --now evlet-project' in out
    assert endpoint.owner_has_password(flat) and endpoint.read_settings(flat)['host'] == 'project.example.com'
    options = (flat / 'deploy' / site.GLOBAL_FILE).read_text()
    assert 'on_demand_tls' in options and 'ask http://127.0.0.1:7999/_/tls-allowed' in options and 'admin localhost:2019' in options
    assert 'one on-demand TLS ask' in out and f"sudo sed -i '1i import {site.CADDY_DIR}/{site.GLOBAL_FILE}'" in out
    # A Caddyfile with a global block of its own gets the lines to add, instead of a second block.
    caddyfile = flat / 'Caddyfile'
    caddyfile.write_text('{\n\temail ops@example.com\n\tservers :443 {\n\t\tstrict_sni_host on\n\t}\n}\n')
    monkeypatch.setattr(site, 'CADDYFILE', str(caddyfile))
    with pytest.raises(ValueError, match='has its own global options block') as raised:
        site.run_privileged([('import-first', '/etc/caddy/evlet-global.caddy', options)], run=lambda *a, **k: None)
    assert 'ask http://127.0.0.1:7999/_/tls-allowed' in str(raised.value)
    # Run again: the steps are kept, project.db too.
    main(command)
    assert 'Endpoint exists' in capsys.readouterr().out
    with pytest.raises(ValueError, match='letters, digits'):
        endpoint.service_files(flat, 'root;rm')

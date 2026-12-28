"""An instance's own apps (docs/guides/custom-apps.md): loading them from custom_apps, the drafts and apply() with its
rollback, the app's own Git repository, the endpoint route, and the MCP tools of a running instance."""

import base64
import hashlib
import json
import secrets
import subprocess
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from evlet.cli import core, custom, endpoint, oplog
from evlet.cli.install import install
from evlet.cli.instance import create_instance
from evlet.cli.main import main
from evlet.cli.project import atomic_json, set_project_hosting
from evlet.controls import set_password_from_shell
from evlet.instances import custom_apps_refusal, load_runtime, read_instance, read_lock, read_project
from evlet.tools import APP_CALLS, APP_TOOLS
from support import PASSWORD, http
from support_ai import mcp_settings
from support_cli import (CALLBACK, HTTPClient, approve, commit_all, connect, evlet_process, free_port, forget, git, healthy, local_clone,
                         pending, runtime as instance_app, stop_process, tool, tool_result, until)

URL = 'https://git.example.com/acme/visits.git'


@pytest.fixture(autouse=True)
def alone(monkeypatch):
    """Loading a shared-hosting project sets the variable for the whole process, also in earlier tests of this worker."""
    monkeypatch.setenv('EVLET_SHARED_HOSTING', '0')
    yield
    forget('visits', 'extra')


@pytest.fixture
def visits(flat):
    """flat, with the custom app visits installed in acme through its draft."""
    custom.create(flat, 'acme', 'visits')
    assert custom.apply(flat, 'acme', 'visits').ok
    return flat


def folder(root, instance='acme'):
    return root / 'instances' / instance / 'custom_apps'


def add_field(path, name='phone'):
    model = path / 'models/item.py'
    model.write_text(model.read_text().replace("    title = Text(required=True, max_length=160)\n",
                                               f"    title = Text(required=True, max_length=160)\n    {name} = Text(default='')\n"))


def titles(root, table='visitsitem'):
    app = instance_app(root)
    try:
        with app.database.transaction() as tx:
            return [item.title for item in tx.list(app.registry.models[table])]
    finally:
        app.database.close()


def add_record(root, title, table='visitsitem'):
    app = instance_app(root)
    try:
        with app.database.transaction() as tx:
            tx.create(app.registry.models[table], title=title)
    finally:
        app.database.close()


# ---------- loading ----------

def test_an_instance_runs_its_own_app_beside_the_projects(visits):
    entry = read_lock(visits / 'instances/acme')['apps']['visits']
    assert entry['custom'] is True and entry['source'] == 'custom_apps/visits' and len(entry['commit']) == 40
    assert 'custom' not in read_lock(visits / 'instances/acme')['apps']['notes']
    add_record(visits, 'Site visit')
    assert titles(visits) == ['Site visit'] and not (visits / 'apps/visits').exists()
    # Another instance of the project does not have it.
    create_instance(visits, 'other')
    with pytest.raises(ValueError):
        install(visits, 'other', app_name='visits', trust=True)


def test_two_instances_can_each_have_an_app_of_one_name(visits):
    create_instance(visits, 'other')
    custom.create(visits, 'other', 'visits')
    add_field(folder(visits, 'other') / '.drafts/visits', 'reason')
    assert custom.apply(visits, 'other', 'visits').ok
    for name, field in (('acme', False), ('other', True)):
        app = instance_app(visits, name)
        assert ('reason' in app.registry.models['visitsitem'].__fields__) is field
        app.database.close()


def test_the_mark_in_apps_lock_decides_where_an_app_loads_from(visits):
    # A project app that gets the same name later does not take over.
    core.app_create(visits, 'visits')
    add_field(visits / 'apps/visits')
    app = instance_app(visits)
    assert 'phone' not in app.registry.models['visitsitem'].__fields__
    app.database.close()


def test_the_shell_creates_and_installs_a_custom_app_with_the_usual_commands(flat, capsys):
    main(['--project', str(flat), 'app', 'visits', '--custom', 'acme'])
    main(['--project', str(flat), 'install', 'visits', '--instance', 'acme', '--trust', '--no-host'])
    main(['--project', str(flat), 'app', '--list', '--custom', 'acme'])
    assert 'visits\t0.1.0\tno repository' in capsys.readouterr().out
    add_field(folder(flat) / 'visits')
    main(['--project', str(flat), 'makemigration', 'visits', '--instance', 'acme', '--trust'])
    main(['--project', str(flat), 'migrate', 'acme', '--trust'])
    assert titles(flat) == [] and list((folder(flat) / 'visits/migrations').glob('m0001*.py'))
    with pytest.raises(SystemExit):
        main(['--project', str(flat), 'app', 'notes', '--custom', 'acme'])
    assert 'There is an app named notes already' in capsys.readouterr().err


def test_a_custom_app_can_use_the_projects_apps_and_installs_no_python_packages(flat):
    custom.create(flat, 'acme', 'visits')
    file = folder(flat) / '.drafts/visits/pyproject.toml'
    original = file.read_text()
    file.write_text(original.replace('"evlet>=0.5.0,<0.6"', '"evlet>=0.5.0,<0.6", "notes>=0.1"'))
    assert custom.apply(flat, 'acme', 'visits').ok
    path = custom.draft(flat, 'acme', 'visits') / 'pyproject.toml'
    path.write_text(original.replace('"evlet>=0.5.0,<0.6"', '"evlet>=0.5.0,<0.6", "surely-not-installed>=1"'))
    with pytest.raises(ValueError, match='surely-not-installed'):
        custom.apply(flat, 'acme', 'visits')


def test_shared_hosting_refuses_custom_apps_everywhere(visits, monkeypatch):
    set_project_hosting(visits, 'shared')
    for refused in (lambda: load_runtime(visits, 'acme'), lambda: custom.create(visits, 'acme', 'extra'),
                    lambda: custom.fetch(visits, 'acme', URL), lambda: custom.apply(visits, 'acme', 'visits'),
                    lambda: core.app_create(visits, 'extra', custom='acme')):
        with pytest.raises(ValueError, match='not available in shared hosting'):
            refused()
    set_project_hosting(visits, 'standard')
    monkeypatch.setenv('EVLET_SHARED_HOSTING', '0')
    load_runtime(visits, 'acme').database.close()


def test_production_needs_the_server_owners_word(flat):
    config = read_instance(flat / 'instances/acme')
    assert custom_apps_refusal(flat, config) is None
    atomic_json(flat / 'project.json', {**read_project(flat), 'mode': 'production'})
    assert 'custom_apps=True' in custom_apps_refusal(flat, config)
    file = flat / 'instances/acme/config.py'
    text = file.read_text()
    file.write_text(text.replace('domain=None', 'domain=None, custom_apps=True'))
    assert custom_apps_refusal(flat, read_instance(file.parent)) is None
    file.write_text(text.replace('domain=None', 'domain=None, custom_apps=False'))
    atomic_json(flat / 'project.json', {**read_project(flat), 'mode': 'development'})
    assert 'turned off' in custom_apps_refusal(flat, read_instance(file.parent))


# ---------- drafts and apply ----------

def test_a_draft_changes_nothing_until_it_is_applied_with_its_migration(visits):
    add_record(visits, 'Kept')
    add_field(custom.draft(visits, 'acme', 'visits'))
    assert titles(visits) == ['Kept'] and custom.listing(visits, 'acme')[0]['draft']
    calls = []
    outcome = custom.apply(visits, 'acme', 'visits', message='Add a phone', stop=lambda: calls.append('stop'),
                           start=lambda: calls.append('start'), healthy=lambda: calls.append('health') or True)
    assert outcome.ok and calls == ['stop', 'start', 'health'] and outcome.backup
    live = folder(visits) / 'visits'
    assert (live / 'migrations/m0001_changes.py').is_file() and git(live, 'log', '--format=%s').splitlines() == ['Add a phone', 'Add visits']
    assert not (folder(visits) / '.drafts/visits').exists() and not (folder(visits) / '.previous/visits').exists()
    assert titles(visits) == ['Kept']
    app = instance_app(visits)
    assert 'phone' in app.registry.models['visitsitem'].__fields__
    app.database.close()


def test_a_draft_that_cannot_load_never_stops_the_instance(visits):
    path = custom.draft(visits, 'acme', 'visits')
    (path / 'models/item.py').write_text('this is not python\n')
    with pytest.raises(ValueError, match='item.py'):
        custom.apply(visits, 'acme', 'visits', stop=lambda: pytest.fail('stopped'))
    custom.create(visits, 'acme', 'extra')
    (folder(visits) / '.drafts/extra/models/item.py').write_text('import nothing_like_this\n')
    with pytest.raises(ValueError, match='nothing_like_this'):
        custom.apply(visits, 'acme', 'extra', stop=lambda: pytest.fail('stopped'))
    assert titles(visits) == []


def test_an_app_that_does_not_come_up_is_rolled_back_with_its_database(visits):
    add_record(visits, 'Before')
    before = read_lock(visits / 'instances/acme')
    add_field(custom.draft(visits, 'acme', 'visits'))
    started = []
    outcome = custom.apply(visits, 'acme', 'visits', stop=lambda: None, start=lambda: started.append(1), healthy=lambda: False)
    assert not outcome.ok and len(started) == 2 and 'did not answer' in outcome.value['error']
    assert read_lock(visits / 'instances/acme') == before and titles(visits) == ['Before']
    assert 'phone' in (folder(visits) / '.drafts/visits/models/item.py').read_text()


def test_a_failed_install_keeps_the_version_that_ran(visits, monkeypatch):
    add_field(custom.draft(visits, 'acme', 'visits'))
    before = read_lock(visits / 'instances/acme')
    with monkeypatch.context() as patch:
        patch.setattr('evlet.cli.install.install', lambda *a, **k: (_ for _ in ()).throw(ValueError('disk full')))
        outcome = custom.apply(visits, 'acme', 'visits')
    assert not outcome.ok and outcome.value['error'] == 'disk full'
    assert read_lock(visits / 'instances/acme') == before and titles(visits) == []


def test_an_apply_cut_off_after_the_swap_is_undone_at_the_next_start(visits):
    add_field(custom.draft(visits, 'acme', 'visits'))
    custom._swap(folder(visits), 'visits')  # the power fails here
    with pytest.raises(ValueError):
        load_runtime(visits, 'acme')
    assert custom.settle(visits, 'acme') == ['visits'] and custom.settle(visits, 'acme') == []
    assert titles(visits) == [] and custom.listing(visits, 'acme')[0]['draft']


def test_a_backup_with_files_holds_the_code(visits):
    import tarfile
    written = core.backup_create(visits, 'acme', with_files=True).value
    with tarfile.open(written[-1]) as archive:
        assert 'custom_apps/visits/models/item.py' in archive.getnames()


def test_only_the_approved_draft_is_applied(visits):
    path = custom.draft(visits, 'acme', 'visits')
    approved = custom.digest(path)
    add_field(path)
    with pytest.raises(ValueError, match='changed after it was approved'):
        custom.apply(visits, 'acme', 'visits', expected=approved)


# ---------- its own repository ----------

@pytest.fixture
def remote(tmp_path, monkeypatch):
    """A bare repository on disk standing in for URL."""
    bare = tmp_path / 'remote.git'
    subprocess.run(['git', 'init', '--quiet', '--bare', '-b', 'main', str(bare)], check=True)
    monkeypatch.setattr(core, 'GIT_PROTOCOLS', ('-c', f'url.{bare}.insteadOf={URL}'))
    return bare


def test_an_app_gets_its_own_repository_and_takes_updates_from_it(visits, remote, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match='not connected'):
        custom.push(visits, 'acme', 'visits')
    before = read_lock(visits / 'instances/acme')
    assert custom.push(visits, 'acme', 'visits', URL).ok
    # Connecting and pushing changes nothing the instance runs: it needs no migrate.
    assert read_lock(visits / 'instances/acme') == before and titles(visits) == []
    assert custom.listing(visits, 'acme')[0]['repository'] == URL
    # Somebody changes the app elsewhere and pushes.
    work = tmp_path / 'work'
    subprocess.run(['git', 'clone', '--quiet', str(remote), str(work)], check=True)
    (work / 'README.md').write_text('Changed elsewhere\n')
    commit_all(work, 'Change elsewhere')
    git(work, 'push', '--quiet', 'origin', 'HEAD:main')
    assert custom.pull(visits, 'acme', 'visits').ok
    assert custom.apply(visits, 'acme', 'visits').ok
    assert (folder(visits) / 'visits/README.md').read_text() == 'Changed elsewhere\n'
    assert read_lock(visits / 'instances/acme')['apps']['visits']['commit'] == git(work, 'rev-parse', 'HEAD')
    # Work applied here and not pushed is never dropped by a pull.
    (custom.draft(visits, 'acme', 'visits') / 'README.md').write_text('Changed here\n')
    with pytest.raises(ValueError, match='not applied yet'):
        custom.pull(visits, 'acme', 'visits')
    assert custom.apply(visits, 'acme', 'visits').ok
    with pytest.raises(ValueError, match='Push them first'):
        custom.pull(visits, 'acme', 'visits')
    assert not (folder(visits) / '.drafts/visits').exists()
    assert custom.push(visits, 'acme', 'visits').ok
    # Another instance installs it from there.
    create_instance(visits, 'other')
    monkeypatch.setattr('evlet.cli.app.subprocess.run', local_clone({URL: remote}))
    assert custom.fetch(visits, 'other', URL).name == 'visits'
    with pytest.raises(ValueError, match='already'):
        custom.fetch(visits, 'other', URL)
    assert custom.apply(visits, 'other', 'visits').ok


# ---------- the endpoint and the tools ----------

@pytest.fixture
def served(flat):
    endpoint.create(flat, port=8000)
    app, runtime = endpoint.application(flat)
    runtime.app.initialize()
    yield app, runtime
    runtime.wait()
    runtime.app.database.close()


def ask(app, key, name, arguments):
    return http(app, 'POST', '/_/project/custom-apps', body=json.dumps({'tool': name, 'arguments': arguments}).encode(),
                headers={b'authorization': b'Bearer ' + key.encode(), b'content-type': b'application/json'})[:2]


def test_the_key_of_an_instance_reaches_only_its_own_apps(served):
    app, runtime = served
    create_instance(runtime.root, 'other')
    runtime.supervisor.add('other', 8001)
    acme, other = (runtime.supervisor.children[name].key for name in ('acme', 'other'))
    assert ask(app, acme, 'create', {'app': 'visits'})[0] == 200
    assert [item['app'] for item in ask(app, acme, 'list', {})[1]['apps']] == ['visits']
    assert ask(app, other, 'list', {'instance': 'acme'})[1]['apps'] == []
    assert ask(app, 'x' * 43, 'list', {})[0] == 404
    assert http(app, 'POST', '/_/project/custom-apps', body=b'{"tool": "list", "arguments": {}}',
                headers={b'authorization': b'Bearer ' + acme.encode(), b'x-forwarded-for': b'1.2.3.4'})[0] == 404
    for path in ('../notes/pyproject.toml', '.git/config', '/etc/passwd', 'models/../../x.py', '.env'):
        assert ask(app, acme, 'write', {'app': 'visits', 'files': {path: 'x'}})[0] == 422, path
        assert ask(app, acme, 'read', {'app': 'visits', 'path': path})[0] == 422, path
    for name in ('../notes', '.drafts', 'notes'):
        assert ask(app, acme, 'files', {'app': name})[0] == 422, name
    assert ask(app, acme, 'launch', {})[0] == 422 and ask(app, acme, '__init__', {})[0] == 422
    # An operation of another instance cannot be read.
    started = ask(app, acme, 'apply', {'app': 'visits'})[1]
    runtime.wait()
    assert ask(app, acme, 'status', {'operation': started['operation']})[1]['result'] == 'ok'
    assert ask(app, other, 'status', {'operation': started['operation']})[0] == 422
    set_project_hosting(runtime.root, 'shared')
    status, data = ask(app, acme, 'list', {})
    assert status == 422 and 'shared hosting' in data['error']


@pytest.fixture
def instance(served, monkeypatch):
    """acme in this process, its tools answered by the endpoint in this process."""
    _, runtime = served
    app = instance_app(runtime.root)
    calls = custom.CustomApps(runtime)

    def call(name, arguments):
        from evlet.connector import ConnectorError
        try:
            return calls.call('acme', name, arguments)
        except ValueError as exc:
            raise ConnectorError(422, str(exc)) from None
    app.business.custom_apps = SimpleNamespace(call=call)
    set_password_from_shell(runtime.root / 'instances/acme/data/database.sqlite3', 'admin', PASSWORD)
    app.business.auth.create_user(username='editor', password=PASSWORD, role='editor')
    mcp_settings(app, allow_writes=True)
    yield app, runtime
    app.database.close()


def names(app, person_or_token):
    status, data, _ = http(app, 'POST', '/_/mcp', body=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).encode(),
                           headers={b'authorization': f'Bearer {person_or_token}'.encode(), b'content-type': b'application/json',
                                    b'accept': b'application/json, text/event-stream'})
    assert status == 200, data
    return {item['name'] for item in data['result']['tools']}


def test_the_tools_are_for_admins_and_running_code_needs_an_approval(instance):
    app, runtime = instance
    token, admin = connect(app)
    assert set(APP_CALLS) <= names(app, token) and len(APP_TOOLS) == len(APP_CALLS)
    editor, _ = connect(app, 'editor')
    assert not set(APP_CALLS) & names(app, editor)
    assert tool(app, editor, 'custom_app_create', {'app': 'visits'}).get('isError') and not folder(runtime.root).exists()
    # Eva and a plain session never get them.
    assert admin('POST', '/api/_tools/execute', {'tool': 'custom_app_list', 'arguments': {}})[0] == 404
    created = tool_result(tool(app, token, 'custom_app_create', {'app': 'visits'}))
    assert created['draft'] and 'models/item.py' in created['files'] and not pending(admin)
    asked = tool(app, token, 'custom_app_apply', {'app': 'visits'})
    assert asked['isError'] and pending(admin)[0]['summary']['record']['change'] == 'install'
    approve(admin)
    # The approval was for the draft as it was: a change after it asks again.
    tool(app, token, 'custom_app_files_write', {'app': 'visits', 'files': {'services/later.py': 'X = 1\n'}})
    assert tool(app, token, 'custom_app_apply', {'app': 'visits'})['isError'] and len(pending(admin)) == 1
    app.business.custom_apps = None
    assert not set(APP_CALLS) & names(app, token)


@pytest.mark.slow
def test_a_running_instance_builds_and_updates_its_own_app_over_mcp(flat, real_scrypt):
    """The whole way with real processes: evlet endpoint runs acme, and an MCP client of acme makes an app, applies it,
    changes its model and applies that, while the endpoint restarts acme each time."""
    from evlet import qb
    from evlet.writes import shell_transaction
    port, instance_port = free_port(), free_port()
    endpoint.create(flat, port=port)
    endpoint.save_settings(flat, {**endpoint.read_settings(flat), 'instances': {'acme': instance_port}})
    database = flat / 'instances/acme/data/database.sqlite3'
    set_password_from_shell(database, 'admin', PASSWORD)
    with shell_transaction(database) as connection:
        connection.run(qb.update('evlet_users', allow_mcp=1))
        connection.run(qb.insert('evlet_overrides', kind='setting', key='mcp.allow_writes', value='true'))
    config = flat / 'instances/acme/config.py'
    config.write_text(config.read_text().replace('admin_two_step=True', 'admin_two_step=False'))
    process = evlet_process(flat, 'endpoint', '--no-link')
    try:
        until(lambda: healthy(instance_port), seconds=60)
        admin = HTTPClient(instance_port)
        admin.sign_in('admin', PASSWORD)
        call = mcp_client(admin, instance_port)

        def applied(**arguments):
            asked = call('custom_app_apply', **arguments)
            assert 'approv' in json.dumps(asked).lower(), asked
            waiting, = [item for item in admin.request('GET', '/api/_tools/approvals')[1]['items'] if item['status'] == 'pending']
            assert admin.request('POST', f'/api/_tools/approvals/{waiting["id"]}', {'approve': True})[0] == 200
            started = call('custom_app_apply', **arguments)
            assert 'operation' in started, started
            found = until(lambda: (row := oplog.operation(flat, started['operation'])) and row['result'] in ('ok', 'failed') and row, seconds=90)
            assert found['result'] == 'ok', found
            assert found['origin'] == 'mcp'
            until(lambda: healthy(instance_port), seconds=60)
            assert call('custom_app_status', operation=started['operation'])['result'] == 'ok'
        call('custom_app_create', app='visits')
        applied(app='visits', message='Track site visits')
        assert admin.request('POST', '/api/visitsitem', {'title': 'First visit'})[0] == 201
        source = call('custom_app_file_read', app='visits', path='models/item.py')['text']
        call('custom_app_files_write', app='visits', files={'models/item.py': source.replace(
            "max_length=160)\n", "max_length=160)\n    outcome = Text(default='open')\n")})
        applied(app='visits', message='Add the outcome')
        item, = admin.request('GET', '/api/visitsitem')[1]['items']
        assert admin.request('GET', f'/api/visitsitem/{item["id"]}')[1]['outcome'] == 'open'
    finally:
        output = stop_process(process)
    assert not healthy(instance_port), output


def mcp_client(person, port):
    """call(tool, **arguments) on the instance at port, as an MCP client the signed-in person approved."""
    import urllib.request
    origin = f'http://127.0.0.1:{port}'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post(path, data, content, **headers):
        request = urllib.request.Request(origin + path, data=data, headers={'Content-Type': content, **headers})
        with opener.open(request, timeout=60) as response:
            return json.loads(response.read())
    registered = post('/_/oauth/register', json.dumps({'client_name': 'Claude', 'redirect_uris': [CALLBACK]}).encode(), 'application/json')
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    query = urlencode({'response_type': 'code', 'client_id': registered['client_id'], 'redirect_uri': CALLBACK, 'code_challenge': challenge,
                       'code_challenge_method': 'S256', 'state': 'xyz', 'resource': origin + '/_/mcp'})
    status, approved = person.request('POST', '/api/_oauth/authorize', {'query': query, 'approve': True, 'allow_changes': True})
    assert status == 200, approved
    code = parse_qs(urlsplit(approved['redirect']).query)['code'][0]
    token = post('/_/oauth/token', urlencode({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': CALLBACK,
                 'client_id': registered['client_id'], 'code_verifier': verifier}).encode(), 'application/x-www-form-urlencoded')['access_token']

    def call(name, **arguments):
        message = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}
        result = post('/_/mcp', json.dumps(message).encode(), 'application/json', Authorization=f'Bearer {token}',
                      Accept='application/json, text/event-stream')['result']
        return result if result.get('isError') else tool_result(result)
    return call

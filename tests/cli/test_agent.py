"""The server agent (docs/operations/server-agent.md): evlet agent setup, agent.json and agent.sqlite3, the project
scan with port ranges, agent_status, the password and session commands, the sign-in link, the control channels of the
agent and of a project endpoint, and evlet agent remove. Real SQLite; the projects' endpoints run as real processes in
the last test."""

import json
import os
import re
import signal

import pytest

from evlet.cli import agent, endpoint
from evlet.cli.main import main
from support import PASSWORD, ROOT, client, http
from support_cli import SUBPROCESS_ENV, copy_project, free_port, healthy, stop_process, until

pytestmark = pytest.mark.slow


def project_ports():
    """A first project port for a test that runs real endpoints, so parallel tests do not share 10000."""
    import random
    return random.randrange(20000, 60000, 1000)


def literal_routes():
    """Every route path written in Evlet's source, as tests/cli/test_management_channel.py walks them."""
    found = set()
    for path in (ROOT / 'evlet').rglob('*.py'):
        found |= set(re.findall(r"""['"](/(?:api|_|\.well-known)/[A-Za-z0-9_./-]*)['"]""", path.read_text(encoding='utf-8')))
    return sorted(found | {'/', '/controls', '/settings', '/docs', '/health', '/api'})


@pytest.fixture
def agent_root(tmp_path):
    root = tmp_path / 'agent'
    agent.setup(root, out=lambda line: None)
    return root


def add_project(root, source, name):
    """A copy of source under the agent, with an endpoint."""
    path = copy_project(source, root / 'projects' / name)
    endpoint.create(path)
    endpoint.set_owner_password(path, PASSWORD)
    return path


@pytest.fixture
def served(agent_root):
    """The agent's Application in this process, answering as 127.0.0.1:8000 like the other ASGI tests."""
    settings = agent.read_settings(agent_root)
    agent.save_settings(agent_root, {**settings, 'port': 8000})
    agent.set_password(agent_root, PASSWORD)
    app, runtime = agent.application(agent_root, link=False)
    runtime.app.initialize()
    yield app, runtime
    runtime.wait()
    runtime.app.database.close()


def test_setup_makes_the_root_once_and_refuses_a_project_or_no_sign_in(tmp_path, flat):
    root = tmp_path / 'agent'
    first = agent.setup(root, out=lambda line: None)
    assert (root / 'projects').is_dir() and (root / 'agent.sqlite3').is_file() and oct(root.stat().st_mode & 0o777) == '0o700'
    assert oct((root / 'agent.json').stat().st_mode & 0o777) == '0o600'
    again = agent.setup(root, project_hosts='{id}.p.example.com', out=lambda line: None)
    assert again['id'] == first['id'] and again['project_hosts'] == '{id}.p.example.com'
    assert agent.read_settings(root)['auth'] == {'password': True, 'tokens': False, 'keys': False}
    with pytest.raises(ValueError, match='inside the project'):
        agent.setup(flat / 'apps' / 'agent', out=lambda line: None)
    with pytest.raises(ValueError, match='needs {id}'):
        agent.setup(root, project_hosts='p.example.com', out=lambda line: None)
    settings = agent.read_settings(root)
    agent.save_settings(root, {**settings, 'auth': {'password': False}})
    with pytest.raises(ValueError, match='at least one way to sign in'):
        agent.setup(root, out=lambda line: None)


def test_setup_on_a_server_writes_the_one_unit_and_shows_the_steps(tmp_path, monkeypatch):
    caddyfile = tmp_path / 'Caddyfile'  # not the one of the machine that runs the tests, if it has one
    caddyfile.write_text('')
    monkeypatch.setattr('evlet.cli.site.CADDYFILE', str(caddyfile))
    lines = []
    root = tmp_path / 'agent'
    agent.setup(root, host='agent.example.com', password=PASSWORD, account='evlet', out=lines.append)
    unit = (root / 'deploy/evlet-agent.service').read_text()
    assert f'ExecStart=' in unit and f'-m evlet agent --root {root}' in unit and 'User=evlet' in unit
    assert 'agent.example.com {' in (root / 'deploy/evlet-agent.caddy').read_text()
    assert any('systemctl enable --now evlet-agent' in line for line in lines) and agent.has_password(root)
    ran = []
    agent.setup(root, apply=True, run=lambda command, **values: ran.append(command), out=lambda line: None) \
        if __import__('shutil').which('systemctl') else None
    assert ran == [] or ['sudo', 'systemctl', 'daemon-reload'] in ran


def test_projects_get_their_own_port_ranges_and_agent_status_lists_them(served, _flat_installed):
    app, runtime = served
    root = runtime.root
    first, second = add_project(root, _flat_installed, 'shop'), add_project(root, _flat_installed, 'books')
    (root / 'projects' / 'notes.txt').write_text('not a project')
    ports = agent.assign_ports(root)
    assert sorted(ports.values()) == [10000, 10100]
    for path in (first, second):
        settings = endpoint.read_settings(path)
        start = settings['ports'][0]
        assert settings['port'] == start and settings['agent'] == agent.read_settings(root)['id']
        assert all(start < port <= start + 99 for port in settings['instances'].values())
    assert agent.assign_ports(root) == ports  # kept
    owner = client(app)
    status, found, _ = owner('GET', '/api/_services/agent_status')
    assert status == 200, found
    assert sorted(item['name'] for item in found['projects']) == ['books', 'shop']
    shop = next(item for item in found['projects'] if item['name'] == 'shop')
    assert shop['state'] == 'not supervised' and shop['id'] and shop['isolation'] == 'shared-user'
    assert found['auth'] == ['password'] and found['isolation'] == 'shared-user' and found['disk']['free'] > 0
    assert http(app, 'GET', '/api/_services/agent_status')[0] == 401
    assert owner('GET', '/api/_services/operation_log')[1] == {'operations': []}


def test_reset_clears_the_password_ends_sessions_and_the_link_signs_in_once(served):
    app, runtime = served
    root = runtime.root
    owner = client(app)
    assert owner('GET', '/api/_services/agent_status')[0] == 200
    link = agent.reset_password(root)
    assert not agent.has_password(root) and owner('GET', '/api/_services/agent_status')[0] == 401
    token = link.split('token=')[1]
    status, _, headers = http(app, 'GET', f'{agent.SIGN_IN}?token={token}')
    assert status == 302 and headers[b'location'] == b'/'
    cookie = headers[b'set-cookie'].decode().split(';')[0]
    assert http(app, 'GET', '/api/_services/agent_status', cookie=cookie)[0] == 200
    assert http(app, 'GET', f'{agent.SIGN_IN}?token={token}')[0] == 403  # once only
    assert len(agent.sessions(root)) == 1
    session = agent.sessions(root)[0]['id']
    assert agent.revoke_session(root, session) and agent.sessions(root) == []
    assert http(app, 'GET', '/api/_services/agent_status', cookie=cookie)[0] == 401


def test_password_off_needs_another_mode(agent_root):
    with pytest.raises(ValueError, match='only mode'):
        agent.password_off(agent_root)


def test_the_control_tokens_open_only_their_own_routes(served, _flat_installed):
    app, runtime = served
    bearer = {b'authorization': f'Bearer {agent.control_token(runtime.root)}'.encode()}
    walked = 0
    for path in literal_routes():
        if path.startswith('/_/agent/control/') or path == agent.SIGN_IN:
            continue
        for method in ('GET', 'POST'):
            plain = http(app, method, path)
            app_auth = runtime.app.business.auth
            app_auth._key_counts.clear()
            sent = http(app, method, path, headers=bearer)
            assert sent[0] in (401, 404, 405, 415) or sent[0] == plain[0] and sent[1] == plain[1], (method, path, plain[0], sent[0])
            walked += 1
    assert walked > 150
    assert http(app, 'GET', '/_/agent/control/status')[0] == 404
    assert http(app, 'GET', '/_/agent/control/status', headers=bearer, client='10.0.0.5')[0] == 404
    assert http(app, 'GET', '/_/agent/control/status', headers={**bearer, b'x-forwarded-for': b'1.2.3.4'})[0] == 404
    status, found, _ = http(app, 'GET', '/_/agent/control/status', headers=bearer)
    assert status == 200 and found['id'] == agent.read_settings(runtime.root)['id']
    # The project endpoint's control channel answers the agent's status read with the project's token only.
    path = add_project(runtime.root, _flat_installed, 'shop')
    _, project = endpoint.application(path)
    project.app.initialize()
    try:
        served_project = endpoint.Endpoint(project.app, project.supervisor, None, None, project)
        token = {b'authorization': f'Bearer {endpoint.control_token(path)}'.encode()}
        assert http(served_project, 'GET', '/_/project/status')[0] == 404
        assert http(served_project, 'GET', '/_/project/status', headers=bearer)[0] == 404
        status, found, _ = http(served_project, 'GET', '/_/project/status', headers=token)
        assert status == 200 and found['instances'][0]['name'] == 'acme'
    finally:
        project.app.database.close()


def test_a_project_archives_where_the_agent_lists_archives(tmp_path, _flat_installed, monkeypatch):
    from evlet.cli import archives
    monkeypatch.delenv(archives.ENVIRONMENT, raising=False)
    root = tmp_path / 'agent'
    agent.setup(root, out=lambda line: None)
    add_project(root, _flat_installed, 'shop')
    supervisor = agent.Supervisor(root, agent.assign_ports(root))
    assert supervisor.environment(supervisor.children['shop'])[archives.ENVIRONMENT] == str(archives.root(root)) == str(root / 'evlet-archives')


def test_the_agent_runs_each_project_endpoint_and_restarts_a_crashed_one(tmp_path, _flat_installed):
    import subprocess
    import sys
    root = tmp_path / 'agent'
    agent.setup(root, out=lambda line: None)
    port, first = free_port(), project_ports()
    agent.save_settings(root, {**agent.read_settings(root), 'port': port, 'first_project_port': first})
    for name in ('shop', 'books'):
        add_project(root, _flat_installed, name)
    process = subprocess.Popen([sys.executable, '-m', 'evlet', 'agent', '--root', str(root), '--no-link'], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, env=SUBPROCESS_ENV, start_new_session=True)
    try:
        until(lambda: healthy(port), 60)
        found = until(lambda: (value := agent.ask_running(root, '/_/agent/control/status')) and
                      all(item['health'] for item in value['projects']) and value, 90)
        ports = {item['name']: item['port'] for item in found['projects']}
        assert sorted(ports.values()) == [first, first + 100]
        # The agent reaches each project through its control channel only.
        status = agent.project_call(root / 'projects/shop', 'GET', 'status')
        assert status['id'] and status['instances'][0]['name'] == 'acme'
        # A project's endpoint crashes: the agent starts it again.
        shop = next(item for item in found['projects'] if item['name'] == 'shop')
        endpoint_pid = int(subprocess.run(['lsof', '-t', '-sTCP:LISTEN', f'-iTCP:{shop["port"]}'], capture_output=True,
                                          text=True).stdout.split()[0])
        # The endpoint's instances are their own process groups: a SIGKILLed endpoint leaves them running (under
        # systemd the agent's unit stops them with it). Stop them with it here, so nothing outlives the test.
        orphans = [int(pid) for pid in subprocess.run(['pgrep', '-P', str(endpoint_pid)], capture_output=True, text=True).stdout.split()]
        os.kill(endpoint_pid, signal.SIGKILL)
        for pid in orphans:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        until(lambda: (value := agent.ask_running(root, '/_/agent/control/status')) and
              next(item for item in value['projects'] if item['name'] == 'shop')['restarts'] >= 1, 60)
        until(lambda: healthy(shop['port']), 60)
        with pytest.raises(ValueError, match='projects run under the agent'):
            agent.remove(root, out=lambda line: None)
    finally:
        output = stop_process(process)
    assert 'project shop' in output and not healthy(port)
    for value in ports.values():
        assert not healthy(value)
    # Stopped: remove keeps the projects and moves the agent's own files into the archives.
    lines = []
    target = agent.remove(root, out=lines.append)
    assert (target / 'agent.json').is_file() and (target / 'agent.sqlite3').is_file() and not (root / 'agent.json').exists()
    assert json.loads((target / 'archive.json').read_text())['kind'] == 'agent'
    assert (root / 'projects/shop/project.json').is_file() and any('To run shop on its own' in line for line in lines)


def test_the_cli_refuses_a_root_inside_a_project(flat, capsys):
    with pytest.raises(SystemExit):
        main(['agent', 'status', '--root', str(flat)])
    assert 'inside the project' in capsys.readouterr().err

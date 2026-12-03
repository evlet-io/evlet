"""Shared-hosting mode: connections an instance admin sets up reach public addresses only."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket

import pytest

from evlet import Application, ConnectionFailed, LocalAuth
from evlet import connectors as module
from evlet import mailboxes
from evlet.connectors import SHARED_HOSTING, SHARED_REFUSED
from evlet.eva import AI, OpenAI, ProviderError, opener, provider_test, safe_address
from evlet.instances import apply_hosting, read_project
from support import client
from support_ai import ORIGIN, make_eva, serve, smtp_server

MAILBOX = ('mailbox@example.test', 'mailbox-app-password-91c2')
REQUEST = {'model': 'gpt-test', 'messages': [{'role': 'user', 'content': 'Hello'}], 'max_output_tokens': 10}


@pytest.fixture
def shared(monkeypatch):
    monkeypatch.setenv(SHARED_HOSTING, '1')


@pytest.fixture(autouse=True)
def standard(monkeypatch):
    monkeypatch.delenv(SHARED_HOSTING, raising=False)


@pytest.fixture
def listener():
    """A real HTTP server on this machine that records every request it receives."""
    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            self.server.hits.append(self.path)
            body = json.dumps({'data': [], 'access_token': 'token'}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        do_GET = do_POST = answer

        def log_message(self, *args):
            pass
    server = serve(Handler, ThreadingHTTPServer, hits=[])
    yield server
    server.stop()


@pytest.fixture
def app(database, hashed, monkeypatch):
    monkeypatch.delenv('EVLET_SECRET_KEY', raising=False)
    auth = LocalAuth(database, origins=(ORIGIN,), secure_cookies=False)
    app = Application(database, auth=auth)
    app.initialize()
    with database.transaction() as tx:
        tx.connection.execute('INSERT INTO evlet_users(username,password,role) VALUES (?,?,?) '
                              'ON CONFLICT(username) DO UPDATE SET password=excluded.password', ('admin', hashed, 'admin'))
    return app


def account(port, **settings):
    return {'settings': {'address': 'mailbox@example.test', 'host': '127.0.0.1', 'port': port, 'security': 'none', **settings},
            'secrets': {'password': MAILBOX[1]}}


# ---------- the address check ----------

def test_the_mode_is_off_unless_the_environment_says_1(monkeypatch):
    assert not module.shared_hosting()
    for value, on in (('0', False), ('yes', False), ('1', True)):
        monkeypatch.setenv(SHARED_HOSTING, value)
        assert module.shared_hosting() is on


def test_shared_hosting_refuses_local_private_link_local_metadata_and_reserved_addresses(shared):
    for host in ('127.0.0.1', '::1', 'localhost', '10.0.0.5', '172.16.0.1', '192.168.1.1', '100.64.0.1', 'fc00::1',
                 '169.254.169.254', 'fe80::1', 'fd00:ec2::254', '100.100.100.200', '0.0.0.0', '240.0.0.1', '224.0.0.1',
                 '::ffff:127.0.0.1'):
        with pytest.raises(ConnectionFailed, match='does not allow connections to local or private addresses'):
            module.safe_address(host, 587)
        with pytest.raises(ConnectionFailed, match='local or private'):
            module.safe_address(host, 25, local=True)
        assert not module.public_literal(host), host
    assert module.safe_address('93.184.216.34', 587) == ('93.184.216.34', 587)
    assert module.public_literal('mail.example.com') and module.public_literal('93.184.216.34')


def test_without_the_mode_admin_connectors_still_reach_this_machine_and_private_networks():
    assert module.safe_address('127.0.0.1', 25, local=True) == ('127.0.0.1', 25)
    assert module.safe_address('10.0.0.5', 587) == ('10.0.0.5', 587)


def test_every_answer_a_name_resolves_to_is_checked(shared, monkeypatch):
    """A name with one public and one local answer is refused: a later lookup can't pick the local one."""
    real = socket.getaddrinfo

    def answers(host, port, *args, **kwargs):
        if host == 'mixed.example.test':
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', port))]
        if host == 'rebind.example.test':
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', port))]
        return real(host, port, *args, **kwargs)
    monkeypatch.setattr(module.socket, 'getaddrinfo', answers)
    for host in ('mixed.example.test', 'rebind.example.test'):
        with pytest.raises(ConnectionFailed, match='local or private'):
            module.safe_address(host, 443)


def test_checked_http_connections_go_only_to_the_address_they_checked(shared, listener, monkeypatch):
    """A name that passes the save-time look (it is not a literal) still can't reach this machine on connecting."""
    real = socket.getaddrinfo
    monkeypatch.setattr(module.socket, 'getaddrinfo', lambda host, port, *args, **kwargs:
                        real('127.0.0.1' if host == 'api.example.test' else host, port, *args, **kwargs))
    for scheme in ('http', 'https'):
        with pytest.raises(ConnectionFailed, match='local or private'):
            opener(True).open(f'{scheme}://api.example.test:{listener.port}/v1/models', timeout=5)
    assert listener.hits == []


# ---------- SMTP and IMAP connectors ----------

def test_an_smtp_server_on_this_machine_is_refused_in_shared_hosting(app, monkeypatch):
    smtp = smtp_server([MAILBOX])
    admin = client(app)
    try:
        assert admin('POST', '/api/_controls/connectors/smtp:probe/test', account(smtp.port))[1] == {'ok': True, 'message': 'Connected.'}
        seen = len(smtp.lines)
        monkeypatch.setenv(SHARED_HOSTING, '1')
        status, payload, _ = admin('PUT', '/api/_controls/connectors/smtp:main', account(smtp.port))
        assert (status, payload['fields']) == (422, {'security': SHARED_REFUSED})
        status, payload, _ = admin('PUT', '/api/_controls/connectors/smtp:main', account(587, host='192.168.1.10', security='starttls'))
        assert (status, payload['fields']) == (422, {'host': SHARED_REFUSED})
        # The connection itself checks too, whatever was saved before the mode was on.
        with pytest.raises(ConnectionFailed, match='local or private'):
            module.check_smtp(account(smtp.port)['settings'] | account(smtp.port)['secrets'])
        assert len(smtp.lines) == seen
    finally:
        smtp.stop()


# ---------- mailbox provider addresses ----------

def test_mailbox_token_addresses_on_this_machine_are_refused_in_shared_hosting(listener, monkeypatch):
    url = f'http://127.0.0.1:{listener.port}/token'
    assert mailboxes.post_form(url, {'grant_type': 'refresh_token'})[0] == 200
    assert listener.hits == ['/token']
    monkeypatch.setenv(SHARED_HOSTING, '1')
    for address in (url, f'https://127.0.0.1:{listener.port}/token', f'https://localhost:{listener.port}/token', 'https://10.0.0.5/token'):
        with pytest.raises(ConnectionFailed, match='local or private'):
            mailboxes.post_form(address, {'grant_type': 'refresh_token'})
        with pytest.raises(ConnectionFailed, match='local or private'):
            mailboxes.safe_url(address, fetch=False)
    assert listener.hits == ['/token']


# ---------- Eva's provider address ----------

def test_the_eva_provider_test_reaches_this_machine_only_without_the_mode(listener, monkeypatch):
    base_url = f'http://127.0.0.1:{listener.port}/v1'
    provider_test({'base_url': base_url, 'api_key': 'sk-test'})
    assert listener.hits == ['/v1/models']
    monkeypatch.setenv(SHARED_HOSTING, '1')
    for address in (base_url, f'https://127.0.0.1:{listener.port}/v1', f'https://localhost:{listener.port}/v1'):
        with pytest.raises(ConnectionFailed, match='local or private'):
            provider_test({'base_url': address, 'api_key': 'sk-test'})
    assert listener.hits == ['/v1/models']
    assert safe_address(base_url) and not safe_address(base_url, entered=True)
    assert safe_address('https://api.openai.com/v1', entered=True)


def test_a_checked_provider_stream_is_refused_before_it_connects(shared, listener):
    with pytest.raises(ProviderError, match='local or private'):
        list(OpenAI(f'http://127.0.0.1:{listener.port}/v1', 'sk-test', timeout=5, checked=True).stream(REQUEST))
    assert listener.hits == []


def test_eva_keeps_the_owner_config_address_and_checks_the_one_entered_in_controls(tmp_path, monkeypatch, hashed, listener):
    app = make_eva(tmp_path / 'eva', monkeypatch, hashed, provider='openai')
    eva = app.business.eva
    owner = f'http://127.0.0.1:{listener.port}/v1'
    entered = f'http://127.0.0.1:{listener.port}/entered'
    monkeypatch.setattr(eva, 'ai', AI(enabled=True, provider='openai', models={'Standard': 'm'}, base_url=owner))
    values = {'api_key': 'sk-test'}
    monkeypatch.setattr(app.business.connectors, 'values', lambda name: values)
    monkeypatch.setenv(SHARED_HOSTING, '1')
    # The project's config.py is the server owner's code: its address stays allowed.
    assert eva.provider().base_url == owner
    values['base_url'] = owner + '/'
    assert eva.provider().base_url == owner
    values['base_url'] = entered
    with pytest.raises(ProviderError, match='local or private'):
        eva.provider()
    monkeypatch.delenv(SHARED_HOSTING)
    assert eva.provider().base_url == entered


# ---------- the project setting ----------

def test_a_shared_project_puts_its_instance_processes_in_the_mode(tmp_path, monkeypatch):
    import os
    from evlet.cli.project import ensure_project, new_project_id, set_project_hosting
    ensure_project(tmp_path)
    assert 'hosting' not in read_project(tmp_path)
    apply_hosting(tmp_path)
    assert SHARED_HOSTING not in os.environ
    assert set_project_hosting(tmp_path, 'shared') and not set_project_hosting(tmp_path, 'shared')
    assert read_project(tmp_path)['hosting'] == 'shared'
    new_project_id(tmp_path)
    assert read_project(tmp_path)['hosting'] == 'shared'
    apply_hosting(tmp_path)
    assert os.environ[SHARED_HOSTING] == '1' and module.shared_hosting()
    # A standard project never turns off a mode set from outside, such as by an agent.
    assert set_project_hosting(tmp_path, 'standard')
    apply_hosting(tmp_path)
    assert module.shared_hosting()
    with pytest.raises(ValueError, match='hosting standard'):
        set_project_hosting(tmp_path, 'private')
    record = json.loads((tmp_path / 'project.json').read_text())
    (tmp_path / 'project.json').write_text(json.dumps({**record, 'hosting': 'maybe'}))
    with pytest.raises(ValueError, match='"hosting"'):
        read_project(tmp_path)

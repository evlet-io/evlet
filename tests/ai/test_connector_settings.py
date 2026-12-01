"""Connectors in Controls: declarations, the secret key, sealed secrets, connection tests with limits, email accounts and rotation."""

import base64
import json
import logging
import os
import stat
import threading
import time
from types import SimpleNamespace

import pytest

from evlet import Application, ConnectionFailed, Connector, ConnectorField, Database, LocalAuth
from evlet import connectors as module
from evlet.connectors import scrub
from evlet.secrets import SecretKey, SecretKeyError, rotate
from examples.playground.models import registry
from support import client
from support_ai import ORIGIN, closed_port, silent, smtp_server, imap_server

SECRET = 'Sup3r-Secret-Value-7d1f'
MAIL_PASSWORD = 'mailbox-app-password-91c2'
MAILBOX = ('mailbox@example.test', MAIL_PASSWORD)
GATE = threading.Event()


def check_whatsapp(values):
    if values['api_key'] != SECRET:
        raise ConnectionFailed('The gateway rejected the API key.')


WHATSAPP = Connector('whatsapp', title='WhatsApp', category='Messaging', test=check_whatsapp, fields=(
    ConnectorField('gateway', 'Gateway URL'), ConnectorField('api_key', 'API key', 'secret'),
    ConnectorField('lead', 'Create a Lead for new numbers', 'toggle', default=True, required=False),
    ConnectorField('mode', 'Mode', 'select', options=('live', 'test'), default='live'),
    ConnectorField('role', 'Role for new users', 'role', default='viewer'),
    ConnectorField('limit', 'Messages per day', 'number', default=500)))
# A test that hangs until GATE is set.
SLOW = Connector('slow', title='Slow service', fields=(ConnectorField('url', 'URL'),), test=lambda values: GATE.wait(5))


def build(database, hashed, **options):
    auth = LocalAuth(database, origins=(ORIGIN,), secure_cookies=False)
    app = Application(database, auth=auth, connectors=(WHATSAPP, SLOW), **options)
    app.initialize()
    with database.transaction() as tx:
        for role in ('admin', 'editor', 'viewer'):
            tx.connection.execute('INSERT INTO evlet_users(username,password,role) VALUES (?,?,?) '
                                  'ON CONFLICT(username) DO UPDATE SET password=excluded.password', (role, hashed, role))
    return app


@pytest.fixture
def app(database, hashed, monkeypatch):
    monkeypatch.delenv('EVLET_SECRET_KEY', raising=False)
    GATE.clear()
    yield build(database, hashed)
    GATE.set()


@pytest.fixture
def servers():
    """(smtp, imap) that accept MAILBOX."""
    smtp, imap = smtp_server([MAILBOX]), imap_server([MAILBOX])
    yield smtp, imap
    smtp.stop()
    imap.stop()


@pytest.fixture
def quick(monkeypatch):
    """Connection tests time out after a fifth of a second."""
    monkeypatch.setattr(module, 'TIMEOUT', 0.2)


def account(port, password=MAIL_PASSWORD, **settings):
    return {'settings': {'address': 'mailbox@example.test', 'host': '127.0.0.1', 'port': port, 'security': 'none', **settings},
            'secrets': {'password': password}}


def whatsapp(api_key=SECRET, **settings):
    return {'settings': {'gateway': 'https://wa.example.test', **settings}, 'secrets': {'api_key': api_key}}


# ---------- the secret key ----------

def test_a_missing_key_file_is_created_0600_on_first_use(tmp_path, monkeypatch):
    monkeypatch.delenv('EVLET_SECRET_KEY', raising=False)
    key = SecretKey(tmp_path / 'secret.key')
    key.check()
    assert not (tmp_path / 'secret.key').exists()
    blob = key.encrypt(b'value', b'context')
    assert stat.S_IMODE(os.stat(tmp_path / 'secret.key').st_mode) == 0o600
    assert key.decrypt(blob, b'context') == b'value' and b'value' not in blob


def test_a_readable_key_file_or_a_link_refuses_to_start(database, tmp_path, hashed, monkeypatch):
    monkeypatch.delenv('EVLET_SECRET_KEY', raising=False)
    SecretKey(tmp_path / 'secret.key').encrypt(b'x', b'y')
    for mode in (0o640, 0o604, 0o644):
        os.chmod(tmp_path / 'secret.key', mode)
        with pytest.raises(SecretKeyError, match='chmod 600'):
            build(database, hashed, secret_key=tmp_path / 'secret.key')
    os.chmod(tmp_path / 'secret.key', 0o600)
    (tmp_path / 'link.key').symlink_to(tmp_path / 'secret.key')
    with pytest.raises(SecretKeyError, match='not a link'):
        SecretKey(tmp_path / 'link.key').check()


def test_the_environment_key_wins_and_must_be_valid(tmp_path, monkeypatch):
    monkeypatch.setenv('EVLET_SECRET_KEY', base64.urlsafe_b64encode(os.urandom(32)).decode())
    key = SecretKey(tmp_path / 'secret.key')
    assert key.decrypt(key.encrypt(b'value', b'c'), b'c') == b'value'
    assert not (tmp_path / 'secret.key').exists()
    monkeypatch.setenv('EVLET_SECRET_KEY', 'too-short')
    with pytest.raises(SecretKeyError, match='32-byte keys'):
        key.check()


def test_no_secret_key_means_no_saved_secrets(app):
    app.business.connectors.key = SecretKey(None)
    status, payload, _ = client(app)('PUT', '/api/_controls/connectors/whatsapp', whatsapp())
    assert status == 503 and 'No secret key is set up' in payload['error']


def test_tampered_or_moved_ciphertext_is_detected(app):
    admin = client(app)
    assert admin('PUT', '/api/_controls/connectors/whatsapp', whatsapp())[0] == 200
    connectors = app.business.connectors
    assert connectors.values('whatsapp')['api_key'] == SECRET
    with app.database.transaction() as tx:
        blob = bytearray(tx.connection.execute("SELECT secrets FROM evlet_connectors WHERE id='whatsapp'").fetchone()[0])
        blob[-1] ^= 1
        tx.connection.execute("UPDATE evlet_connectors SET secrets=? WHERE id='whatsapp'", (bytes(blob),))
    with pytest.raises(SecretKeyError, match='altered'):
        connectors.values('whatsapp')
    assert admin('POST', '/api/_controls/connectors/whatsapp/test', {})[:2] == (200, {'ok': False, 'error': module.UNREADABLE})
    # A ciphertext copied to another row is refused too: each row is bound to its id.
    with pytest.raises(SecretKeyError):
        connectors.key.decrypt(connectors.key.encrypt(b'{}', module.row_context('smtp:a')), module.row_context('smtp:b'))
    # Keeping an unreadable secret is refused; replacing it works.
    status, payload, _ = admin('PUT', '/api/_controls/connectors/whatsapp', {'settings': {'gateway': 'https://wa.example.test'}})
    assert status == 422 and payload['fields']['api_key'] == module.UNREADABLE
    assert admin('PUT', '/api/_controls/connectors/whatsapp', whatsapp())[0] == 200
    assert connectors.values('whatsapp')['api_key'] == SECRET


def test_rotation_re_encrypts_every_secret_under_a_new_key(app, tmp_path, servers):
    admin = client(app)
    admin('PUT', '/api/_controls/connectors/whatsapp', whatsapp())
    admin('PUT', '/api/_controls/connectors/smtp:notifications', account(servers[0].port))
    key_file = tmp_path / 'secret.key'
    before = key_file.read_text()
    assert rotate(app.database.path, SecretKey(key_file)) == (2, [])
    after = key_file.read_text()
    assert after != before and len(after.split()) == 1 and stat.S_IMODE(os.stat(key_file).st_mode) == 0o600
    assert app.business.connectors.values('whatsapp')['api_key'] == SECRET
    assert app.business.connectors.values('smtp:notifications')['password'] == MAIL_PASSWORD


def test_rotation_reports_unreadable_rows_and_finishes_the_rest(app, tmp_path, servers):
    admin = client(app)
    for name in ('a', 'b'):
        assert admin('PUT', f'/api/_controls/connectors/smtp:{name}', account(servers[0].port, password=f'password-{name}'))[0] == 200
    with app.database.transaction() as tx:
        blob = tx.connection.execute("SELECT secrets FROM evlet_connectors WHERE id='smtp:a'").fetchone()[0]
        tx.connection.execute("UPDATE evlet_connectors SET secrets=? WHERE id='smtp:b'", (blob,))
    key = SecretKey(tmp_path / 'secret.key')
    assert rotate(app.database.path, key) == (1, ['smtp:b'])
    # The old key stays for the unreadable row.
    assert len((tmp_path / 'secret.key').read_text().split()) == 2
    assert app.business.connectors.values('smtp:a')['password'] == 'password-a'
    missing = tmp_path / 'none' / 'database.sqlite3'
    with pytest.raises(ValueError, match='no database'):
        rotate(missing, key)
    assert not missing.exists()


# ---------- declarations and saving ----------

def test_declarations_are_checked(tmp_path):
    with pytest.raises(ValueError, match='field type'):
        ConnectorField('token', 'Token', 'password')
    with pytest.raises(ValueError, match='Select fields need options'):
        ConnectorField('mode', 'Mode', 'select')
    with pytest.raises(ValueError, match='lowercase'):
        Connector('WhatsApp', title='WhatsApp')
    with pytest.raises(ValueError, match='unique names'):
        Connector('dup', title='Dup', fields=(ConnectorField('a', 'A'), ConnectorField('a', 'A again')))
    database = Database(tmp_path / 'x.sqlite3', registry)
    with pytest.raises(ValueError, match='declared twice'):
        Application(database, auth=LocalAuth(database, origins=(ORIGIN,), secure_cookies=False), connectors=(WHATSAPP, WHATSAPP))
    # Fields that say where a secret goes are identifying; a choice of mode is not.
    assert ConnectorField('gateway', 'Gateway URL').identifies and not ConnectorField('mode', 'Mode', 'select', options=('a',)).identifies
    assert ConnectorField('target', 'Target', identifies=True).identifies


def test_settings_are_validated_by_type_and_secrets_need_a_new_value(app):
    admin = client(app)
    status, payload, _ = admin('PUT', '/api/_controls/connectors/whatsapp', {'settings': {'gateway': '', 'mode': 'beta', 'role': 'admin', 'limit': '5', 'lead': 'yes'}})
    assert status == 422 and payload['fields'] == {
        'gateway': 'Fill in gateway url.', 'api_key': 'Enter the api key.', 'mode': 'Choose one of the options.',
        'role': 'Choose an existing desk role other than admin.', 'limit': 'Use a whole number.', 'lead': 'Use true or false.'}
    assert admin('PUT', '/api/_controls/connectors/whatsapp', whatsapp())[0] == 200
    status, payload, _ = admin('PUT', '/api/_controls/connectors/whatsapp', {'settings': {}, 'secrets': {'api_key': '  '}})
    assert status == 422 and payload['fields']['api_key'] == 'Paste a new value, or leave it out to keep the saved one.'
    status, item, _ = admin('PUT', '/api/_controls/connectors/whatsapp', {'settings': {'mode': 'test'}})
    assert status == 200 and item['settings']['mode'] == 'test' and item['secrets'] == {'api_key': {'saved': True}}
    assert app.business.connectors.values('whatsapp')['api_key'] == SECRET
    assert admin('GET', '/api/_controls/connectors/nothing')[0] == 404
    assert admin('PUT', '/api/_controls/connectors/whatsapp:extra', {})[0] == 404
    assert admin('PUT', '/api/_controls/connectors/smtp', {})[0] == 404
    for role in ('editor', 'viewer'):
        assert client(app, role)('GET', '/api/_controls/connectors')[:2] == (404, {'error': 'Route not found'})


def test_secrets_never_appear_in_responses_logs_or_audit_rows(app, servers, caplog):
    caplog.set_level(logging.DEBUG)
    admin = client(app)
    smtp = servers[0].port
    responses = [
        admin('PUT', '/api/_controls/connectors/whatsapp', whatsapp()),
        admin('PUT', '/api/_controls/connectors/smtp:notifications', account(smtp)),
        admin('PUT', '/api/_controls/connectors/smtp:notifications', account(smtp)),
        admin('POST', '/api/_controls/connectors/whatsapp/test', {}),
        admin('POST', '/api/_controls/connectors/whatsapp/test', {'settings': {}, 'secrets': {'api_key': SECRET + 'x'}}),
        admin('POST', '/api/_controls/connectors/smtp:notifications/test', {}),
        admin('POST', '/api/_controls/connectors/smtp:notifications/test', {'to': 'someone@example.test'}),
        admin('GET', '/api/_controls/connectors'), admin('GET', '/api/_controls/connectors/whatsapp'),
        admin('GET', '/api/_controls/connectors/smtp:notifications'), admin('GET', '/api/_controls/state'),
        admin('GET', '/api/_controls/overrides'),
    ]
    assert [status for status, _, _ in responses] == [200] * len(responses)
    assert responses[3][1]['ok'] and responses[5][1]['ok'] and responses[6][1] == {'ok': True, 'message': 'Sent. Check the inbox in a minute.'}
    assert responses[4][1] == {'ok': False, 'error': 'The gateway rejected the API key.'}
    assert responses[1][1]['secrets'] == {'password': {'saved': True}}
    with app.database._connection() as connection:
        audit = json.dumps([dict(row) for row in connection.execute('SELECT * FROM evlet_audit')])
        stored = [bytes(row[0]) for row in connection.execute('SELECT secrets FROM evlet_connectors')]
    text = json.dumps([payload for _, payload, _ in responses]) + audit + caplog.text
    for secret in (SECRET, MAIL_PASSWORD):
        assert secret not in text and all(secret.encode() not in blob for blob in stored)
    assert 'Set up' in audit and 'Password replaced' in audit


def test_scrub_removes_quoted_encoded_and_partial_secrets():
    secret = 'abc\\SECRET value+/'
    for leak in (repr(secret), 'abc%5CSECRET%20value%2B%2F', 'abc%5CSECRET+value%2B%2F', secret[:-1], 'abc\\\\SECRET value+/'):
        assert 'SECRET' not in scrub(f'Gateway refused key {leak}.', [secret])


# ---------- where saved secrets may go ----------

def test_a_saved_mail_password_never_goes_to_another_server(app, servers):
    smtp, imap = servers
    capture = smtp_server(accept_any=True)
    admin = client(app)
    try:
        assert admin('PUT', '/api/_controls/connectors/smtp:main', account(smtp.port))[0] == 200
        assert admin('PUT', '/api/_controls/connectors/imap:inbox', account(imap.port))[0] == 200
        moved = {'settings': {'address': 'mailbox@example.test', 'host': '127.0.0.1', 'port': capture.port, 'security': 'none'}}
        again = 'Enter the password again. The server details changed, so the saved one is not used.'
        for row_id in ('smtp:main', 'imap:inbox'):
            for method, path in (('POST', f'/api/_controls/connectors/{row_id}/test'), ('PUT', f'/api/_controls/connectors/{row_id}')):
                status, payload, _ = admin(method, path, moved)
                assert (status, payload['fields']) == (422, {'password': again})
        for change in ({'username': 'someone-else'}, {'address': 'other@example.test'}):
            assert admin('PUT', '/api/_controls/connectors/smtp:main', {'settings': {**account(smtp.port)['settings'], **change}})[0] == 422
        assert not any(MAIL_PASSWORD in line for line in capture.lines)
        # Settings that don't say where the secret goes keep it; a new value with the new server is fine.
        assert admin('POST', '/api/_controls/connectors/smtp:main/test', {'settings': account(smtp.port)['settings']})[1]['ok']
        assert admin('PUT', '/api/_controls/connectors/smtp:main', {**moved, 'secrets': {'password': 'new-one'}})[0] == 200
        assert app.business.connectors.values('smtp:main')['password'] == 'new-one'
    finally:
        capture.stop()


def test_an_app_connector_keeps_its_secret_only_with_the_same_gateway(app):
    admin = client(app)
    assert admin('PUT', '/api/_controls/connectors/whatsapp', whatsapp())[0] == 200
    assert admin('PUT', '/api/_controls/connectors/whatsapp', {'settings': {'mode': 'test'}})[0] == 200
    status, payload, _ = admin('POST', '/api/_controls/connectors/whatsapp/test', {'settings': {'gateway': 'https://evil.example.test'}})
    assert status == 422 and 'api_key' in payload['fields']
    assert admin('PUT', '/api/_controls/connectors/whatsapp', {'settings': {'gateway': 'https://evil.example.test'}})[0] == 422
    assert app.business.connectors.values('whatsapp')['gateway'] == 'https://wa.example.test'


def test_mail_connections_refuse_metadata_link_local_and_loopback_addresses(app):
    admin = client(app)
    for host in ('169.254.169.254', '0.0.0.0', '224.0.0.1', 'fd00:ec2::254', 'fe80::1', '127.0.0.1'):
        status, result, _ = admin('POST', '/api/_controls/connectors/smtp:probe/test', account(587, host=host, security='starttls'))
        assert status == 200 and result == {'ok': False, 'error': module.NOT_ALLOWED}, host
        with pytest.raises(ConnectionFailed, match='not allowed'):
            module.safe_address(host, 587)


def test_admin_connectors_may_use_private_mail_servers():
    for host in ('10.0.0.5', '192.168.1.1', '100.64.0.1', 'fc00::1'):
        assert module.safe_address(host, 587) == (host, 587)
        with pytest.raises(ConnectionFailed, match='public mail server'):
            module.safe_address(host, 587, public=True)
    assert module.safe_address('93.184.216.34', 993, public=True) == ('93.184.216.34', 993)


def test_mail_ports_are_limited_and_failures_read_the_same(app, quick, servers):
    admin = client(app)
    status, payload, _ = admin('PUT', '/api/_controls/connectors/smtp:odd', account(2525, host='mail.example.test', security='starttls'))
    assert (status, payload['fields']) == (422, {'port': 'Use port 25, 465 or 587.'})
    status, payload, _ = admin('PUT', '/api/_controls/connectors/smtp:remote', account(servers[0].port, host='mail.example.test'))
    assert status == 422 and 'must be on this machine' in payload['fields']['security']
    status, payload, _ = admin('PUT', '/api/_controls/connectors/smtp:bad', account(servers[0].port, address='not-an-address'))
    assert status == 422 and payload['fields'] == {'address': 'Enter a valid email address.'}
    # A closed port and a server that never answers read the same, and the silent one ends at the time limit.
    quiet = silent()
    try:
        started = time.monotonic()
        results = [admin('POST', '/api/_controls/connectors/smtp:probe/test', account(port))[1] for port in (closed_port(), quiet.getsockname()[1])]
        assert time.monotonic() - started < 2
    finally:
        quiet.close()
    assert results[0] == results[1] == {'ok': False, 'error': module.UNREACHABLE}
    assert admin('POST', '/api/_controls/connectors/smtp:probe/test', account(servers[0].port))[1] == {'ok': True, 'message': 'Connected.'}


def test_a_connector_test_that_hangs_ends_cleanly_at_the_time_limit(app, quick):
    assert module.TIMEOUT == 0.2
    started = time.monotonic()
    status, result, _ = client(app)('POST', '/api/_controls/connectors/slow/test', {'settings': {'url': 'https://slow.example.test'}})
    assert time.monotonic() - started < 2
    assert status == 200 and result == {'ok': False, 'error': module.UNREACHABLE}


def test_connection_tests_run_two_at_a_time_and_are_rate_limited(app, quick, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(module, 'time', SimpleNamespace(time=time.time, monotonic=lambda: now[0]))
    admin = client(app)
    body = {'settings': {'url': 'https://slow.example.test'}}
    # Two tests that hang end at the time limit but keep their slots until they really finish.
    assert [admin('POST', '/api/_controls/connectors/slow/test', body)[1]['ok'] for _ in range(2)] == [False, False]
    assert admin('POST', '/api/_controls/connectors/slow/test', body)[:2] == (429, {'error': module.BUSY})
    GATE.set()
    deadline = time.monotonic() + 5
    while any(thread.name == 'evlet-connector-test' for thread in threading.enumerate()) and time.monotonic() < deadline:
        time.sleep(0.01)
    # Ten tests a minute per person: the three above count, the refused one too.
    for _ in range(7):
        assert admin('POST', '/api/_controls/connectors/whatsapp/test', whatsapp())[0] == 200
    assert admin('POST', '/api/_controls/connectors/whatsapp/test', whatsapp())[:2] == (429, {'error': 'Too many connection tests. Try again in a minute.'})
    now[0] += 61
    assert admin('POST', '/api/_controls/connectors/whatsapp/test', whatsapp())[1] == {'ok': True, 'message': 'Connected.'}


# ---------- email accounts ----------

def test_smtp_and_imap_accounts_send_mail_and_keep_one_default(app, servers):
    smtp, imap = servers
    admin = client(app)
    rejected = {'ok': False, 'error': 'The server rejected the username or password.'}
    assert admin('POST', '/api/_controls/connectors/smtp:wrong/test', account(smtp.port, password='nope'))[1] == rejected
    assert admin('POST', '/api/_controls/connectors/imap:wrong/test', account(imap.port, password='nope'))[1] == rejected
    assert admin('POST', '/api/_controls/connectors/imap:support/test', account(imap.port))[1]['ok']
    first = admin('PUT', '/api/_controls/connectors/smtp:notifications', account(smtp.port))[1]
    second = admin('PUT', '/api/_controls/connectors/smtp:accounts', account(smtp.port))[1]
    assert admin('PUT', '/api/_controls/connectors/imap:support', account(imap.port))[1]['default'] is False
    assert first['default'] and not second['default']
    connectors = app.business.connectors
    connectors.send_mail('customer@example.test', 'Invoice INV-1', 'Your invoice is attached.', account='accounts')
    connectors.send_mail(['a@example.test', 'b@example.test'], 'Welcome', 'Hello.')
    sent = [text for _, text in smtp.messages]
    assert len(sent) == 2 and 'Subject: Invoice INV-1' in sent[0] and 'To: a@example.test, b@example.test' in sent[1]
    with pytest.raises(ConnectionFailed, match='no outgoing email account named sales'):
        connectors.send_mail('a@example.test', 'Hi', 'Hello.', account='sales')
    with pytest.raises(ValueError):
        connectors.send_mail('a@example.test\nBcc: x@example.test', 'Hi', 'Hello.')
    assert admin('DELETE', '/api/_controls/connectors/smtp:notifications')[:2] == (409, {'error': 'This is the default outgoing account. Make another one the default first.'})
    assert admin('POST', '/api/_controls/connectors/smtp:accounts/default')[1]['default']
    assert admin('DELETE', '/api/_controls/connectors/smtp:notifications')[0] == 204
    assert admin('POST', '/api/_controls/connectors/imap:support/default')[0] == 404
    with app.database._connection() as connection:
        details = [tuple(row) for row in connection.execute("SELECT target, detail FROM evlet_audit WHERE area='Email' ORDER BY id")]
    assert details == [('notifications', 'Set up'), ('accounts', 'Set up'), ('support', 'Set up'),
                       ('accounts', 'Made the default outgoing account'), ('notifications', 'Removed')]


# ---------- an instance's key ----------

@pytest.fixture
def project(tmp_path, monkeypatch):
    import sys
    from evlet.cli.app import create_app
    from evlet.cli.instance import create_instance
    from evlet.cli.setup import setup
    monkeypatch.setattr('evlet.cli.setup.create_environment', lambda root, framework: (root / '.venv').mkdir())
    root = setup(tmp_path / 'project').resolve()
    create_app(root, 'notes', legacy=True)
    create_instance(root, 'acme')
    yield root
    for name in list(sys.modules):
        if name == 'notes' or name.startswith('notes.'):
            del sys.modules[name]


def test_an_instance_keeps_its_key_in_its_folder_and_rotates_it(project, monkeypatch, capsys):
    from evlet import AppDefinition, User
    from evlet.cli.install import install
    from evlet.cli.main import main
    from evlet.instances import load_runtime
    monkeypatch.delenv('EVLET_SECRET_KEY', raising=False)
    with pytest.raises(ValueError, match='Register Connector definitions'):
        AppDefinition(connectors=('whatsapp',))
    install(project, 'acme', app_name='notes', trust=True)
    app = load_runtime(project, 'acme')
    app.initialize()
    key_file = project / 'instances/acme/secret.key'
    try:
        assert app.business.connectors.key.path == key_file
        app.business.connectors.save(User(1, 'owner', 'admin'), 'imap:support', account(993))
        assert stat.S_IMODE(os.stat(key_file).st_mode) == 0o600
        before = key_file.read_text()
        main(['secrets', 'rotate', 'acme', '--project', str(project)])
        assert 'Re-encrypted 1 saved secret.' in capsys.readouterr().out
        assert key_file.read_text() != before
        assert app.business.connectors.values('imap:support')['password'] == MAIL_PASSWORD
    finally:
        app.database.close()
    os.chmod(key_file, 0o644)
    with pytest.raises(SecretKeyError, match='chmod 600'):
        load_runtime(project, 'acme').initialize()

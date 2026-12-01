"""Development sign-in links: one use, loopback only, a normal session; evlet dev, serve, dev-link and users commands."""

import asyncio
import base64
import getpass
import json
import os
from pathlib import Path

import pytest

from evlet import DevSignIn
from evlet import devlink
from evlet.auth import AccessError
from evlet.cli import serve as serving
from evlet.cli.main import main, parser
from evlet.devlink import issue
from evlet.settings import totp
from support_access import Clock, cookie_of, step

GOOD = 'a long enough password'
PROTECT = [(b'origin', b'http://127.0.0.1:8000'), (b'x-evlet-request', b'1')]


def call(app, method, path, *, cookie=None, headers=(), client='127.0.0.1', server='127.0.0.1', body=None):
    async def run():
        route, _, query = path.partition('?')
        sent = [(b'host', b'127.0.0.1:8000'), *headers]
        if cookie:
            sent.append((b'cookie', cookie.encode()))
        if body is not None:
            sent.append((b'content-type', b'application/json'))
        messages = []
        events = [{'type': 'http.request', 'body': json.dumps(body).encode() if body is not None else b''}]

        async def receive():
            return events.pop(0) if events else {'type': 'http.disconnect'}

        async def send(event):
            messages.append(event)
        await app({'type': 'http', 'method': method, 'path': route, 'query_string': query.encode(), 'headers': sent,
                   'client': (client, 50000), 'server': (server, 8000)}, receive, send)
        return messages[0]['status'], dict(messages[0]['headers']), b''.join(event.get('body', b'') for event in messages[1:])
    return asyncio.run(run())


def session(app, cookie):
    return json.loads(call(app, 'GET', '/api/auth/session', cookie=cookie)[2])


def post(app, path, body, cookie, csrf):
    return call(app, 'POST', path, body=body, cookie=cookie, headers=[*PROTECT, (b'x-csrf-token', csrf.encode())])


class _Serving(Exception):
    """Ends the lifespan loop after startup, as a running dev server would leave it."""


def start(app, capsys, announce=True, **options):
    """Run DevSignIn's startup and return what it printed."""
    async def run():
        events = [{'type': 'lifespan.startup'}]

        async def receive():
            if not events:
                raise _Serving()
            return events.pop(0)

        async def send(message):
            pass
        try:
            await DevSignIn(app, announce=announce, **options)({'type': 'lifespan'}, receive, send)
        except _Serving:
            pass
    asyncio.run(run())
    return capsys.readouterr().out


def usernames(app):
    with app.database._connection() as connection:
        return [row['username'] for row in connection.execute('SELECT username FROM evlet_users ORDER BY id')]


def accounts(app):
    with app.database._connection() as connection:
        return [tuple(row) for row in connection.execute('SELECT username, role, active FROM evlet_users ORDER BY id')]


def user_audit(app):
    with app.database._connection() as connection:
        return [tuple(row) for row in connection.execute("SELECT actor, target, detail FROM evlet_audit WHERE area='Users' ORDER BY id")]


@pytest.fixture
def playground(tmp_path):
    from evlet.cli.playground import playground_app
    app = playground_app(tmp_path / 'demo')
    yield app
    app.database.close()


def test_a_link_signs_in_once_with_a_normal_session(playground):
    app = DevSignIn(playground)
    token, username = issue(playground.database)
    # No demo account: a new Playground has only the Administrator, and links default to it.
    assert username == 'admin' and usernames(playground) == ['admin']
    with playground.database._connection() as connection:
        stored = connection.execute('SELECT hash FROM evlet_dev_links').fetchone()['hash']
    assert token not in stored and stored == devlink._digest(token)
    status, headers, _ = call(app, 'GET', f'/_dev/signin?token={token}', headers=[(b'user-agent', b'Browser')])
    assert status == 302 and headers[b'location'] == b'/'
    cookie = headers[b'set-cookie'].decode()
    assert 'HttpOnly' in cookie and 'SameSite=Strict' in cookie and cookie.startswith('evlet_session=')
    assert session(app, cookie_of(headers))['user']['username'] == 'admin'
    with playground.database._connection() as connection:
        row = connection.execute('SELECT realm, agent, two_step FROM evlet_sessions').fetchone()
        audit = connection.execute("SELECT actor, detail FROM evlet_audit WHERE detail LIKE '%development link%' ORDER BY id").fetchall()
    assert row['realm'] == 'desk' and row['agent'] == 'Browser' and row['two_step'] is not None
    assert tuple(audit[-1]) == ('admin', 'Signed in with a development link')
    # Single use: the same link never signs in again.
    status, headers, body = call(app, 'GET', f'/_dev/signin?token={token}')
    assert status == 403 and b'set-cookie' not in headers and b'evlet dev-link' in body
    assert call(app, 'GET', '/_dev/signin')[0] == 403
    assert call(app, 'GET', '/_dev/signin?token=guess')[0] == 403


def test_a_link_expires(playground, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(devlink, 'time', clock)
    token, _ = issue(playground.database)
    clock.advance(devlink.MINUTES * 60 + 1)
    status, headers, _ = call(DevSignIn(playground), 'GET', f'/_dev/signin?token={token}')
    assert status == 403 and b'set-cookie' not in headers
    with playground.database._connection() as connection:
        assert connection.execute('SELECT count(*) FROM evlet_dev_links').fetchone()[0] == 0


def test_a_link_refuses_other_clients_hosts_and_sites(playground):
    app = DevSignIn(playground)
    token, _ = issue(playground.database)
    link = f'/_dev/signin?token={token}'
    assert call(app, 'GET', link, client='192.168.1.20')[0] == 404
    assert call(app, 'GET', link, client='2001:db8::1')[0] == 404
    assert call(app, 'GET', link, server='0.0.0.0')[0] == 404
    assert call(app, 'POST', link, body={})[0] == 404
    assert call(app, 'GET', link, headers=[(b'sec-fetch-site', b'cross-site')])[0] == 403
    assert call(app, 'GET', link, headers=[(b'origin', b'https://evil.example')])[0] == 403
    # None of those used the link up.
    assert call(app, 'GET', link, client='::1')[0] == 302


def test_links_name_active_desk_users_only(playground):
    auth = playground.business.auth
    for name, role in (('owner', 'admin'), ('second', 'admin'), ('client', 'portal')):
        auth.create_user(username=name, password=GOOD, role=role)
    assert issue(playground.database)[1] == 'admin'
    assert issue(playground.database, 'owner')[1] == 'owner'
    assert issue(playground.database, 'Second')[1] == 'second'
    # Portal accounts sign in on portal hosts; desk links never name them.
    with pytest.raises(ValueError, match='No active desk user named client'):
        issue(playground.database, 'client')
    with pytest.raises(AccessError, match='built in'):
        auth.update_user(1, {'active': False})
    assert issue(playground.database)[1] == 'admin'


def test_a_linked_session_keeps_every_permission_check(playground):
    app = DevSignIn(playground)
    playground.business.auth.create_user(username='reader', password=GOOD, role='viewer')
    token, _ = issue(playground.database, 'reader')
    cookie = cookie_of(call(app, 'GET', f'/_dev/signin?token={token}')[1])
    csrf = session(app, cookie)['csrf']
    assert call(app, 'GET', '/api/customer', cookie=cookie)[0] == 200
    protect = [(b'x-evlet-request', b'1')]
    assert call(app, 'POST', '/api/customer', cookie=cookie, headers=protect, body={'customer_name': 'A'})[0] == 403
    assert call(app, 'POST', '/api/customer', cookie=cookie, headers=[*protect, (b'x-csrf-token', csrf.encode())],
                body={'customer_name': 'A'})[0] == 403
    assert call(app, 'GET', '/api/_controls/settings', cookie=cookie)[0] == 404
    # Deactivating the account ends the session like any other.
    playground.business.auth.update_user(2, {'active': False})
    assert session(app, cookie)['user'] is None


def test_startup_announces_a_link(playground, capsys):
    async def run():
        events = [{'type': 'lifespan.startup'}, {'type': 'lifespan.shutdown'}]
        sent = []

        async def receive():
            return events.pop(0)

        async def send(message):
            sent.append(message['type'])
        await DevSignIn(playground, announce=True)({'type': 'lifespan'}, receive, send)
        return sent
    assert asyncio.run(run())[0] == 'lifespan.startup.complete'
    output = capsys.readouterr().out
    assert 'The admin account has no password yet. Open this link to sign in and choose one (works once, for 10 minutes):' in output
    assert '/_dev/signin?token=' in output and 'demo-admin' not in output


def test_dev_link_finds_the_running_playground(tmp_path, monkeypatch, capsys):
    from evlet.cli.playground import playground_app
    monkeypatch.setattr(devlink.tempfile, 'gettempdir', lambda: str(tmp_path))
    monkeypatch.chdir(tmp_path)
    live = tmp_path / 'evlet-playground-live'
    live.mkdir(mode=0o700)
    playground = playground_app(live)
    with pytest.raises(SystemExit):
        main(['dev-link'])
    assert 'No evlet playground is running' in capsys.readouterr().err
    devlink.write_marker(live, 8000)
    # A folder anyone can write and a stopped server are ignored.
    shared = tmp_path / 'evlet-playground-shared'
    shared.mkdir()
    shared.chmod(0o777)
    (shared / 'server.json').write_text(json.dumps({'port': 9000, 'pid': os.getpid()}))
    stopped = tmp_path / 'evlet-playground-stopped'
    stopped.mkdir(mode=0o700)
    (stopped / 'server.json').write_text(json.dumps({'port': 9001, 'pid': 2**22 + 12345}))
    assert devlink.running_playgrounds() == [(8000, live)]
    with pytest.raises(SystemExit):
        main(['dev-link', '--port', '8123'])
    assert 'on port 8123' in capsys.readouterr().err
    main(['dev-link'])
    output = capsys.readouterr().out
    assert 'The admin account has no password yet' in output and 'http://127.0.0.1:8000/_dev/signin?token=' in output
    token = output.split('token=')[1].split()[0]
    assert call(DevSignIn(playground), 'GET', f'/_dev/signin?token={token}')[0] == 302
    playground.database.close()


def test_link_options_parse():
    args = parser().parse_args(['playground', '--no-link', '--user', 'owner'])
    assert args.no_link and args.user == 'owner'
    args = parser().parse_args(['dev', '--user', 'owner'])
    assert not args.no_link and args.user == 'owner'
    with pytest.raises(SystemExit):
        parser().parse_args(['serve', 'acme', '--user', 'owner'])


def test_framework_source_ignores_installed_packages(monkeypatch, tmp_path):
    monkeypatch.setattr(serving, '__file__', str(tmp_path / 'lib/python3.12/site-packages/evlet/cli/serve.py'))
    assert serving.framework_source() is None
    monkeypatch.setattr(serving, '__file__', str(tmp_path / 'checkout/evlet/cli/serve.py'))
    assert serving.framework_source() == (tmp_path / 'checkout' / 'evlet').resolve()


# ---------- an instance in a project ----------

def development_environment(monkeypatch, project, link='1', user=None):
    for key, value in (('PROJECT', str(project)), ('INSTANCE', 'acme'), ('PORT', '8000'), ('LINK', link)):
        monkeypatch.setenv('EVLET_CLI_' + key, value)
    if user:
        monkeypatch.setenv('EVLET_CLI_LINK_USER', user)
    else:
        monkeypatch.delenv('EVLET_CLI_LINK_USER', raising=False)


def test_dev_registers_the_link_and_serve_never_does(instance, monkeypatch, capsys):
    project, app = instance
    app.business.auth.create_user(username='owner', password=GOOD, role='admin')
    token, _ = issue(app.database, 'owner')
    # The served application has no such route.
    assert call(app, 'GET', f'/_dev/signin?token={token}')[0] == 404
    captured, options = [], {}
    monkeypatch.setattr(serving, 'run_server', lambda application, **kwargs: (captured.append(application), options.update(kwargs)))
    serving.serve(project, 'acme')
    target = captured[-1]
    while target is not None:
        assert not isinstance(target, DevSignIn)
        target = getattr(target, 'app', None)
    # serve says how to set the password from the shell, never prints a link.
    out = capsys.readouterr().out
    assert 'The built-in Administrator has no password yet. Set one with: evlet users set-password acme admin' in out
    assert '_dev/signin' not in out
    serving.serve(project, 'acme', development=True, user='owner')
    assert captured[-1] == 'evlet.cli.serve:development_factory'
    # The source checkout is watched alongside apps and the instance; an installed package is not.
    package = Path(serving.__file__).resolve().parent.parent
    assert options['reload_dirs'] == [str(project / 'apps'), str(project / 'instances' / 'acme'), str(package)]
    monkeypatch.setattr(serving, 'framework_source', lambda: None)
    serving.serve(project, 'acme', development=True)
    assert options['reload_dirs'] == [str(project / 'apps'), str(project / 'instances' / 'acme')]
    development_environment(monkeypatch, project, user='owner')
    factory = serving.development_factory()
    assert isinstance(factory, DevSignIn) and factory.announce and factory.user == 'owner'
    development_environment(monkeypatch, project)
    assert serving.development_factory().user is None
    development_environment(monkeypatch, project, link='0')
    assert not serving.development_factory().announce
    status, headers, _ = call(DevSignIn(app), 'GET', f'/_dev/signin?token={token}')
    assert status == 302 and b'set-cookie' in headers


def test_dev_prints_a_link_for_the_administrator_who_then_sets_a_password_and_two_step(instance, capsys):
    _, app = instance
    out = start(app, capsys)
    # Nothing new is created: the instance already has its Administrator, without a password.
    assert accounts(app) == [('admin', 'admin', 1)]
    assert 'The admin account has no password yet. Open this link to sign in and choose one (works once, for 10 minutes):' in out
    token = out.split('token=')[1].split()[0]
    status, headers, _ = call(DevSignIn(app), 'GET', f'/_dev/signin?token={token}')
    assert status == 302
    cookie = cookie_of(headers)
    current = session(app, cookie)
    assert current['user']['username'] == 'admin' and current['password_needed'] is True
    # Admin accounts follow config.py's minimum, 15 by default.
    status, _, body = post(app, '/api/auth/password', {'password': 'short'}, cookie, current['csrf'])
    assert status == 422 and b'at least 15' in body
    # Admins need two-step sign-in: the password is saved, this session ends and the answer is the set-up.
    status, headers, body = post(app, '/api/auth/password', {'password': GOOD}, cookie, current['csrf'])
    answer = json.loads(body)
    assert status == 200 and answer['two_step'] == 'setup' and answer['ticket'] and answer['secret']
    assert b'Max-Age=0' in headers[b'set-cookie'] and session(app, cookie)['user'] is None
    raw = base64.b32decode(answer['secret'] + '=' * (-len(answer['secret']) % 8))
    status, headers, body = call(app, 'POST', '/api/auth/login', body={'ticket': answer['ticket'], 'code': totp(raw, step())}, headers=PROTECT)
    assert status == 200 and json.loads(body)['backup_codes']
    current = session(app, cookie_of(headers))
    assert current['user']['username'] == 'admin' and 'password_needed' not in current
    # Only a first password: another one goes through Settings with the current one.
    status, _, body = post(app, '/api/auth/password', {'password': 'yet another long password'}, cookie_of(headers), current['csrf'])
    assert status == 409 and b'already has a password' in body
    assert ('admin', 'admin', 'First password set') in user_audit(app)
    assert 'Sign in as admin (works once' in start(app, capsys)


def test_without_required_two_step_the_first_password_keeps_the_session(instance):
    _, app = instance
    app.business.controls.two_step_required = lambda role: False
    token, _ = issue(app.database)
    cookie = cookie_of(call(DevSignIn(app), 'GET', f'/_dev/signin?token={token}')[1])
    status, headers, body = post(app, '/api/auth/password', {'password': GOOD}, cookie, session(app, cookie)['csrf'])
    assert status == 200 and json.loads(body) == {'password': True} and b'set-cookie' not in headers
    current = session(app, cookie)
    assert current['user']['username'] == 'admin' and 'password_needed' not in current


def test_dev_user_names_another_account_and_no_link_prints_nothing(instance, capsys):
    _, app = instance
    assert start(app, capsys, announce=False) == ''
    # Setup stays in the browser.
    assert app.business.auth.setup_needed() and accounts(app) == [('admin', 'admin', 1)]
    app.business.auth.create_user(username='boss', password=GOOD, role='editor')
    assert 'Sign in as boss (works once' in start(app, capsys, user='Boss')
    assert 'No sign-in link: No active desk user named nobody' in start(app, capsys, user='nobody')


def test_the_dev_link_command_for_an_instance(instance, capsys):
    project, app = instance
    app.business.auth.create_user(username='owner', password=GOOD, role='admin')
    main(['dev-link', '--project', str(project)])
    output = capsys.readouterr().out
    assert 'The admin account has no password yet' in output and 'http://127.0.0.1:8000/_dev/signin?token=' in output
    main(['dev-link', '--project', str(project), '--user', 'owner'])
    output = capsys.readouterr().out
    assert 'Sign in as owner' in output
    token = output.split('token=')[1].split()[0]
    assert call(DevSignIn(app), 'GET', f'/_dev/signin?token={token}')[0] == 302
    main(['dev-link', '--project', str(project), '--port', '8123'])
    assert 'http://127.0.0.1:8123/_dev/signin?token=' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(['dev-link', '--project', str(project), '--user', 'nobody'])
    assert 'No active desk user named nobody' in capsys.readouterr().err


def test_users_set_password_checks_the_minimum_ends_sessions_and_audits(instance, monkeypatch, capsys):
    project, app = instance
    app.business.auth.create_user(username='owner', password=GOOD, role='admin')
    token, _ = issue(app.database, 'owner')
    cookie = cookie_of(call(DevSignIn(app), 'GET', f'/_dev/signin?token={token}')[1])
    assert session(app, cookie)['user']['username'] == 'owner'

    def answers(*values):
        queue = list(values)
        monkeypatch.setattr(getpass, 'getpass', lambda prompt='': queue.pop(0))
    set_password = ['users', 'set-password', 'acme', 'owner', '--project', str(project)]
    answers('short', 'short')
    with pytest.raises(SystemExit):
        main(set_password)
    assert 'Use between 15 and 128 characters' in capsys.readouterr().err
    assert session(app, cookie)['user']['username'] == 'owner'
    answers('another long password', 'different long password')
    with pytest.raises(SystemExit):
        main(set_password)
    assert 'differ' in capsys.readouterr().err
    answers('another long password', 'another long password')
    main(set_password)
    out = capsys.readouterr()
    assert 'another long password' not in out.out + out.err
    assert session(app, cookie)['user'] is None
    assert call(app, 'POST', '/api/auth/login', body={'username': 'owner', 'password': 'another long password'}, headers=PROTECT)[0] == 200
    assert call(app, 'POST', '/api/auth/login', body={'username': 'owner', 'password': GOOD}, headers=PROTECT)[0] == 401
    assert user_audit(app)[-1][:2] == ('cli', 'owner') and 'Password set' in user_audit(app)[-1][2]
    answers(GOOD, GOOD)
    with pytest.raises(SystemExit):
        main(['users', 'set-password', 'acme', 'nobody', '--project', str(project)])
    assert 'No user' in capsys.readouterr().err
    # Once the Administrator has a password, serve says nothing about it.
    answers(GOOD, GOOD)
    main(['users', 'set-password', 'acme', 'admin', '--project', str(project)])
    capsys.readouterr()
    monkeypatch.setattr(serving, 'run_server', lambda application, **kwargs: None)
    serving.serve(project, 'acme')
    assert 'no password' not in capsys.readouterr().out


def test_users_set_email_sets_the_administrators_email(instance, capsys):
    project, app = instance
    main(['users', 'set-email', 'acme', 'admin', 'ops@example.test', '--project', str(project)])
    assert capsys.readouterr().out == 'Email for admin is now ops@example.test.\n'
    with app.database._connection() as connection:
        assert connection.execute("SELECT p.email FROM evlet_user_profile p JOIN evlet_users u ON u.id=p.user_id "
                                  "WHERE u.username='admin'").fetchone()[0] == 'ops@example.test'
    assert user_audit(app)[-1] == ('cli', 'admin', 'Email set from the server shell')
    with pytest.raises(SystemExit):
        main(['users', 'set-email', 'acme', 'admin', 'not-an-email', '--project', str(project)])
    assert 'not a valid email address' in capsys.readouterr().err

"""Company sign-in (OIDC) against a loopback IdP with signed tokens: claims, keys, discovery, tickets and configuration."""

import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
from threading import Event, Thread
import time
import tomllib
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

pytest.importorskip('joserfc', reason='Optional OIDC extra is not installed')
from joserfc import jwt  # noqa: E402
from joserfc.jwk import ECKey, OctKey, RSAKey  # noqa: E402

import evlet.oidc as oidc_module  # noqa: E402
from evlet import Application, Database, LocalAuth, Registry, qb  # noqa: E402
from evlet.auth import OIDC  # noqa: E402
from evlet.oidc import OIDCFlow, ProviderError  # noqa: E402
from evlet.settings import totp  # noqa: E402
from support import PASSWORD, ROOT, copy_storage, http  # noqa: E402
from support_access import b32, cookie_of, step  # noqa: E402

REDIRECT = 'http://127.0.0.1:8000/_/oidc/callback'
FINISHED, FAILED = b'/login?oidc=finish', b'/login?oidc=error'


class Provider:
    """What the fake IdP answers; reset before each test."""
    rsa = RSAKey.generate_key(2048, parameters={'kid': 'test'})
    alternate = RSAKey.generate_key(2048, parameters={'kid': 'test'})

    def reset(self):
        self.claims, self.alg, self.key, self.wrong_key = {}, 'RS256', self.rsa, False
        self.metadata_changes, self.omit_pkce_metadata, self.metadata_status = {}, False, 200
        self.codes, self.calls = {}, {}
        self.last_token_request = self.last_authorization = None
        self.hold, self.release, self.arrived = False, Event(), Event()


@pytest.fixture(scope='module')
def idp():
    value = Provider()
    value.reset()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, data, status=200, location=None):
            raw = json.dumps(data).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            if location:
                self.send_header('Location', location)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            path = urlsplit(self.path).path
            value.calls[path] = value.calls.get(path, 0) + 1
            if path == '/.well-known/openid-configuration':
                if value.hold:
                    value.arrived.set()
                    value.release.wait(5)
                metadata = {'issuer': value.issuer, 'authorization_endpoint': value.issuer + '/authorize',
                            'token_endpoint': value.issuer + '/token', 'jwks_uri': value.issuer + '/keys',
                            'code_challenge_methods_supported': ['S256'], 'response_types_supported': ['code'],
                            'token_endpoint_auth_methods_supported': ['none', 'client_secret_basic'], **value.metadata_changes}
                if value.omit_pkce_metadata:
                    metadata.pop('code_challenge_methods_supported')
                self.send(metadata, value.metadata_status, value.issuer + '/unexpected-redirect')
            elif path == '/keys':
                self.send({'keys': [value.key.as_dict()]})
            elif path == '/authorize':
                query = {key: items[0] for key, items in parse_qs(urlsplit(self.path).query).items()}
                assert query['client_id'] == 'evlet-test' and query['response_type'] == 'code'
                assert query['scope'] == 'openid' and query['code_challenge_method'] == 'S256'
                code = secrets.token_urlsafe(16)
                value.codes[code] = query
                self.send({}, 302, query['redirect_uri'] + '?' + urlencode({'code': code, 'state': query['state'], 'iss': value.issuer}))
            else:
                self.send({}, 404)

        def do_POST(self):
            value.calls[self.path] = value.calls.get(self.path, 0) + 1
            query = {key: items[0] for key, items in parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode()).items()}
            pending = value.codes.pop(query.get('code'), None)
            if pending is None:
                self.send({'error': 'invalid_grant'}, 400)
                return
            challenge = base64.urlsafe_b64encode(hashlib.sha256(query.get('code_verifier', '').encode()).digest()).rstrip(b'=').decode()
            assert query['grant_type'] == 'authorization_code' and query['redirect_uri'] == pending['redirect_uri']
            assert challenge == pending['code_challenge']
            value.last_token_request, value.last_authorization = query, self.headers.get('Authorization')
            claims = {'iss': value.issuer, 'sub': 'staff-opaque-id', 'aud': 'evlet-test', 'exp': int(time.time()) + 120,
                      'iat': int(time.time()), 'nonce': pending['nonce'], **value.claims}
            if value.alg == 'HS256':
                key = OctKey.import_key(b'attacker-secret-at-least-32-bytes-long')
            else:
                key = value.alternate if value.wrong_key else value.key
            self.send({'id_token': jwt.encode({'alg': value.alg, 'kid': 'test'}, claims, key), 'access_token': 'provider-access-token',
                       'token_type': 'Bearer'})

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    value.issuer = f'http://127.0.0.1:{server.server_port}'
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield value
    value.release.set()
    server.shutdown()
    server.server_close()
    thread.join(3)


@pytest.fixture
def provider(idp):
    idp.reset()
    yield idp
    idp.release.set()


def company_sign_in(issuer, subjects=None):
    return OIDC(issuer, 'evlet-test', REDIRECT, subjects or {'staff-opaque-id': 'editor', 'admin-opaque-id': 'admin'})


def company_app(folder, issuer):
    database = Database(folder / 'oidc.sqlite3', Registry())
    auth = LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, oidc=company_sign_in(issuer))
    app = Application(database, auth=auth, secret_key=folder / 'secret.key')
    database.initialize()
    app.business.initialize()
    return app


@pytest.fixture(scope='module')
def company_template(tmp_path_factory, idp, hashed):
    folder = tmp_path_factory.mktemp('oidc-template')
    app = company_app(folder, idp.issuer)
    with app.database.transaction() as tx:
        tx.connection.run(qb.insert('evlet_users', username='editor', password=hashed, role='editor'))
        tx.connection.run(qb.update('evlet_users', password=hashed).where(username='admin'))
    app.database.close()
    return folder


@pytest.fixture
def configured(tmp_path, provider, company_template):
    """An application with company sign-in for editor and admin, who also have local passwords."""
    copy_storage(company_template, tmp_path)
    app = company_app(tmp_path, provider.issuer)
    yield app
    app.database.close()


def reconfigure(app, **changes):
    app.business.auth.oidc = replace(app.business.auth.oidc, **changes)
    app.business.oidc = OIDCFlow(app.business)


def begin(app):
    status, _, headers = http(app, 'GET', '/_/oidc/start')
    assert status == 303, status
    return headers[b'location'].decode(), cookie_of(headers)


def authorize(url):
    """Follow the IdP's authorization redirect; returns the callback path with its query."""
    parsed = urlsplit(url)
    connection = HTTPConnection(parsed.hostname, parsed.port, timeout=3)
    try:
        connection.request('GET', parsed.path + '?' + parsed.query)
        response = connection.getresponse()
        assert response.status == 302
        result = urlsplit(response.getheader('Location'))
        response.read()
        return result.path + '?' + result.query
    finally:
        connection.close()


def callback(app):
    url, cookie = begin(app)
    path = authorize(url)
    return http(app, 'GET', path, cookie=cookie, headers={b'sec-fetch-site': b'cross-site'}), path, cookie


def location(app):
    return callback(app)[0][2][b'location']


def finish(app, cookie, **kwargs):
    return http(app, 'POST', '/_/oidc/finish', {}, cookie=cookie, headers=kwargs.pop('headers', {b'origin': b'http://127.0.0.1:8000'}), **kwargs)


def count(app, table):
    with app.database._connection() as connection:
        return connection.run(qb.select(table, qb.count())).value()


def test_company_sign_in_uses_pkce_and_the_existing_account_and_keeps_the_local_password(configured, provider):
    app = configured
    assert http(app, 'GET', '/api/auth/session')[1]['oidc'] == {'label': 'Company sign-in', 'start': '/_/oidc/start'}
    result, path, pending = callback(app)
    assert result[0] == 303 and result[2][b'location'] == FINISHED and result[2][b'referrer-policy'] == b'no-referrer'
    receipt = cookie_of(result[2])
    status, answer, headers = finish(app, receipt)
    assert status == 200 and answer['user']['username'] == 'editor' and answer['user']['role'] == 'editor'
    assert http(app, 'GET', '/api/auth/session', cookie=cookie_of(headers))[1]['user']['username'] == 'editor'
    # The receipt and the callback are each used once.
    assert finish(app, receipt)[0] == 401
    assert http(app, 'GET', path, cookie=pending)[2][b'location'] == FAILED
    assert provider.calls['/token'] == 1 and provider.last_token_request['client_id'] == 'evlet-test'
    assert http(app, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})[0] == 200
    assert count(app, 'evlet_users') == 2


@pytest.mark.parametrize('claims', [
    {'iss': 'https://attacker.invalid'}, {'aud': 'other-client'}, {'nonce': 'wrong'}, {'exp': 1},
    pytest.param(lambda: {'iat': int(time.time()) + 600}, id='future-issued-at'),
    {'sub': ''}, {'sub': 'unknown', 'email': 'editor', 'role': 'admin'},
    {'aud': ['evlet-test', 'other']}, {'azp': 'other-client'},
    {'nonce': None}, {'exp': True}, {'exp': 'tomorrow'}, {'exp': 10**1000}, {'iat': False},
    {'aud': ['evlet-test', 'other'], 'azp': 'evil'}, {'at_hash': 'A' * 22}])
def test_untrusted_or_malformed_claims_never_issue_a_session(configured, provider, claims):
    provider.claims = claims() if callable(claims) else claims
    result, path, cookie = callback(configured)
    assert result[0] == 303 and result[2][b'location'] == FAILED
    assert http(configured, 'GET', path, cookie=cookie)[2][b'location'] == FAILED
    assert count(configured, 'evlet_sessions') == 0 and count(configured, 'evlet_users') == 2


@pytest.mark.parametrize('kind', ['symmetric algorithm', 'other key'])
def test_a_wrong_signature_or_algorithm_fails(configured, provider, kind):
    if kind == 'symmetric algorithm':
        provider.alg = 'HS256'
    else:
        provider.wrong_key = True
    assert location(configured) == FAILED


@pytest.mark.parametrize('kind', ['multiple audiences with authorized party', 'access token hash', 'ES256', 'no PKCE metadata'])
def test_accepted_token_variants(configured, provider, kind):
    if kind == 'multiple audiences with authorized party':
        provider.claims = {'aud': ['evlet-test', 'resource-api'], 'azp': 'evlet-test'}
    elif kind == 'access token hash':
        provider.claims = {'at_hash': base64.urlsafe_b64encode(hashlib.sha256(b'provider-access-token').digest()[:16]).rstrip(b'=').decode()}
    elif kind == 'ES256':
        provider.alg, provider.key = 'ES256', ECKey.generate_key('P-256', parameters={'kid': 'test'})
    else:
        provider.omit_pkce_metadata = True
    result = callback(configured)[0]
    assert result[2][b'location'] == FINISHED
    # S256 is used and verified even when the provider does not advertise it.
    assert len(provider.last_token_request['code_verifier']) == 43
    assert finish(configured, cookie_of(result[2]))[0] == 200


def test_state_is_bound_to_the_browser_and_finish_to_the_origin(configured, provider):
    url, browser = begin(configured)
    path = authorize(url)
    other = begin(configured)[1]
    assert http(configured, 'GET', path, cookie=other)[2][b'location'] == FAILED
    assert http(configured, 'GET', path.replace('state=', 'state=wrong'), cookie=browser)[2][b'location'] == FAILED
    assert provider.calls.get('/token', 0) == 0
    assert http(configured, 'GET', '/_/oidc/start', headers={b'sec-fetch-site': b'cross-site'})[0] == 403
    receipt = cookie_of(http(configured, 'GET', path, cookie=browser)[2])
    assert finish(configured, receipt, headers={})[0] == 403
    assert finish(configured, receipt, headers={b'origin': b'https://attacker.invalid'})[0] == 403
    assert finish(configured, receipt, headers={b'origin': b'http://127.0.0.1:8000', b'x-evlet-request': b''})[0] == 403
    assert finish(configured, receipt)[0] == 200


@pytest.mark.parametrize('change', ['revoke', 'deactivate', 'role'])
def test_finish_checks_the_current_generation_activity_and_realm(configured, change):
    receipt = cookie_of(callback(configured)[0][2])
    with configured.database.transaction() as tx:
        owner = tx.connection.run(qb.select('evlet_users', 'id').where(username='editor')).value()
        if change == 'revoke':
            configured.business.auth.end_sessions(tx.connection, owner)
        elif change == 'deactivate':
            tx.connection.run(qb.update('evlet_users', active=0).where(id=owner))
        else:
            tx.connection.run(qb.update('evlet_users', role='portal').where(id=owner))
    assert finish(configured, receipt)[0] == 401
    assert count(configured, 'evlet_sessions') == 0


def test_provider_mfa_claims_never_bypass_local_two_step(configured, provider):
    provider.claims = {'sub': 'admin-opaque-id', 'amr': ['mfa', 'otp'], 'acr': 'strong'}
    receipt = cookie_of(callback(configured)[0][2])
    status, pending, _ = finish(configured, receipt)
    assert status == 200 and pending['two_step'] == 'setup' and 'user' not in pending
    assert finish(configured, receipt)[0] == 401
    code = totp(b32(pending['secret']), step())
    status, answer, _ = http(configured, 'POST', '/api/auth/login', {'ticket': pending['ticket'], 'code': code})
    assert status == 200 and answer['user']['role'] == 'admin'
    assert http(configured, 'POST', '/api/auth/login', {'ticket': pending['ticket'], 'code': code})[0] == 401
    with configured.database._connection() as connection:
        assert connection.run(qb.select('evlet_sessions', 'two_step')).value() is not None


def test_a_confidential_client_uses_basic_auth_and_caches_discovery_and_keys(configured, provider):
    reconfigure(configured, client_secret='client secret:with punctuation')
    for _ in range(2):
        assert location(configured) == FINISHED
    assert provider.last_authorization.startswith('Basic ') and 'client_secret' not in provider.last_token_request
    assert provider.calls['/.well-known/openid-configuration'] == 1 and provider.calls['/keys'] == 1


def test_client_secret_post_is_used_only_when_basic_is_not_advertised(configured, provider):
    provider.metadata_changes = {'token_endpoint_auth_methods_supported': ['client_secret_post']}
    reconfigure(configured, client_secret='post-secret')
    assert location(configured) == FINISHED
    assert provider.last_authorization is None
    assert provider.last_token_request['client_id'] == 'evlet-test' and provider.last_token_request['client_secret'] == 'post-secret'


@pytest.mark.parametrize('changes', [
    {'issuer': 'https://other.invalid'}, {'code_challenge_methods_supported': None}, {'token_endpoint': 'http://169.254.169.254/token'},
    {'jwks_uri': 'https://[broken'}, {'token_endpoint_auth_methods_supported': None}, {'token_endpoint': 'https://:443'}])
def test_invalid_discovery_fails_closed_without_leaking_provider_details(configured, provider, changes):
    provider.metadata_changes = changes
    status, answer, _ = http(configured, 'GET', '/_/oidc/start')
    assert status == 503 and 'temporarily unavailable' in answer['error'] and provider.issuer not in json.dumps(answer)


def test_a_provider_redirect_is_not_followed(configured, provider):
    provider.metadata_status = 302
    assert http(configured, 'GET', '/_/oidc/start')[0] == 503
    assert provider.calls.get('/unexpected-redirect', 0) == 0


def test_a_slow_provider_is_cut_off_at_the_deadline_without_holding_the_cache_lock(configured, provider, monkeypatch):
    monkeypatch.setattr(oidc_module, 'TIMEOUT', 0.1)
    provider.hold = True
    flow = configured.business.oidc
    with pytest.raises(ProviderError):
        flow.metadata()
    monkeypatch.setattr(oidc_module, 'TIMEOUT', 5)
    provider.arrived.clear()
    worker = Thread(target=flow.metadata)
    worker.start()
    try:
        assert provider.arrived.wait(5)
        # The fetch is in flight, yet the cache lock is free.
        assert flow.cache_lock.acquire(timeout=1)
        flow.cache_lock.release()
    finally:
        provider.release.set()
        worker.join(5)
    assert flow.metadata_cache is not None


def test_the_authorization_url_carries_pkce_and_nonce_and_keeps_the_endpoint_query(configured, provider):
    provider.metadata_changes = {'authorization_endpoint': provider.issuer + '/authorize?tenant=acme'}
    url, _ = begin(configured)
    query = parse_qs(urlsplit(url).query)
    assert all(len(items) == 1 for items in query.values())
    assert query['tenant'] == ['acme'] and query['response_mode'] == ['query']
    assert query['code_challenge_method'] == ['S256'] and len(query['code_challenge'][0]) == 43
    assert query['redirect_uri'] == [REDIRECT] and len(query['nonce'][0]) == 43


def test_a_nonce_list_containing_the_pending_nonce_is_rejected(configured, provider):
    url, cookie = begin(configured)
    provider.claims = {'nonce': ['other', parse_qs(urlsplit(url).query)['nonce'][0]]}
    assert http(configured, 'GET', authorize(url), cookie=cookie)[2][b'location'] == FAILED


def test_expired_and_reconfigured_browser_tickets_cannot_finish(configured):
    cookie = cookie_of(callback(configured)[0][2])
    with configured.database.transaction(store='sessions') as tx:
        tx.connection.run(qb.update('evlet_oidc_tickets', expires=0).where(kind='finish'))
    assert finish(configured, cookie)[0] == 401
    cookie = cookie_of(callback(configured)[0][2])
    reconfigure(configured, subjects={'staff-opaque-id': 'admin'})
    assert finish(configured, cookie)[0] == 401


def test_the_callback_and_finish_are_each_used_once_under_concurrent_requests(configured, provider):
    url, browser = begin(configured)
    path = authorize(url)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: http(configured, 'GET', path, cookie=browser), range(2)))
    assert sorted(row[2][b'location'] for row in responses) == [FAILED, FINISHED]
    assert provider.calls['/token'] == 1
    receipt = cookie_of(next(row for row in responses if row[2][b'location'] == FINISHED)[2])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: finish(configured, receipt), range(2)))
    assert sorted(row[0] for row in results) == [200, 401] and count(configured, 'evlet_sessions') == 1


@pytest.mark.parametrize('values', [
    {'issuer': 'http://company.example'}, {'redirect_uri': 'https://desk.example/wrong'},
    {'redirect_uri': 'https://desk.example/_/oidc/callback?next=https://other.example'},
    {'issuer': 'https://name:secret@company.example'}, {'issuer': 'https://company.example:invalid'},
    {'subjects': {'subject': 'Email@Example.com'}}, {'subjects': {}}, {'client_id': 'bad\nclient'}, {'issuer': 'https://:443'}])
def test_invalid_operator_configuration_is_rejected(values):
    default = dict(issuer='https://company.example', client_id='evlet', redirect_uri='https://desk.example/_/oidc/callback',
                   subjects={'subject': 'editor'})
    with pytest.raises(ValueError):
        OIDC(**{**default, **values})


def test_the_configuration_is_immutable_hides_its_secret_and_needs_an_authenticated_origin(tmp_path):
    subjects = {'person': 'editor'}
    config = OIDC('https://company.example', 'evlet', 'https://desk.example/_/oidc/callback', subjects, client_secret='private-client-secret')
    subjects['person'] = 'admin'
    assert config.subjects['person'] == 'editor' and 'private-client-secret' not in repr(config)
    with pytest.raises(TypeError):
        config.subjects['person'] = 'admin'
    database = Database(tmp_path / 'config.sqlite3', Registry())
    with pytest.raises(ValueError, match='authenticated browser origin'):
        LocalAuth(database, origins=('https://another.example',), oidc=config)
    with pytest.raises(ValueError, match='authenticated browser origin'):
        LocalAuth(database, origins=('https://desk.example',), realms={'https://desk.example': 'public'}, oidc=config)
    database.close()


def test_an_instance_reads_its_configuration_into_the_runtime(tmp_path, provider):
    from evlet.instances import build_instance, read_instance
    path = tmp_path / 'instances' / 'acme'
    path.mkdir(parents=True)
    (path / 'config.py').write_text('from evlet import Instance\nfrom evlet.auth import OIDC\ninstance=Instance(name="acme")\n'
                                    f'oidc=OIDC({provider.issuer!r}, "evlet-test", {REDIRECT!r}, {{"staff-opaque-id":"editor"}})\n')
    (path / 'apps.lock').write_text('{"apps": {}}')
    config = read_instance(path)
    app, schedules = build_instance(config, path, [])
    assert app.business.auth.oidc is config.oidc and app.business.oidc.config is config.oidc and schedules == ()
    app.database.close()
    (path / 'config.py').write_text('from evlet import Instance\ninstance=Instance(name="acme")\noidc="bad"\n')
    with pytest.raises(ValueError, match='OIDC'):
        read_instance(path)


def test_enabling_company_sign_in_later_changes_no_schema(tmp_path, provider):
    path = tmp_path / 'later.sqlite3'

    def start(oidc=None):
        database = Database(path, Registry())
        Application(database, auth=LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, oidc=oidc),
                    secret_key=tmp_path / 'secret.key').initialize()
        database.close()

    def schema():
        result = {}
        for file in sorted(tmp_path.glob('later*.sqlite3')):
            connection = sqlite3.connect(file)
            result[file.name] = sorted(connection.execute('SELECT type, name, sql FROM sqlite_master').fetchall(), key=repr)
            connection.close()
        return result
    start()
    before = schema()
    assert any(name == 'evlet_oidc_tickets' for _, name, _ in before['later-sessions.sqlite3'])
    start(company_sign_in(provider.issuer, {'staff-opaque-id': 'editor'}))
    assert schema() == before


def test_the_browser_fixture_matches_real_sign_in_and_two_step_answers(configured, provider):
    session = http(configured, 'GET', '/api/auth/session')[1]
    login = finish(configured, cookie_of(callback(configured)[0][2]))[1]
    login['csrf'] = 'fixture-csrf'
    provider.claims = {'sub': 'admin-opaque-id'}
    challenge = finish(configured, cookie_of(callback(configured)[0][2]))[1]
    challenge.update(ticket='fixture-ticket', secret='fixture-secret', uri=challenge['uri'].replace(challenge['secret'], 'fixture-secret'))
    recorded = json.loads((ROOT / 'frontend/src/evlet/tests/oidc-fixture.json').read_text())
    assert recorded == {'session': session, 'finish': login, 'challenge': challenge}


@pytest.mark.slow
def test_callback_codes_are_absent_from_real_uvicorn_access_logs(configured, provider, caplog):
    import uvicorn
    url, browser = begin(configured)
    path = authorize(url)
    sentinels = [items[0] for name, items in parse_qs(urlsplit(path).query).items() if name in ('code', 'state')]
    caplog.set_level(logging.INFO, logger='uvicorn.access')
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.listen(10)
    server = uvicorn.Server(uvicorn.Config(configured, log_config=None, access_log=True, lifespan='off'))
    worker = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started:
            assert time.monotonic() < deadline
            time.sleep(0.005)
        connection = HTTPConnection('127.0.0.1', sock.getsockname()[1], timeout=5)
        try:
            connection.request('GET', path, headers={'Host': '127.0.0.1:8000', 'Cookie': browser})
            response = connection.getresponse()
            assert response.status == 303 and response.getheader('Location') == FINISHED.decode()
            response.read()
        finally:
            connection.close()
    finally:
        server.should_exit = True
        worker.join(5)
        sock.close()
    assert not worker.is_alive()
    access = '\n'.join(record.getMessage() for record in caplog.records if record.name == 'uvicorn.access')
    assert '/_/oidc/callback' in access and all(secret not in caplog.text for secret in sentinels)


@pytest.mark.slow
def test_the_dependencies_are_optional_and_loaded_only_for_an_enabled_flow(tmp_path):
    metadata = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
    assert not any('authlib' in item.lower() or 'joserfc' in item.lower() for item in metadata['dependencies'])
    assert metadata['optional-dependencies']['oidc'] == ['joserfc>=1.8,<2']
    source = '''
import importlib.abc, sys
class NoOIDC(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in ('authlib', 'joserfc', 'cryptography'):
            raise ModuleNotFoundError(fullname)
sys.meta_path.insert(0, NoOIDC())
from evlet import Application, Database, LocalAuth, Registry
from evlet.auth import OIDC
from pathlib import Path
db = Database(Path(sys.argv[1])/'optional.sqlite3', Registry())
auth = LocalAuth(db, origins=('https://desk.example',))
app = Application(db, auth=auth)
assert not any(name.startswith(('authlib', 'joserfc', 'cryptography')) for name in sys.modules)
auth.oidc = OIDC('https://company.example', 'test', 'https://desk.example/_/oidc/callback', {'subject':'editor'})
try:
    Application(db, auth=auth)
except ValueError as error:
    assert 'evlet[oidc]' in str(error)
else:
    raise AssertionError('Missing optional dependency should have a clear startup error')
db.close()
'''
    answer = subprocess.run([sys.executable, '-c', source, str(tmp_path)], capture_output=True, text=True, cwd=ROOT,
                            env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}, timeout=30)
    assert answer.returncode == 0, answer.stderr


def test_the_lock_is_hash_pinned_and_matches_the_optional_and_shared_requirements():
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
    pins = {}
    for line in (ROOT / 'requirements-oidc.lock').read_text().replace('\\\n', ' ').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        declaration, *hashes = line.split('--hash=sha256:')
        requirement = Requirement(declaration.strip())
        assert hashes and all(re.fullmatch('[a-f0-9]{64}', value.strip()) for value in hashes)
        specs = list(requirement.specifier)
        assert len(specs) == 1 and specs[0].operator == '=='
        pins[canonicalize_name(requirement.name)] = specs[0].version
    assert set(pins) == {'joserfc', 'cryptography', 'cffi', 'pycparser'}
    for text in project['optional-dependencies']['oidc']:
        requirement = Requirement(text)
        assert requirement.specifier.contains(pins[canonicalize_name(requirement.name)])
    shared = dict(re.findall(r'^([a-zA-Z0-9_-]+)==([^\s;]+)', (ROOT / 'requirements-dev.lock').read_text(), re.M))
    for name in pins.keys() & shared.keys():
        assert pins[name] == shared[name], f'{name} must not replace the core CI dependency with another version'


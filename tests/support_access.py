"""Helpers the access tests share: API keys, two-step enrolment, Controls changes, MCP OAuth, tenants and a clock."""

import asyncio
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from evlet import Application, LocalAuth
from evlet.settings import totp
from support import start, PASSWORD, client, http

ORIGIN = 'http://127.0.0.1:8000'
CALLBACK = 'https://claude.ai/api/mcp/auth_callback'
ENTER_CODE = {'code': 'Enter a current code from your app, or a backup code.'}


class Clock:
    """A stand-in for the time module a module reads: time() is the real time plus an offset that tests move."""

    def __init__(self):
        self.offset = 0

    def __getattr__(self, name):
        return getattr(time, name)

    def time(self):
        return time.time() + self.offset

    def advance(self, seconds):
        self.offset += seconds


def travel(monkeypatch, *modules):
    """Patch the time module the given modules read with one Clock and return it."""
    clock = Clock()
    for module in modules:
        monkeypatch.setattr(module, 'time', clock)
    return clock




def add_user(app, role, username=None):
    """Create an account through the API and return its signed-in client."""
    username = username or role
    assert client(app)('POST', '/api/auth/users', {'username': username, 'password': PASSWORD, 'role': role})[0] == 201
    return client(app, username)


def insert_user(app, username, role, like='viewer'):
    """An account with the same password as `like`, written directly."""
    with app.database.transaction() as tx:
        tx.connection.execute('INSERT INTO evlet_users(username,password,role) SELECT ?, password, ? FROM evlet_users WHERE username=?',
                              (username, role, like))


def user_id(app, username):
    with app.database._connection() as db:
        return db.execute('SELECT id FROM evlet_users WHERE username=?', (username,)).fetchone()[0]


def save(c, *changes):
    """Save Controls overrides as (kind, key, value) triples."""
    return c('POST', '/api/_controls/overrides', {'changes': [{'kind': kind, 'key': key, 'value': value} for kind, key, value in changes]})


def deny_model(role, model):
    """A Controls override that takes every operation on model away from role."""
    return ('perm', f'{role}|{model}', {'ops': [], 'read': None, 'write': None, 'scope': None})


def open_controls(app, role):
    """Framework roles can't open Controls from the page; set it directly."""
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_roles SET opens_controls=1 WHERE id=?', (role,))
        tx.connection.execute('UPDATE evlet_config SET version=version+1')


def cookie_of(headers):
    return headers[b'set-cookie'].decode().split(';')[0]


# ---------- two-step sign-in ----------

def b32(text):
    return base64.b32decode(text + '=' * (-len(text) % 8))


def step(offset=0):
    return int(time.time() // 30) + offset


def wrong_code(raw):
    return '000000' if totp(raw, step()) != '000000' else '111111'


def enrol(app, role):
    """Turn on two-step sign-in for role from a signed-in session. Returns (client, raw secret, backup codes)."""
    c = client(app, role)
    started = c('POST', '/api/_settings/me/two-step', {'password': PASSWORD})[1]
    raw = b32(started['secret'])
    codes = c('POST', '/api/_settings/me/two-step/confirm', {'code': totp(raw, step())})[1]['codes']
    return c, raw, codes


def sign_in(app, username, code, **kwargs):
    """Password, then the two-step code."""
    data = http(app, 'POST', '/api/auth/login', {'username': username, 'password': PASSWORD}, **kwargs)[1]
    return http(app, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': code}, **kwargs)


def session_client(app, cookie, csrf, **extra):
    def call(method, path, data=None, **kwargs):
        return http(app, method, path, data, cookie=cookie, csrf=csrf, **extra, **kwargs)
    call.cookie, call.csrf = cookie, csrf
    return call


# ---------- API keys ----------

def with_key(app, token, method, path, data=None, client='127.0.0.1', etag=None, host=None):
    """A request authenticated by the key alone: no cookie, CSRF token or request header."""
    headers = {b'authorization': f'Bearer {token}'.encode(), b'x-evlet-request': b''}
    if etag:
        headers[b'if-match'] = etag
    if host:
        headers[b'host'] = host
    return http(app, method, path, data, headers=headers, client=client)


def create_key(c, name='Script', scope=None, user=None, personal=False):
    body = {'name': name, 'scope': scope or {'access': 'read', 'models': None}}
    body.update({'password': PASSWORD} if personal else {'user': user or 'admin'})
    return c('POST', '/api/_settings/me/keys' if personal else '/api/_controls/keys', body)


def controls_user(admin, username):
    return next(row for row in admin('GET', '/api/_controls/users')[1]['items'] if row['username'] == username)


# ---------- assistants (MCP over OAuth) ----------

def send(app, method, path, body=b'', headers=None, host=b'127.0.0.1:8000'):
    async def run():
        events = [{'type': 'http.request', 'body': body}]
        sent = []

        async def receive():
            return events.pop(0) if events else {'type': 'http.disconnect'}

        async def push(event):
            sent.append(event)
        route, _, query = path.partition('?')
        await app({'type': 'http', 'method': method, 'path': route, 'query_string': query.encode(), 'scheme': 'http',
                   'headers': [(b'host', host), *(headers or {}).items()], 'client': ('127.0.0.1', 1234)}, receive, push)
        response = dict(sent[0]['headers'])
        content = b''.join(event.get('body', b'') for event in sent[1:])
        is_json = response.get(b'content-type', b'').startswith(b'application/json')
        return sent[0]['status'], json.loads(content) if content and is_json else content, response
    return asyncio.run(run())


def form(app, path, values):
    return send(app, 'POST', path, urlencode(values).encode(), {b'content-type': b'application/x-www-form-urlencoded'})


def register(app, uris=(CALLBACK,)):
    return send(app, 'POST', '/_/oauth/register', json.dumps({'client_name': 'Claude', 'redirect_uris': list(uris)}).encode(),
                {b'content-type': b'application/json'})


def pkce():
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()


def authorize_query(client_id, challenge, redirect=CALLBACK):
    return urlencode({'response_type': 'code', 'client_id': client_id, 'redirect_uri': redirect, 'code_challenge': challenge,
                      'code_challenge_method': 'S256', 'state': 'xyz', 'resource': ORIGIN + '/_/mcp'})


def allow_assistants(app, value=True):
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_users SET allow_mcp=?', (int(value),))


def approved_code(app, role='editor'):
    """Register an assistant and approve it as role. Returns the token request that redeems the code."""
    allow_assistants(app)
    status, registered, _ = register(app)
    assert status == 201, registered
    verifier, challenge = pkce()
    query = authorize_query(registered['client_id'], challenge)
    status, approved, _ = client(app, role)('POST', '/api/_oauth/authorize', {'query': query, 'approve': True, 'allow_changes': True})
    assert status == 200, approved
    code = parse_qs(urlsplit(approved['redirect']).query)['code'][0]
    return {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': CALLBACK, 'client_id': registered['client_id'],
            'code_verifier': verifier}


def connect(app, role='editor'):
    """A connected assistant for role. Returns (client_id, tokens)."""
    request = approved_code(app, role)
    status, tokens, _ = form(app, '/_/oauth/token', request)
    assert status == 200 and tokens['token_type'] == 'Bearer', tokens
    return request['client_id'], tokens


def rpc(app, token, method):
    message = {'jsonrpc': '2.0', 'method': method, 'id': 1}
    return send(app, 'POST', '/_/mcp', json.dumps(message).encode(), {
        b'content-type': b'application/json', b'authorization': f'Bearer {token}'.encode(), b'accept': b'application/json, text/event-stream'})


# ---------- tenants ----------

def tenant_call(router, host, method='GET', path='/api/auth/session', data=None, **kwargs):
    return http(router, method, path, data, headers={b'host': host.encode(), **kwargs.pop('headers', {})}, **kwargs)


def tenant_login(router, slug, role='admin'):
    status, result, headers = tenant_call(router, slug + '.localhost:8000', 'POST', '/api/auth/login', {'username': role, 'password': PASSWORD})
    assert status == 200, result
    return {'cookie': cookie_of(headers), 'csrf': result['csrf']}


async def tenant_acall(router, host, method='GET', path='/api/auth/session', data=None, *, cookie='', csrf=''):
    """One request on the caller's event loop, so a test can run many at once."""
    events = [{'type': 'http.request', 'body': json.dumps(data or {}).encode()}]
    sent = []

    async def receive():
        return events.pop(0) if events else {'type': 'http.disconnect'}

    async def push(event):
        sent.append(event)
    headers = [(b'host', host.encode()), (b'content-type', b'application/json'), (b'x-evlet-request', b'1'),
               (b'cookie', cookie.encode()), (b'x-csrf-token', csrf.encode())]
    await router({'type': 'http', 'method': method, 'path': path, 'query_string': b'', 'headers': headers,
                  'client': ('127.0.0.1', 1234)}, receive, push)
    return sent[0]['status'], json.loads(sent[1]['body'])


async def lifespan(app, *events):
    """Run the lifespan protocol with these event types; returns the types sent back."""
    queue = iter(events)
    sent = []

    async def receive():
        return {'type': next(queue)}

    async def push(message):
        sent.append(message['type'])
    await app({'type': 'lifespan'}, receive, push)
    return sent


def until(predicate, seconds=5):
    """Wait for predicate() with a deadline, without a fixed sleep."""
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline, 'timed out'
        time.sleep(0.002)


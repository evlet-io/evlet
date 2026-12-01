"""Helpers for the web tests: small signed-in applications, host-aware clients and the scaffolded project."""

import asyncio
import json
import re
import sys

from evlet import Application, LocalAuth
from evlet.auth import password_hash
from support import start, PASSWORD, client, http

DESK, PORTAL = b'127.0.0.1:8000', b'portal.localhost:8000'
ORIGIN = ('http://127.0.0.1:8000',)
_HASH = {}




def add_user(app, username, role=None):
    """An account that signs in with PASSWORD (role defaults to the username)."""
    if not _HASH:
        _HASH['value'] = password_hash(PASSWORD)
    with app.database.transaction() as tx:
        tx.connection.execute('INSERT INTO evlet_users(username,password,role) VALUES (?,?,?) '
                              'ON CONFLICT(username) DO UPDATE SET password=excluded.password, role=excluded.role',
                              (username, _HASH['value'], role or username))


def user_client(app, username, role=None):
    add_user(app, username, role)
    return client(app, username)


def sign_in(app, username, host=DESK):
    """(status, payload, call) for a sign-in on host; call sends the session cookie, the CSRF token and the host."""
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': username, 'password': PASSWORD}, headers={b'host': host})
    if status != 200:
        return status, data, None
    cookie = headers[b'set-cookie'].decode()

    def call(method, path, body=None, **kwargs):
        extra = kwargs.pop('headers', {})
        return http(app, method, path, body, cookie=cookie.split(';')[0], csrf=data['csrf'], headers={b'host': host, **extra}, **kwargs)
    call.csrf, call.cookie = data['csrf'], cookie
    return status, data, call


def entry(call, name):
    """The /api/schema entry of one model, as call's role sees it."""
    return next(item for item in call('GET', '/api/schema')[1]['models'] if item['name'] == name)


def etag(call, url):
    return {b'if-match': call('GET', url)[2][b'etag']}


def page_config(page):
    """The evlet-config block a served HTML page carries."""
    return json.loads(re.search(rb'<script id="evlet-config" type="application/json">(.*?)</script>', page)[1])


def asgi(app, scope, events):
    """Run one ASGI connection with the given receive events; returns every sent event."""
    async def run():
        queue, sent = list(events), []

        async def receive():
            return queue.pop(0) if queue else {'type': 'http.disconnect'}

        async def send(event):
            sent.append(event)
        await app(scope, receive, send)
        return sent
    return asyncio.run(run())


def runtime(root, name='acme'):
    """Load and initialize an instance of a project, as evlet serve does."""
    from evlet.instances import load_runtime
    app = load_runtime(root, name)
    app.initialize()
    return app


def forget_modules(*packages):
    """Drop imported app packages so the next project imports its own copy."""
    for name in list(sys.modules):
        if name.split('.')[0] in packages:
            del sys.modules[name]

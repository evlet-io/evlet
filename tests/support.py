"""Helpers the tests share: an in-process ASGI caller and a signed-in client. Fixtures are in conftest.py."""

import asyncio
import base64
import json
from pathlib import Path
import re
import shutil
import time

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
PASSWORD = 'a sufficiently long test password'
ROLES = ('admin', 'editor', 'viewer')
# The production scrypt cost, read before conftest lowers it for this process.
from evlet.auth import SCRYPT_COST as REAL_SCRYPT_COST  # noqa: E402


def http(app, method, path, data=None, *, cookie='', csrf='', headers=None, client='127.0.0.1', body=None):
    """One request through the ASGI app. Returns (status, JSON or bytes, headers)."""
    async def run():
        route, _, query = path.partition('?')
        raw = body if body is not None else json.dumps({} if data is None else data).encode()
        events = [{'type': 'http.request', 'body': raw}]
        sent = []

        async def receive():
            return events.pop(0) if events else {'type': 'http.disconnect'}

        async def send(event):
            sent.append(event)
        request_headers = {b'host': b'127.0.0.1:8000', b'content-type': b'application/json', b'x-evlet-request': b'1',
                           b'cookie': cookie.encode(), b'x-csrf-token': csrf.encode()}
        request_headers.update(headers or {})
        await app({'type': 'http', 'method': method, 'path': route, 'query_string': query.encode(),
                   'headers': list(request_headers.items()), 'client': (client, 1234)}, receive, send)
        status, response_headers = sent[0]['status'], dict(sent[0]['headers'])
        content = b''.join(event.get('body', b'') for event in sent[1:])
        is_json = response_headers.get(b'content-type', b'').startswith(b'application/json')
        return status, json.loads(content) if content and is_json else content, response_headers
    return asyncio.run(run())


def client(app, role='admin', password=PASSWORD):
    """Sign in as role and return call(method, path, data=None, **kwargs) with the session cookie and CSRF token."""
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': role, 'password': password})
    assert status == 200, data
    if 'two_step' in data:
        # Admins on an instance need two-step sign-in: set it up with the shown key, later use backup codes.
        from evlet.settings import check_totp, totp
        codes = app.__dict__.setdefault('_test_codes', {})
        if data['two_step'] == 'setup':
            raw = base64.b32decode(data['secret'] + '=' * (-len(data['secret']) % 8))
            code = totp(raw, int(time.time() // 30))
            assert check_totp(raw, code) is not None
        else:
            code = codes[role].pop()
        status, data, headers = http(app, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': code})
        assert status == 200, data
        codes.setdefault(role, data.get('backup_codes', []))
    cookie = headers[b'set-cookie'].decode().split(';')[0]
    csrf = data['csrf']

    def call(method, path, data=None, **kwargs):
        # Playground projects are State documents: their writes carry the record's current ETag.
        record = re.match(r'(/api/project/[^/?]+)', path)
        if record and method != 'GET' and 'headers' not in kwargs:
            current = http(app, 'GET', record.group(1), None, cookie=cookie, csrf=csrf)
            if b'etag' in current[2]:
                kwargs['headers'] = {b'if-match': current[2][b'etag']}
        return http(app, method, path, data, cookie=cookie, csrf=csrf, **kwargs)
    call.cookie, call.csrf = cookie, csrf
    return call


def copy_storage(source, target):
    """Copy every file of a closed SQLite storage set (the database and its side files) into target."""
    target.mkdir(parents=True, exist_ok=True)
    for path in source.iterdir():
        if path.is_file():
            shutil.copyfile(path, target / path.name)


ORIGIN = 'http://127.0.0.1:8000'


def start(database, **options):
    """An initialized application on database, with an admin account made through first-run setup."""
    from evlet import Application, LocalAuth
    app = Application(database, auth=LocalAuth(database, origins=(ORIGIN,), secure_cookies=False, allow_setup=True), **options)
    app.initialize()
    assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    return app

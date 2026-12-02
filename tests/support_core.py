"""Helpers for tests/core: a small application with an admin, extra users, ETag patches and schema lookups."""

import base64
import struct
import zlib

from evlet import Application, Database, LocalAuth, Registry, Rule
from support import PASSWORD, client, http

ALL = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')),
       'viewer': Rule(('read',))}
ORIGINS = ('http://127.0.0.1:8000',)


def start(path, *models, migrations=None, registry=None, **options):
    """An initialized application on path/db.sqlite3 whose admin account signs in with PASSWORD."""
    database = Database(path / 'db.sqlite3', registry or Registry(*models), migrations=migrations)
    return open_app(database, setup=True, **options)


def open_app(database, setup=False, **options):
    app = Application(database, auth=LocalAuth(database, origins=ORIGINS, secure_cookies=False, allow_setup=setup), **options)
    app.initialize()
    if setup:
        assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    return app


def add_user(app, role, username=None):
    """Create an account with role through the admin API and return its signed-in client."""
    username = username or role
    status, payload, _ = client(app)('POST', '/api/auth/users', {'username': username, 'password': PASSWORD, 'role': role})
    assert status == 201, payload
    return client(app, username)


def patch(call, url, body):
    """PATCH with the record's current ETag."""
    return call('PATCH', url, body, headers={b'if-match': call('GET', url)[2][b'etag']})


def schema_of(call, name):
    return next(entry for entry in call('GET', '/api/schema')[1]['models'] if entry['name'] == name)


def fields_of(call, name):
    return {field['name']: field for field in schema_of(call, name)['fields']}


def field_of(entry, name):
    return next(field for field in entry['fields'] if field['name'] == name)


def save(call, *changes):
    """Save Controls overrides, each (kind, key, value)."""
    return call('POST', '/api/_controls/overrides', {'changes': [{'kind': kind, 'key': key, 'value': value}
                                                                 for kind, key, value in changes]})


def save_currencies(call, value):
    return save(call, ('setting', 'display.currencies', value))


def stored(app, table, column, record_id):
    """A column's raw stored value."""
    with app.database._connection() as connection:
        return connection.execute(f'SELECT "{column}" FROM "{table}" WHERE id = ?', (record_id,)).fetchone()[0]


def _chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def png(width=16, height=16, extra=b''):
    """A real grey PNG."""
    header = struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0)
    pixels = zlib.compress(b''.join(b'\x00' + b'\x80' * width for _ in range(height)))
    return (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', header) + (_chunk(b'tEXt', extra) if extra else b'')
            + _chunk(b'IDAT', pixels) + _chunk(b'IEND', b''))


def webp(width=20, height=12):
    """A lossless WebP header (VP8L) with the given size."""
    data = b'\x2f' + ((width - 1) | ((height - 1) << 14)).to_bytes(4, 'little') + b'\x00' * 8
    body = b'WEBP' + b'VP8L' + struct.pack('<I', len(data)) + data
    return b'RIFF' + struct.pack('<I', len(body)) + body


def data_uri(content, kind='image/png'):
    return f'data:{kind};base64,' + base64.b64encode(content).decode()

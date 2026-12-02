"""Helpers for the data tests: small signed-in applications, projects on disk, and fakes for pip and systemd."""

from contextlib import closing
import functools
from importlib import metadata
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from evlet import Application, Rule
from evlet.auth import LocalAuth
from support import PASSWORD, client, copy_storage, http

ALL = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')),
       'viewer': Rule(('read',))}
ORIGIN = 'http://127.0.0.1:8000'

# Reading every installed distribution takes a fifth of a second, and these tests install none:
# the data tests patch importlib.metadata.packages_distributions with this cached copy.
installed_distributions = functools.cache(metadata.packages_distributions)


def open_app(database, **options):
    """An initialized application on database with local sign-in."""
    app = Application(database, auth=LocalAuth(database, origins=(ORIGIN,), secure_cookies=False, allow_setup=True), **options)
    app.initialize()
    return app


def start(database, **options):
    """An initialized application on a new database whose built-in Administrator signs in as admin."""
    app = open_app(database, **options)
    assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    return app


def copied(template, folder, registry, **options):
    """The application on a copy of a closed template database (template/database.sqlite3 and its side files)."""
    from evlet import Database
    copy_storage(template, folder)
    return open_app(Database(folder / 'database.sqlite3', registry), **options)


def add_user(app, role, username=None):
    """Add an account with role (named after it) and return its signed-in client."""
    username = username or role
    status, payload, _ = client(app)('POST', '/api/auth/users', {'username': username, 'password': PASSWORD, 'role': role})
    assert status == 201, payload
    return client(app, username)


def etag(c, url):
    return {b'if-match': c('GET', url)[2][b'etag']}


def move(c, url, to, body=None):
    return c('POST', f'{url}/moves/{to}', body or {}, headers=etag(c, url))


def forget(*packages):
    """Drop app packages a test imported from a project, so the next project imports its own copy."""
    for name in list(sys.modules):
        if name in packages or name.startswith(tuple(package + '.' for package in packages)):
            del sys.modules[name]


def sqlite_schema(path):
    """Each table's CREATE statement in one SQLite file."""
    with closing(sqlite3.connect(path)) as connection:
        return {row[0]: row[1] for row in connection.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")}


# A fake pip, evlet subprocesses and systemd for evlet upgrade.

def installed(root, version):
    """Write the dist-info pip leaves in the project's .venv."""
    info = root / '.venv/lib/python3.12/site-packages' / f'evlet-{version}.dist-info'
    for old in info.parent.glob('evlet-*.dist-info') if info.parent.is_dir() else ():
        for item in old.iterdir():
            item.unlink()
        old.rmdir()
    info.mkdir(parents=True)
    (info / 'METADATA').write_text(f'Metadata-Version: 2.4\nName: evlet\nVersion: {version}\n\nEvlet\n')


class Server:
    """Fake pip, evlet subprocesses and systemd. pip installs `newest`; `fail` names the step that exits 1."""

    def __init__(self, root, newest='0.4.4', fail=None):
        self.root, self.newest, self.fail, self.ran = root, newest, fail, []

    def run(self, args, **values):
        self.ran.append(args)
        kind = self.kind(args)
        if kind == self.fail:
            return subprocess.CompletedProcess(args, 1, stdout='', stderr='')
        if kind == 'pip':
            installed(Path(args[0]).parent.parent.parent, self.newest)
        if kind == 'backup':
            return subprocess.CompletedProcess(args, 0, stdout='Backup: /srv/b/20261113.sqlite3\nWith: x\n', stderr='')
        return subprocess.CompletedProcess(args, 0, stdout='', stderr='')

    @staticmethod
    def kind(args):
        if args[:2] == ['sudo', 'systemctl']:
            return args[2]
        if args[1:3] == ['-m', 'pip']:
            return 'pip'
        if args[1:3] == ['-P', '-c']:
            return 'plan'
        return args[6]


def upgrade(root, units, server=None, answer='y', **values):
    """Run evlet upgrade for acme against the fakes. Returns (result, printed lines, server)."""
    from evlet.cli import upgrade as upgrading
    server = server or Server(root)
    lines = []
    values = {'interactive': True, 'ask': lambda question: lines.append(question) or answer, **values}
    result = upgrading.upgrade(root, 'acme', unit_dir=units, run=server.run, which=lambda name: '/usr/bin/' + name,
                               out=lines.append, **values)
    return result, lines, server


def hold_lock(path):
    """A child process that holds writes.file_lock(path) until its stdin gets a line."""
    child = subprocess.Popen([sys.executable, '-c', '''
import sys
from evlet.writes import file_lock
with file_lock(sys.argv[1]):
    print('locked', flush=True)
    sys.stdin.readline()
''', str(path)], text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert child.stdout.readline().strip() == 'locked'
    return child


def let_go(child):
    child.stdin.write('done\n')
    child.stdin.flush()
    assert child.wait(timeout=10) == 0


def write_manifest(path, manifest):
    """Point an instance database's installed-apps row at manifest."""
    with closing(sqlite3.connect(path)) as connection:
        connection.execute('UPDATE evlet_installed_apps SET manifest=? WHERE id=1', (json.dumps(manifest),))
        connection.commit()

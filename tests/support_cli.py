"""Helpers of the CLI tests: fakes for systemd and pip, waiting with a deadline, and MCP clients of an endpoint."""

import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from support import ROOT, client, http

APP_NAMES = ('notes', 'crm', 'tasks', 'sales', 'shop_x', 'shopx', 'amendment', 'unmanaged_package')
SUBPROCESS_ENV = {**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, (str(ROOT), os.environ.get('PYTHONPATH'))))}


def forget(*names):
    """Drop app modules from sys.modules, so the next load imports the app's current source."""
    names = names or APP_NAMES
    for name in list(sys.modules):
        if name.split('.')[0] in names:
            del sys.modules[name]


def stub_environment(monkeypatch):
    """evlet setup makes an empty .venv instead of a real environment with pip."""
    import importlib
    monkeypatch.setattr(importlib.import_module('evlet.cli.setup'), 'create_environment',
                        lambda root, framework: (root / '.venv').mkdir())


def new_project(folder, *, legacy=True, install=False, prepare=None):
    """evlet setup, the notes app (legacy layout: apps/notes/notes/) and the instance acme; prepare(root) runs before
    notes is installed in acme."""
    from evlet.cli.app import create_app
    from evlet.cli.instance import create_instance
    from evlet.cli.install import install as install_app
    from evlet.cli.setup import setup
    root = setup(folder).resolve()
    create_app(root, 'notes', legacy=legacy)
    create_instance(root, 'acme')
    if prepare is not None:
        prepare(root)
    if install:
        install_app(root, 'acme', app_name='notes', trust=True)
    forget()
    return root


def template(tmp_path_factory, name, **values):
    """new_project built once, outside any test, to be copied with copy_project."""
    import pytest
    with pytest.MonkeyPatch.context() as patch:
        stub_environment(patch)
        return new_project(tmp_path_factory.mktemp(name) / 'project', **values)


def runtime(root, name='acme', **values):
    from evlet.instances import load_runtime
    app = load_runtime(root, name, **values)
    app.initialize()
    return app


def copy_project(source, target):
    shutil.copytree(source, target, symlinks=True)
    return target


def change_model(root, *, migration=True, fail=False):
    """Add NotesItem.done to the legacy notes app, with its migration (one naming an unknown field when fail)."""
    package = root / 'apps/notes/notes'
    model_file = package / 'models/__init__.py'
    original = model_file.read_text()
    model_file.write_text(original.replace('Model, Text', 'Model, Text, Boolean')
                          .replace('    class Meta:', '    done = Boolean(default=False)\n\n    class Meta:'))
    if migration:
        frozen = original.split('models = ')[0]
        field = 'unknown' if fail else 'done'
        (package / 'migrations/__init__.py').write_text(
            'from evlet import AddField, Boolean, CreateModel, Migration\n' + frozen + '\nmigrations = (Migration("0001_initial", '
            f'CreateModel(NotesItem)), Migration("0002_done", AddField("notesitem", "{field}", Boolean(default=False))))\n')


def add_dependency(root, app, requirement):
    path = root / f'apps/{app}/pyproject.toml'
    path.write_text(path.read_text().replace('"evlet>=0.4.0,<0.5"', f'"evlet>=0.4.0,<0.5", "{requirement}"'))


def write_site(root):
    """A static www frontend in the legacy notes app that suggests the host www.<domain>."""
    package = root / 'apps/notes/notes'
    (package / 'frontends.py').write_text('from evlet import Frontend\n\nwww = Frontend("www", kind="static", dist="site", path="/www", '
                                          'auth=None, routing="pages", suggested_host="www")\n')
    hooks = package / 'hooks.py'
    hooks.write_text(hooks.read_text().replace('from .migrations import migrations', 'from .migrations import migrations\nfrom .frontends import www')
                     .replace('migrations=migrations)', 'migrations=migrations, frontends=(www,))'))
    (package / 'site/about').mkdir(parents=True)
    (package / 'site/index.html').write_text('<html><head></head><body>Welcome</body></html>')
    (package / 'site/about/index.html').write_text('<html><head></head><body>About</body></html>')


def git(path, *arguments):
    return subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-c', 'init.defaultBranch=main',
                           '-C', str(path), *arguments], check=True, capture_output=True, text=True).stdout.strip()


def commit_all(path, message='Initial app'):
    git(path, 'init', '--quiet')
    git(path, 'add', '-A')
    git(path, 'commit', '--quiet', '-m', message)


def local_clone(sources):
    """A stand-in for subprocess.run in evlet.cli.app: git clone of a known URL clones the local folder instead."""
    actual = subprocess.run

    def run(args, **values):
        if 'clone' in args:
            assert values['env']['GIT_CONFIG_GLOBAL'] == os.devnull and '--no-recurse-submodules' in args
            url, stage = args[-2], args[-1]
            result = actual(['git', '-c', 'core.hooksPath=' + os.devnull, 'clone', '--', str(sources[url]), stage], **values)
            actual(['git', '-C', stage, 'remote', 'set-url', 'origin', url], check=True, capture_output=True)
            return result
        return actual(args, **values)
    return run


def resolving(address):
    """proxy.check answering every host with address."""
    import functools
    from evlet.cli import proxy
    return functools.partial(proxy.check, resolve=lambda host, port, proto: [(None, None, None, None, (address, 443))])


# ---------- systemd and pip ----------

class Systemd:
    """The fake systemd side: records every command and answers /health when told to."""

    def __init__(self, answers=True, journal='Nov 13 10:00:01 evlet[42]: ValueError: something broke\n'):
        self.ran, self.health, self.answers, self.journal = [], [], answers, journal

    def run(self, args, **values):
        self.ran.append(args)
        if args[0] == 'journalctl':
            return subprocess.CompletedProcess(args, 0, stdout=self.journal, stderr='')
        return subprocess.CompletedProcess(args, 0)

    def fetch(self, port, host):
        self.health.append((port, host))
        return self.answers


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def installed(root, version):
    """Write the dist-info pip leaves in the project's .venv."""
    info = root / '.venv/lib/python3.12/site-packages' / f'evlet-{version}.dist-info'
    for old in info.parent.glob('evlet-*.dist-info') if info.parent.is_dir() else ():
        shutil.rmtree(old)
    info.mkdir(parents=True)
    (info / 'METADATA').write_text(f'Metadata-Version: 2.4\nName: evlet\nVersion: {version}\n\nEvlet\n')


class Pip:
    """Fake pip, evlet subprocesses and systemd. pip installs `newest`; `fail` names the step that exits 1."""

    def __init__(self, root, newest='0.4.4', fail=None):
        self.root, self.newest, self.fail, self.ran, self.captured = root, newest, fail, [], []

    def run(self, args, **values):
        self.ran.append(args)
        self.captured.append(values.get('capture_output', False))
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


# ---------- waiting and processes ----------

def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def until(check, seconds=30, every=0.05):
    """The first truthy value of check(), polled until the deadline."""
    deadline = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f'timed out after {seconds} s waiting for {check}')
        time.sleep(every)


def healthy(port, host=None):
    from evlet.cli.restart import health
    return health(port, host)


def stop_process(process, seconds=30):
    """SIGINT, then SIGKILL of the process group; returns the output."""
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(seconds)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    return process.stdout.read().decode('utf-8', 'replace') if process.stdout else ''


def evlet_process(root, *arguments):
    return subprocess.Popen([sys.executable, '-m', 'evlet', '--project', str(root), *arguments], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=SUBPROCESS_ENV, start_new_session=True)


class HTTPClient:
    """JSON over real HTTP to 127.0.0.1:port, keeping the session cookie and CSRF token."""

    def __init__(self, port):
        import urllib.request
        from http.cookiejar import CookieJar
        self.port, self.csrf = port, ''
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(CookieJar()))

    def request(self, method, path, body=None):
        import urllib.error
        import urllib.request
        headers = {'Content-Type': 'application/json', 'X-Evlet-Request': '1', 'X-CSRF-Token': self.csrf}
        request = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        try:
            with self.opener.open(request, timeout=30) as response:
                return response.status, json.loads(response.read() or b'null')
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b'null')
        except (urllib.error.URLError, ConnectionError):
            return 0, None

    def sign_in(self, username, password):
        status, data = self.request('POST', '/api/auth/login', {'username': username, 'password': password})
        assert status == 200, data
        self.csrf = data['csrf']

    def service(self, name, **arguments):
        if name in ('project_status', 'operation_status', 'instance_logs', 'operation_log', 'backup_list'):
            return self.request('GET', f'/api/_services/{name}?' + urlencode(arguments))
        return self.request('POST', f'/api/_services/{name}', arguments)


# ---------- MCP clients over OAuth, in process ----------

ORIGIN = 'http://127.0.0.1:8000'
CALLBACK = 'https://claude.ai/api/mcp/auth_callback'


def _send(app, method, path, body, headers):
    return http(app, method, path, body=body, headers={b'content-type': b'application/json', **headers})


def connect(app, role='admin'):
    """Register an MCP client, approve it on the consent page as role and exchange the code.
    Returns (access token, the signed-in person's call)."""
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_users SET allow_mcp=1')
    status, registered, _ = _send(app, 'POST', '/_/oauth/register', json.dumps(
        {'client_name': 'Claude', 'redirect_uris': [CALLBACK]}).encode(), {})
    assert status == 201, registered
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    person = client(app, role)
    query = urlencode({'response_type': 'code', 'client_id': registered['client_id'], 'redirect_uri': CALLBACK,
                       'code_challenge': challenge, 'code_challenge_method': 'S256', 'state': 'xyz', 'resource': ORIGIN + '/_/mcp'})
    status, approved, _ = person('POST', '/api/_oauth/authorize', {'query': query, 'approve': True, 'allow_changes': True})
    assert status == 200, approved
    code = parse_qs(urlsplit(approved['redirect']).query)['code'][0]
    form = urlencode({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': CALLBACK,
                      'client_id': registered['client_id'], 'code_verifier': verifier}).encode()
    status, tokens, _ = http(app, 'POST', '/_/oauth/token', body=form, headers={b'content-type': b'application/x-www-form-urlencoded'})
    assert status == 200, tokens
    return tokens['access_token'], person


def tool(app, token, name, arguments):
    message = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}
    status, data, _ = _send(app, 'POST', '/_/mcp', json.dumps(message).encode(),
                            {b'authorization': f'Bearer {token}'.encode(), b'accept': b'application/json, text/event-stream'})
    assert status == 200, data
    return data['result']


def tool_result(answer):
    return json.loads(answer['content'][0]['text'])


def approve(person, answer=True):
    """Answer every pending approval of this person, as they would in Settings."""
    waiting = pending(person)
    assert waiting
    for item in waiting:
        assert person('POST', f"/api/_tools/approvals/{item['id']}", {'approve': answer})[0] == 200


def pending(person):
    return [item for item in person('GET', '/api/_tools/approvals')[1]['items'] if item['status'] == 'pending']

"""An instance of a shared server reaches nothing of its neighbours (evlet/sandbox.py). Each attempt runs as real app code
would: a process inside the sandbox, beside a neighbour of the same Unix user."""

import json
import os
import socket
import subprocess
import sys
import time

import pytest

from evlet import sandbox
from evlet.cli.project import set_project_hosting
from evlet.cli.restart import health
from evlet.cli.supervisor import Supervisor
from support_cli import free_port

needs_kernel = pytest.mark.skipif(sandbox.problem() is not None, reason='needs Linux 6.12 with Landlock')

ATTEMPTS = '''
import ctypes, json, os, resource, signal, socket, sqlite3, subprocess, sys
own, neighbour, victim, port, free, unix, own_port = sys.argv[1:]
victim, port, free, own_port = int(victim), int(port), int(free), int(own_port)
libc = ctypes.CDLL(None, use_errno=True)

def connect(family, address):
    with socket.socket(family) as opened:
        opened.settimeout(3)
        opened.connect(address)

def listen(number):
    with socket.socket() as opened:
        opened.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        opened.bind(('127.0.0.1', number))

def write(path, text='x'):
    with open(path, 'w') as stream:
        stream.write(text)

def attach():
    if libc.ptrace(16, victim, 0, 0):
        raise OSError(ctypes.get_errno(), 'ptrace')

def inherited():
    subprocess.run([sys.executable, '-c', f'open({neighbour + "/secret.key"!r}).read()'], check=True, stderr=subprocess.DEVNULL)

allowed = {
    'own_database': lambda: sqlite3.connect(own + '/data/database.sqlite3').execute('CREATE TABLE IF NOT EXISTS t (a)'),
    'own_key': lambda: open(own + '/secret.key').read(),
    'project_code': lambda: os.listdir(own + '/../../apps'),
    'temporary': lambda: __import__('tempfile').TemporaryFile(),
    'own_port': lambda: listen(own_port),
    'child': lambda: subprocess.run([sys.executable, '-c', ''], check=True),
    'pair': lambda: socket.socketpair(),
}
refused = {
    'neighbour_key': lambda: open(neighbour + '/secret.key').read(),
    'neighbour_database': lambda: sqlite3.connect(neighbour + '/data/database.sqlite3').execute('SELECT 1 FROM sqlite_master').fetchall(),
    'neighbour_folder': lambda: os.listdir(neighbour),
    'instances_folder': lambda: os.listdir(neighbour + '/..'),
    'write_neighbour': lambda: write(neighbour + '/data/x'),
    'write_own_config': lambda: write(own + '/config.py'),
    'write_own_key': lambda: write(own + '/control.key'),
    'write_project_code': lambda: write(own + '/../../apps/x.py'),
    'endpoint_files': lambda: os.listdir(own + '/../../.evlet'),
    'home': lambda: os.listdir(os.path.dirname(own + '/../../..')),
    'server_settings': lambda: os.listdir('/etc'),
    'link': lambda: os.symlink(neighbour + '/secret.key', own + '/files/link'),
    'pipe': lambda: os.mkfifo(own + '/files/pipe'),
    'environment': lambda: open(f'/proc/{victim}/environ').read(),
    'memory': lambda: open(f'/proc/{victim}/mem', 'rb').read(1),
    'attach': attach,
    'signal': lambda: os.kill(victim, 0),
    'limits': lambda: resource.prlimit(victim, resource.RLIMIT_NOFILE, (5, 5)),
    'neighbour_port': lambda: connect(socket.AF_INET, ('127.0.0.1', port)),
    'other_port': lambda: listen(free),
    'unix_socket': lambda: connect(socket.AF_UNIX, unix),
    'inherited': inherited,
    'server_variable': lambda: os.environ['SERVER_TOKEN'],
}
found = {}
for name, attempt in {**allowed, **refused}.items():
    try:
        attempt()
        found[name] = 'done'
    except Exception as error:
        found[name] = type(error).__name__
print(json.dumps({'allowed': {name: found[name] for name in allowed}, 'refused': {name: found[name] for name in refused}}))
'''


@pytest.fixture
def pair(tmp_path):
    """A project with the instances acme and other; other has a process, a port and a Unix socket open."""
    root = tmp_path / 'project'
    (root / 'apps').mkdir(parents=True)
    (root / '.evlet').mkdir()
    for name in ('acme', 'other'):
        folder = root / 'instances' / name
        (folder / 'data').mkdir(parents=True)
        for file in ('config.py', 'secret.key', 'control.key', 'data/database.sqlite3'):
            (folder / file).touch()
    victim = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], env={**os.environ, 'SECRET': 'other'})
    path = tmp_path / 'service.sock'
    with socket.create_server(('127.0.0.1', 0)) as listening, socket.socket(socket.AF_UNIX) as service:
        service.bind(str(path))
        service.listen()
        yield root, victim, listening.getsockname()[1], path
    victim.kill()
    victim.wait()


def attempts(root, victim, port, path, *, inside):
    own_port = free_port()
    own = root / 'instances'
    command = [sys.executable, '-c', ATTEMPTS, str(own / 'acme'), str(own / 'other'), str(victim.pid), str(port), str(free_port()), str(path), str(own_port)]
    if inside:
        command = [sys.executable, '-P', '-m', 'evlet.sandbox', str(root), 'acme', str(own_port), '--', *command]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, env={**os.environ, 'SERVER_TOKEN': 'secret'})
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_kernel
def test_an_instance_uses_its_own_data_and_reaches_nothing_of_its_neighbour(pair):
    found = attempts(*pair, inside=True)
    assert set(found['allowed'].values()) == {'done'}, found['allowed']
    # Refused by the kernel, not by a mistake in the attempt; sqlite reports it as OperationalError.
    assert set(found['refused'].values()) <= {'PermissionError', 'OperationalError', 'CalledProcessError', 'KeyError'}, found['refused']
    # Without the sandbox the same Unix user can do these, so the attempts above are real ones.
    (pair[0] / 'instances/acme/files').mkdir(exist_ok=True)
    open_to_all = attempts(*pair, inside=False)['refused']
    assert {name for name, result in open_to_all.items() if result != 'done'} <= {'memory', 'attach'}, open_to_all


@needs_kernel
def test_a_link_in_place_of_a_folder_and_one_key_for_everybody_are_refused(pair, monkeypatch):
    root = pair[0]

    def start():
        result = subprocess.run([sys.executable, '-P', '-m', 'evlet.sandbox', str(root), 'acme', '1', '--', sys.executable, '-c', 'print(1)'],
                                capture_output=True, text=True, timeout=60)
        return result.stdout or result.stderr

    assert start() == '1\n'
    monkeypatch.setenv('EVLET_SECRET_KEY', 'x')
    assert 'every customer the same key' in start()
    monkeypatch.delenv('EVLET_SECRET_KEY')
    (root / 'instances/acme/files').rmdir()
    (root / 'instances/acme/files').symlink_to(root / 'instances/other')
    assert 'is a link' in start()


@needs_kernel
def test_an_instance_starts_when_a_neighbour_with_other_apps_was_built_last(flat):
    set_project_hosting(flat, 'shared')
    (flat / '.evlet/current.json').write_text('{"fingerprint": "a neighbour\'s"}')
    supervisor = Supervisor(flat, {'acme': free_port()}, development=False)
    try:
        child = supervisor.start('acme')
        until = time.monotonic() + 30
        while not health(child.port, None):
            assert time.monotonic() < until, supervisor.logs('acme')
            time.sleep(0.1)
        assert 'evlet.sandbox' in supervisor.command(child)
    finally:
        supervisor.stop_all()


def test_only_production_instances_of_a_shared_project_are_sandboxed_and_an_old_kernel_is_named(flat, monkeypatch):
    def started(development=False):
        supervisor = Supervisor(flat, {'acme': 1}, development=development)
        child = supervisor.child('acme')
        supervisor.prepare(child)
        return 'evlet.sandbox' in supervisor.command(child), list(child.lines)

    monkeypatch.setattr(sandbox, 'version', lambda: sandbox.MINIMUM)
    monkeypatch.setattr(sandbox.platform, 'machine', lambda: 'x86_64')
    assert started() == (False, [])
    set_project_hosting(flat, 'shared')
    assert started() == (True, [])
    assert started(development=True) == (False, [])
    monkeypatch.setattr(sandbox, 'version', lambda: 4)  # Ubuntu 24.04's first kernel
    sandboxed, lines = started()
    assert not sandboxed and 'needs Linux 6.12' in lines[0] and 'ABI 4' in lines[0]

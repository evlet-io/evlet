"""The parts the project endpoint shares with the server agent (evlet/cli/operating.py), on their own."""

import os
import signal
import time

from evlet.cli import operating
from evlet.cli.oplog import Log, Operation, Project
from evlet.cli.supervisor import ProcessSupervisor
from evlet.database import Database
from evlet.models import Registry


def test_a_log_lives_in_any_database_file(tmp_path):
    path = tmp_path / 'level.sqlite3'
    database = Database(path, Registry(Operation, Project))
    database.initialize()
    database.close()
    log = Log(path)
    start = log.begin('project_start', 'shop', {'project': 'shop'}, 'portal', '2026-12-03T10:00:00Z')
    log.end(start, kind='project_start', subject='shop', origin='portal', started='2026-12-03T10:00:00Z', ok=True,
            output=['shop: running'])
    found = log.operation(start)
    assert (found['kind'], found['instance'], found['result'], found['output']) == ('project_start', 'shop', 'ok', ['shop: running'])
    assert [row['id'] for row in log.operations()] == [start]
    assert Log(tmp_path / 'missing.sqlite3').operations() == []


class Sleepers(ProcessSupervisor):
    label = 'test'

    def command(self, child):
        return [self.python, '-c', 'import time; print("up", flush=True); time.sleep(60)']


def test_a_process_supervisor_restarts_a_crashed_child(tmp_path):
    supervisor = Sleepers(tmp_path, {'one': 0}, backoff=(0,), poll=0.05)
    supervisor.start_all()
    try:
        child = supervisor.children['one']
        first = child.process.pid
        os.killpg(first, signal.SIGKILL)
        deadline = time.monotonic() + 10
        while (child.process.pid == first or child.state != 'running') and time.monotonic() < deadline:
            time.sleep(0.05)
        assert child.state == 'running' and child.process.pid != first and child.restarts == 1
        assert any(line.startswith('[test] one exited') for line in child.lines)
    finally:
        supervisor.stop_all()
    assert supervisor.children['one'].state == 'stopped'


def test_the_control_channel_needs_loopback_no_proxy_and_the_token():
    def scope(client='127.0.0.1', **headers):
        return {'client': (client, 5000), 'headers': [(key.encode(), value.encode()) for key, value in headers.items()]}
    assert operating.from_loopback(scope()) and operating.token_matches(scope(authorization='Bearer abc'), 'abc')
    assert not operating.from_loopback(scope('10.0.0.2'))
    assert not operating.from_loopback(scope(**{'x-forwarded-for': '1.2.3.4'}))
    assert not operating.from_loopback(scope(forwarded='for=1.2.3.4'))
    assert not operating.token_matches(scope(authorization='Bearer abd'), 'abc')
    assert not operating.token_matches(scope(), '')

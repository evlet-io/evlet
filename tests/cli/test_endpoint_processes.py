"""The project endpoint with its instances as real processes: the supervisor runs, restarts and pauses an instance,
evlet dev reloads changed app source, the endpoint reaches a running instance only through its management channel,
and `evlet endpoint` serves the owner over HTTP while `evlet restart` goes through it."""

import os
import signal
import subprocess
import sys

import pytest

from evlet import qb
from evlet.cli import endpoint, oplog
from evlet.cli.install import install, makemigration
from support import PASSWORD, client
from support_cli import SUBPROCESS_ENV, HTTPClient, evlet_process, free_port, healthy, runtime as instance_app, stop_process, until

pytestmark = pytest.mark.slow


@pytest.fixture
def supervised(flat):
    """The endpoint of flat in this process in development, its supervisor running acme as `evlet dev` with a short
    restart pause. The endpoint itself is not bound: the tests call it in this process, as 127.0.0.1:8000."""
    port = free_port()
    endpoint.create(flat, port=8000)
    endpoint.save_settings(flat, {**endpoint.read_settings(flat), 'instances': {'acme': port}})
    endpoint.set_owner_password(flat, PASSWORD)
    _, runtime = endpoint.application(flat)
    runtime.app.initialize()
    runtime.supervisor.backoff, runtime.supervisor.poll = (0.1,), 0.05
    runtime.supervisor.start_all()
    yield runtime, port
    runtime.wait()
    runtime.supervisor.stop_all()
    runtime.app.database.close()
    assert not healthy(port)


def finished(owner, started):
    found = until(lambda: (row := owner('GET', f'/api/_services/operation_status?operation={started["operation"]}')[1])
                  ['result'] in ('ok', 'failed') and row)
    assert found['result'] == 'ok', found
    return found


def test_the_supervisor_runs_restarts_and_pauses_the_instance(supervised):
    runtime, port = supervised
    owner = client(runtime.app)

    def acme():
        return owner('GET', '/api/_services/project_status')[1]['instances'][0]
    until(lambda: healthy(port))
    status = until(lambda: (found := acme())['health'] and found)
    assert status['status'] == 'running' and status['port'] == port and status['restarts'] == 0
    # A crash: the endpoint starts it again.
    os.killpg(runtime.supervisor.children['acme'].process.pid, signal.SIGKILL)
    until(lambda: not healthy(port))
    until(lambda: healthy(port))
    assert until(lambda: (found := acme())['health'] and found)['restarts'] == 1
    logs = owner('GET', '/api/_services/instance_logs?instance=acme')[1]['lines']
    assert any('exited with code' in line for line in logs)
    # A restore needs the instance's exclusive lock: the endpoint stops the child, restores and starts it again.
    finished(owner, owner('POST', '/api/_services/backup_create', {'instance': 'acme'})[1])
    backup = owner('GET', '/api/_services/backup_list?instance=acme')[1]['backups'][0]['name']
    status, started, _ = owner('POST', '/api/_services/backup_restore', {'instance': 'acme', 'backup': backup, 'confirm': True})
    assert status == 200, started
    finished(owner, started)
    until(lambda: healthy(port))
    assert sum('[endpoint] starting' in line for line in runtime.supervisor.logs('acme')) == 3
    # instance_stop keeps it stopped, also past the restart pause; instance_start brings it back.
    finished(owner, owner('POST', '/api/_services/instance_stop', {'instance': 'acme'})[1])
    assert not healthy(port) and acme()['status'] == 'stopped'
    runtime.supervisor._check(runtime.supervisor.children['acme'])
    assert runtime.supervisor.children['acme'].state == 'stopped'
    finished(owner, owner('POST', '/api/_services/instance_start', {'instance': 'acme'})[1])
    assert healthy(port)
    assert [row['origin'] for row in oplog.operations(runtime.root)[:4]] == ['portal'] * 4


def test_the_endpoint_reaches_the_running_instance_through_its_management_channel(supervised):
    runtime, port = supervised
    owner = client(runtime.app)
    until(lambda: owner('GET', '/api/_services/project_status')[1]['instances'][0]['health'])
    status, data, _ = owner('POST', '/api/_services/controls_override_set',
                            {'instance': 'acme', 'kind': 'setting', 'key': 'mcp.allow_writes', 'value': 'true'})
    assert status == 200 and data['result'] == 'ok', data
    status, data, _ = owner('POST', '/api/_services/host_check', {'instance': 'acme'})
    assert status == 200 and data['result'] == 'ok' and data['hosts'] == [], data
    app = instance_app(runtime.root)
    try:
        with app.database._connection() as connection:
            row = connection.run(qb.select('evlet_audit', 'actor', 'target').where(actor='project')).one()
    finally:
        app.database.close()
    assert row['target'] == 'mcp.allow_writes'
    assert [(row['kind'], row['result']) for row in oplog.operations(runtime.root)[:2]] == [('host_check', 'ok'), ('controls_override_set', 'ok')]
    # A stopped instance has no channel to reach.
    runtime.supervisor.stop('acme')
    status, data, _ = owner('POST', '/api/_services/controls_override_set',
                            {'instance': 'acme', 'kind': 'setting', 'key': 'mcp.allow_writes', 'value': 'false'})
    assert data['result'] == 'failed' and 'acme is stopped' in data['error'], data


def test_evlet_dev_reloads_changed_app_source_and_waits_for_the_migration(supervised):
    runtime, port = supervised
    root = runtime.root
    until(lambda: healthy(port))
    model = root / 'apps/notes/models/item.py'
    model.write_text(model.read_text().replace("    title = Text(required=True, max_length=160)\n",
                                               "    title = Text(required=True, max_length=160)\n    phone = Text(default='')\n"))
    # The reloaded instance does not start on models that differ from its database; it says why on every page.
    until(lambda: not healthy(port))
    lines = until(lambda: [line for line in runtime.supervisor.logs('acme') if 'phone' in line])
    assert any('field is in the models but not in the database' in line for line in lines)
    assert runtime.supervisor.children['acme'].state == 'running'
    # Its failed start holds no lock: the migration runs beside it, and it starts.
    makemigration(root, 'notes', 'acme', name='phone', trust=True)
    install(root, 'acme', trust=True)
    until(lambda: healthy(port))


def test_evlet_endpoint_serves_the_owner_and_evlet_restart_goes_through_it(flat, real_scrypt):
    port, instance_port = free_port(), free_port()
    endpoint.create(flat, port=port)
    endpoint.save_settings(flat, {**endpoint.read_settings(flat), 'instances': {'acme': instance_port}})
    endpoint.set_owner_password(flat, PASSWORD)
    process = evlet_process(flat, 'endpoint', '--no-link')
    try:
        owner = HTTPClient(port)
        until(lambda: process.poll() is not None or owner.request('GET', '/health')[0] == 200)
        assert process.poll() is None
        assert endpoint.running(flat) and 'running' in endpoint.describe(flat)
        owner.sign_in('admin', PASSWORD)
        until(lambda: (data := owner.service('project_status')[1]) and data['instances'][0]['health'])
        restarted = subprocess.run([sys.executable, '-m', 'evlet', '--project', str(flat), 'restart', 'acme'],
                                   capture_output=True, text=True, env=SUBPROCESS_ENV, timeout=120)
        assert restarted.returncode == 0, restarted.stdout + restarted.stderr
        assert 'The project endpoint runs operation' in restarted.stdout
        latest = oplog.operations(flat)[0]
        assert (latest['kind'], latest['origin'], latest['result']) == ('instance_restart', 'cli', 'ok')
        assert healthy(instance_port)
    finally:
        output = stop_process(process)
    assert process.returncode is not None and not healthy(instance_port), output

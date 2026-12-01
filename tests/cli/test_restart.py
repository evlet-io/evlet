"""evlet restart: read-only checks on a real project and SQLite instance, then a fake sudo systemctl restart."""

import http.server
import json
import subprocess
import sys
import threading

import pytest

from evlet import framework
from evlet.cli import proxy, restart as restarting, site
from evlet.cli.install import install
from evlet.cli.instance import set_domain
from evlet.cli.main import main
from evlet.cli.project import instance_guard
from evlet.instances import read_lock
from support_cli import Clock, Systemd, change_model


def move_calls(connection):
    connection.execute('CREATE TABLE IF NOT EXISTS evlet_moved_calls (id INTEGER PRIMARY KEY, tool TEXT NOT NULL)')


# A framework step this Evlet has but the instance has not run yet.
PENDING_STEP = framework.FrameworkStep('0099_move_calls', 'Move legacy call rows to evlet_moved_calls.', move_calls)


@pytest.fixture
def units(installed, tmp_path):
    """The unit evlet setup --host --apply writes for acme, on port 8010."""
    folder = tmp_path / 'systemd'
    folder.mkdir()
    (folder / 'evlet-acme.service').write_text(proxy.systemd_unit(installed, 'acme', 8010, 'evlet'))
    return folder


def call(root, units, server=None, **values):
    server = server or Systemd()
    clock, lines = Clock(), []
    values = {'yes': True, **values}
    result = restarting.restart(root, 'acme', unit_dir=units, run=server.run, which=lambda name: '/usr/bin/' + name,
                                fetch=server.fetch, sleep=clock.sleep, clock=clock, out=lines.append, **values)
    return result, lines, server


def test_all_checks_pass_then_it_restarts_and_waits_for_health(installed, units):
    result, lines, server = call(installed, units)
    assert result is True
    assert lines == ['Instance: ok', 'Apps: ok (notes 0.1.0)', 'Routes: ok (no domain)', 'Migrations: ok (none pending)',
                     f'Service: ok ({units}/evlet-acme.service, port 8010)', '$ sudo systemctl restart evlet-acme',
                     'acme is back up on 127.0.0.1:8010']
    assert server.ran == [['sudo', 'systemctl', 'restart', 'evlet-acme']] and server.health == [(8010, None)]


def test_a_domain_is_sent_as_host_and_named_in_the_result(installed, units):
    set_domain(installed, 'acme', 'erp.example.com')
    result, lines, server = call(installed, units)
    assert result is True and 'Routes: ok (primary host erp.example.com)' in lines
    assert lines[-1] == 'acme is back up at https://erp.example.com' and server.health == [(8010, 'erp.example.com')]


def test_pending_migrations_refuse_and_restart_nothing(installed, units, monkeypatch):
    from evlet.migrations import MigrationPlan

    class Waiting:
        name = 'app5_notes__0002_done'
    with monkeypatch.context() as patch:
        patch.setattr(framework, 'STEPS', (*framework.STEPS, PENDING_STEP))
        result, lines, server = call(installed, units)
    assert result is False and server.ran == [] and server.health == []
    assert 'Migrations: pending: 0099_move_calls. Run evlet migrate acme first' in lines
    assert lines[-1] == 'Checks failed. evlet-acme was not restarted and keeps running as it was.'
    monkeypatch.setattr('evlet.database.Database.plan', lambda self, migrations: MigrationPlan('upgrade', (Waiting,), (), ''))
    result, lines, server = call(installed, units)
    assert result is False and server.ran == []
    assert 'Migrations: pending: app5_notes__0002_done. Run evlet migrate acme first' in lines


def test_changed_app_source_refuses_until_migrated(installed, units):
    change_model(installed)
    result, lines, server = call(installed, units)
    assert result is False and server.ran == []
    assert 'Apps: notes differs from apps.lock. Run evlet migrate acme first' in lines
    assert 'Migrations: skipped until the apps load' in lines and 'Routes: skipped until the apps load' in lines
    # Nothing was migrated on its own.
    assert read_lock(installed / 'instances/acme')['apps']['notes'] == json.loads((installed / 'instances/acme/apps.lock').read_text())['apps']['notes']
    install(installed, 'acme', trust=True)
    assert call(installed, units)[0] is True


@pytest.mark.parametrize('breakage, label, message', [
    (lambda path: (path / 'config.py').write_text('raise ValueError("config.py is broken")\n'), 'Instance', 'config.py is broken'),
    (lambda path: (path / 'routes.py').write_text('raise ValueError("routes.py is broken")\n'), 'Instance', 'routes.py is broken'),
    (lambda path: (path / 'routes.py').write_text('unknown = 1\n'), 'Routes', "unknown name 'unknown'"),
    (lambda path: (path / 'apps.lock').write_text('{"apps": {}}'), 'Apps', 'differs from apps.lock'),
    (lambda path: (path / '.install-journal.json').write_text('{}'), 'Apps', 'Interrupted installation'),
    (lambda path: (path.parents[1] / 'apps/notes/notes/models/__init__.py').write_text('raise ImportError("notes cannot import")\n'),
     'Apps', 'notes'),
])
def test_each_failing_check_leaves_the_service_alone(installed, units, breakage, label, message):
    breakage(installed / 'instances/acme')
    result, lines, server = call(installed, units)
    assert result is False and server.ran == [] and server.health == []
    line = next(item for item in lines if item.startswith(label + ':'))
    assert line != f'{label}: ok' and message in line
    if label == 'Instance':
        assert 'Apps: skipped until the instance loads' in lines


def test_an_evlet_upgrade_without_migrate_refuses(installed, units, monkeypatch):
    monkeypatch.setattr(framework, 'version', lambda: '9.9.9')
    result, lines, server = call(installed, units)
    assert result is False and server.ran == []
    assert any(line.startswith('Migrations: Evlet 9.9.9 is installed but acme was migrated with Evlet ')
               and line.endswith('Run evlet migrate acme first') for line in lines)


def test_a_running_migrate_stops_the_checks(installed, units):
    with instance_guard(installed / 'instances/acme'):
        result, lines, server = call(installed, units)
    assert result is False and server.ran == []
    assert lines[0] == 'Instance: another command, such as evlet migrate acme, is changing it. Wait for it to finish, then try again'


def test_without_a_unit_or_systemd_it_says_how_to_restart_by_hand(installed, units):
    (units / 'evlet-acme.service').unlink()
    result, lines, server = call(installed, units)
    assert result is False and server.ran == []
    service = next(line for line in lines if line.startswith('Service:'))
    assert f'{units}/evlet-acme.service is not installed' in service
    assert 'evlet serve acme' in service and 'evlet dev reloads by itself' in service
    lines = []
    result = restarting.restart(installed, 'acme', unit_dir=units, which=lambda name: None, yes=True, out=lines.append,
                                run=lambda *args, **values: pytest.fail('ran a command'))
    assert result is False and 'Service: this machine has no systemd. Restart it by hand instead' in '\n'.join(lines)


@pytest.mark.parametrize('text, message', [
    ('[Service]\nExecStart=/usr/bin/gunicorn app:app\n', 'not an Evlet unit'),
    ('[Service]\nExecStart=/srv/.venv/bin/python -m evlet serve other --port 8020\n', 'serves instance other, not acme'),
    ('[Service]\nExecStart=/srv/.venv/bin/python -m evlet serve acme --project /elsewhere --port 8020\n', 'serves the project in /elsewhere'),
])
def test_a_unit_that_is_not_this_instance_is_refused(installed, units, text, message):
    (units / 'evlet-acme.service').write_text(text)
    result, lines, server = call(installed, units)
    assert result is False and server.ran == []
    assert message in next(line for line in lines if line.startswith('Service:'))


def test_the_port_comes_from_the_unit_and_service_picks_another_unit(installed, units):
    assert restarting.unit_options(proxy.systemd_unit(installed, 'acme', 8010, 'evlet')) == ('acme', str(installed), 8010)
    assert restarting.unit_options('[Service]\nExecStart=/x/python -m evlet serve demo --jobs\n') == ('demo', None, 8000)
    assert restarting.unit_options('ExecStart=-/x/evlet serve demo --port=9001\n') == ('demo', None, 9001)
    assert restarting.unit_options('ExecStart=/x/python -m evlet serve demo --port many\n') is None
    (units / 'evlet-acme.service').write_text(proxy.systemd_unit(installed, 'acme', 8123, 'evlet'))
    result, lines, server = call(installed, units)
    assert result is True and server.health == [(8123, None)] and lines[-1] == 'acme is back up on 127.0.0.1:8123'
    (units / 'evlet-acme.service').rename(units / 'erp.service')
    result, lines, server = call(installed, units, service='erp.service')
    assert result is True and server.ran == [['sudo', 'systemctl', 'restart', 'erp']]
    with pytest.raises(ValueError, match='--service takes'):
        call(installed, units, service='erp; rm -rf /')


def test_a_health_timeout_or_a_failed_systemctl_prints_the_journal(installed, units):
    result, lines, server = call(installed, units, server=Systemd(answers=False), timeout=3)
    assert result is False
    assert server.ran == [['sudo', 'systemctl', 'restart', 'evlet-acme'], ['journalctl', '-u', 'evlet-acme', '-n', '20', '--no-pager']]
    assert len(server.health) == 7  # every half second for 3 seconds, then once more at the deadline
    text = '\n'.join(lines)
    assert 'evlet-acme did not answer http://127.0.0.1:8010/health within 3 seconds.' in text
    assert 'Last 20 lines of its journal:' in text and 'ValueError: something broke' in text and 'is back up' not in text
    server = Systemd()

    def run(args, **values):
        if args[0] == 'sudo':
            server.ran.append(args)
            raise subprocess.CalledProcessError(1, args)
        return server.run(args, **values)
    lines = []
    result = restarting.restart(installed, 'acme', unit_dir=units, run=run, which=lambda name: '/usr/bin/' + name, yes=True,
                                fetch=server.fetch, out=lines.append)
    assert result is False and server.health == []
    assert any('sudo systemctl restart evlet-acme failed' in line for line in lines) and 'ValueError: something broke' in lines[-1]


def test_check_only_without_a_terminal_and_asking_in_one(installed, units):
    result, lines, server = call(installed, units, check_only=True, yes=False)
    assert result is True and server.ran == [] and server.health == []
    assert lines[-1] == 'All checks passed. Run evlet restart acme to restart evlet-acme.'
    result, lines, server = call(installed, units, yes=False, interactive=False)
    assert result is False and server.ran == []
    assert lines[-1] == 'No terminal to confirm the restart. Run evlet restart acme --yes to restart without asking.'
    asked = []
    result, lines, server = call(installed, units, yes=False, interactive=True, ask=lambda text: asked.append(text) or 'n')
    assert result is False and server.ran == [] and asked == ['Restart evlet-acme now? [y/N] '] and lines[-1] == 'Nothing was restarted.'
    result, lines, server = call(installed, units, yes=False, interactive=True, ask=lambda text: 'y')
    assert result is True and server.ran == [['sudo', 'systemctl', 'restart', 'evlet-acme']]


def test_command_line(installed, units, monkeypatch, capsys):
    monkeypatch.setattr(site, 'SYSTEMD_DIR', str(units))
    monkeypatch.setattr('shutil.which', lambda name: '/usr/bin/' + name)
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: False)
    main(['restart', 'acme', '--check', '--project', str(installed)])
    out = capsys.readouterr().out
    assert 'Migrations: ok (none pending)' in out and 'All checks passed' in out
    with pytest.raises(SystemExit) as stopped:
        main(['restart', 'acme', '--project', str(installed)])
    assert stopped.value.code == 1 and 'Run evlet restart acme --yes' in capsys.readouterr().out
    monkeypatch.setattr(framework, 'STEPS', (*framework.STEPS, PENDING_STEP))
    with pytest.raises(SystemExit):
        main(['restart', 'acme', '--yes', '--project', str(installed)])
    assert 'Run evlet migrate acme first' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(['restart', 'acme', '--timeout', '0', '--project', str(installed)])
    assert '--timeout between 1 and 3600' in capsys.readouterr().err


def test_health_asks_loopback_with_the_host_header():
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers['Host']))
            body = b'{"status": "ok"}' if self.headers['Host'] == 'erp.example.com' else b'{}'
            self.send_response(200 if body != b'{}' else 404)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        assert restarting.health(port, 'erp.example.com') is True and restarting.health(port, None) is False
    finally:
        server.shutdown()
        server.server_close()
    assert seen == [('/health', 'erp.example.com'), ('/health', f'127.0.0.1:{port}')]
    assert restarting.health(port, None) is False  # nothing listens any more

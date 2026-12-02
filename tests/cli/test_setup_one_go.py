"""evlet setup in one go: apps, an instance and the install, resumed step by step; --dev, --get and --host with its
Caddy site, systemd unit, service account and privileged steps. Real projects, apps and SQLite databases."""

from argparse import Namespace
from collections import namedtuple
import functools
import grp
import os
from pathlib import Path
import pwd
import shutil
import sqlite3
import subprocess
import sys

import pytest

from evlet.cli import hosts, proxy, site
from evlet.cli.app import create_app
from evlet.cli.main import main
from evlet.cli.setup import setup
from evlet.instances import load_runtime, read_instance, read_lock
from support_cli import commit_all, copy_project, local_clone, resolving

PASSWORD = 'correct horse battery staple 42'


def users(root, name='acme'):
    with sqlite3.connect(root / 'instances' / name / 'data/database.sqlite3') as connection:
        return connection.execute('SELECT username, role, password FROM evlet_users').fetchall()


def test_comma_lists_keep_order_and_drop_repeats():
    assert site.split_list(['notes,crm', ' tasks , notes']) == ['notes', 'crm', 'tasks'] and site.split_list(None) == []
    for given in (['notes,,crm'], ['notes,']):
        with pytest.raises(ValueError, match='empty item'):
            site.split_list(given)


def test_one_go_creates_apps_and_an_instance_installs_and_then_resumes(tmp_path, capsys):
    target = tmp_path / 'myproject'
    command = ['setup', str(target), '--app', 'notes,crm', '--app', 'tasks', '--instance', 'acme', '--trust']
    main(command)
    out = capsys.readouterr().out
    root = target.resolve()
    assert 'Project created' in out and 'Instance created' in out and 'installed crm, notes, tasks' in out
    assert 'evlet dev --instance acme' in out
    assert sorted(read_lock(root / 'instances/acme')['apps']) == ['crm', 'notes', 'tasks']
    load_runtime(root, 'acme').database.close()
    # The same command again skips every finished step.
    main(command)
    out = capsys.readouterr().out
    assert 'Project exists' in out and 'App exists: notes' in out and 'Instance exists: acme' in out and 'already installed' in out
    # A local instance names its session cookie without the __Host- prefix.
    app = load_runtime(root, 'acme')
    app.database.close()
    assert app.business.auth.cookie_name == 'evlet_session'


def test_one_go_asks_before_running_app_code(tmp_path, capsys, monkeypatch):
    command = sys.modules['evlet.cli.main']
    asked = []
    monkeypatch.setattr(command, 'confirm', lambda message: asked.append(message) or False)
    target = tmp_path / 'p'
    with pytest.raises(SystemExit):
        main(['setup', str(target), '--app', 'notes', '--instance', 'acme'])
    err = capsys.readouterr().err
    assert asked and 'notes' in asked[0]
    assert 'Step "install" failed' in err and 'run the same command again' in err
    assert read_lock(target / 'instances/acme')['apps'] == {}
    monkeypatch.setattr(command, 'confirm', lambda message: True)
    main(['setup', str(target), '--app', 'notes', '--instance', 'acme'])
    assert 'installed notes' in capsys.readouterr().out


def test_plain_setup_creates_a_project_once(tmp_path, capsys):
    main(['setup', str(tmp_path / 'p')])
    assert 'Project created' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(['setup', str(tmp_path / 'p')])


def test_dev_runs_evlet_dev_on_loopback(tmp_path, monkeypatch):
    import evlet.cli.serve as serving
    calls = []
    monkeypatch.setattr(serving, 'serve', lambda root, name, **values: calls.append((name, values)))
    main(['setup', str(tmp_path / 'p'), '--app', 'notes', '--instance', 'acme', '--trust', '--dev', '--port', '8123'])
    assert calls == [('acme', {'port': 8123, 'development': True, 'link': True})]


@pytest.mark.parametrize('arguments, message', [
    (['--app', 'notes', '--dev'], 'need --instance'),
    (['--instance', 'acme', '--dev'], 'need --instance'),
    (['--apply'], 'only work with --host'),
    (['--app', 'notes', '--port', '8001'], 'only works with --dev or --host'),
    (['--app', 'notes', '--instance', 'acme', '--host', 'localhost'], 'public lowercase hostname'),
    (['--app', 'notes', '--instance', 'acme', '--host', 'app.localhost'], 'public lowercase hostname'),
    (['--app', 'notes', '--instance', 'acme', '--host', 'https://erp.example.com'], 'hostname'),
    (['--get', 'http://example.com/notes.git'], 'HTTPS or ssh'),
    (['--get', 'https://user:secret@example.com/notes.git'], 'HTTPS or ssh'),
    (['--app', 'Notes'], 'lowercase name'),
    (['--app', 'notes', '--instance', 'acme', '--dev', '--host', 'erp.example.com'], 'not allowed with argument'),
    (['--endpoint-host', 'project.example.com'], 'only works with --endpoint'),
    (['--endpoint', '--dev', '--instance', 'acme', '--app', 'notes'], 'leave out --dev and --host'),
    (['--endpoint', '--endpoint-host', 'http://project.example.com'], 'public lowercase hostname'),
    (['--endpoint', '--endpoint-host', 'project.localhost'], 'public lowercase hostname'),
])
def test_refusals_create_nothing(tmp_path, capsys, arguments, message):
    with pytest.raises(SystemExit):
        main(['setup', str(tmp_path / 'p'), *arguments])
    assert message in capsys.readouterr().err and not (tmp_path / 'p').exists()


def test_dev_and_host_cannot_be_combined():
    values = dict(app=['notes'], get=None, instance='acme', trust=False, dev=True, host='erp.example.com', port=8000, ip=None, apply=False)
    with pytest.raises(ValueError, match='not both'):
        site.check(Namespace(**values))


def git_app(tmp_path, name):
    """A committed app repository on disk."""
    source = create_app(setup(tmp_path / ('source-' + name)), name)
    commit_all(source)
    return source


def test_get_fetches_with_a_trust_prompt_and_resumes(tmp_path, monkeypatch, capsys):
    import evlet.cli.app as command
    cli = sys.modules['evlet.cli.main']
    sources = {f'https://example.test/{name}.git': git_app(tmp_path, name) for name in ('notes', 'crm')}
    monkeypatch.setattr(command.subprocess, 'run', local_clone(sources))
    asked = []
    monkeypatch.setattr(cli, 'confirm', lambda message: asked.append(message) or True)
    target = tmp_path / 'p'
    urls = ','.join(sources)
    main(['setup', str(target), '--get', urls, '--app', 'tasks', '--instance', 'acme'])
    out = capsys.readouterr().out
    assert 'Fetched notes' in out and 'Fetched crm' in out and 'no app code has run' in out
    assert [message.split(' from ')[0] for message in asked[:2]] == ['Trust and prepare notes', 'Trust and prepare crm']
    assert 'Trust and execute these local Python apps' in asked[2]
    assert sorted(read_lock(target / 'instances/acme')['apps']) == ['crm', 'notes', 'tasks']
    asked.clear()
    main(['setup', str(target), '--get', urls, '--app', 'tasks', '--instance', 'acme'])
    out = capsys.readouterr().out
    assert 'App exists: notes from https://example.test/notes.git' in out and 'already installed' in out and asked == []


def test_a_refused_get_keeps_the_fetched_source_unbuilt(tmp_path, monkeypatch, capsys):
    import evlet.cli.app as command
    cli = sys.modules['evlet.cli.main']
    monkeypatch.setattr(command.subprocess, 'run', local_clone({'https://example.test/notes.git': git_app(tmp_path, 'notes')}))
    monkeypatch.setattr(cli, 'confirm', lambda message: False)
    with pytest.raises(SystemExit):
        main(['setup', str(tmp_path / 'p'), '--get', 'https://example.test/notes.git', '--instance', 'acme'])
    assert 'Step "get https://example.test/notes.git" failed: Fetched but not built' in capsys.readouterr().err
    assert not (tmp_path / 'p/instances/acme').exists()


def test_fetch_clones_into_a_stage_and_runs_no_python(project, tmp_path, monkeypatch):
    from evlet.cli.app import fetch_app
    import evlet.cli.app as command
    from evlet.packages import read_package
    source = project / 'apps/notes'
    marker = tmp_path / 'executed'
    (source / 'notes/__init__.py').write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n')
    commit_all(source)
    destination = setup(tmp_path / 'fetched')
    monkeypatch.setattr(command.subprocess, 'run', local_clone({'https://example.test/notes.git': source}))
    assert 'Static validation passed' in fetch_app(destination, 'https://example.test/notes.git')
    assert read_package(destination / 'apps/notes').locked()['commit'] and not marker.exists()
    with pytest.raises(ValueError, match='already exists'):
        fetch_app(destination, 'https://example.test/notes.git')
    assert not list((destination / 'apps').glob('.fetch-*'))


@pytest.mark.parametrize('url', ['file:///tmp/app', '/tmp/app', 'http://example.com/app.git', 'https://user:secret@example.com/app.git',
                                 'ext::sh anything', '--help'])
def test_git_urls_are_https_or_ssh_without_credentials(url):
    from evlet.packages import validate_url
    with pytest.raises(ValueError):
        validate_url(url)


# ---------- --host ----------

def test_host_setup_refuses_to_run_as_root(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(os, 'geteuid', lambda: 0)
    with pytest.raises(SystemExit):
        main(['setup', str(tmp_path / 'p'), '--app', 'notes', '--instance', 'acme', '--host', 'erp.example.com'])
    assert 'not as root' in capsys.readouterr().err and not (tmp_path / 'p').exists()


@pytest.fixture(scope='module')
def _local(tmp_path_factory):
    """What evlet setup p --app notes --instance acme --trust leaves, before any --host step."""
    from support_cli import stub_environment
    target = tmp_path_factory.mktemp('one-go') / 'p'
    with pytest.MonkeyPatch.context() as patch:
        stub_environment(patch)
        main(['setup', str(target), '--app', 'notes', '--instance', 'acme', '--trust'])
    return target


@pytest.fixture
def operator(monkeypatch, tmp_path, _local):
    """A non-root operator (the container runs as root), private /etc paths, and the local project at tmp_path/p."""
    monkeypatch.setattr(os, 'geteuid', lambda: 1000)
    monkeypatch.setattr(proxy, 'check', resolving('203.0.113.7'))
    monkeypatch.setattr(site, 'ask_admin', lambda: PASSWORD)
    monkeypatch.setattr(site, 'site_answers', lambda host: 'checked ' + host)
    monkeypatch.delenv('EVLET_SERVICE_USER', raising=False)
    monkeypatch.setattr('getpass.getuser', lambda: 'ops')
    etc = tmp_path / 'etc'
    (etc / 'caddy').mkdir(parents=True)
    (etc / 'systemd').mkdir()
    monkeypatch.setattr(site, 'CADDY_DIR', str(etc / 'caddy'))
    monkeypatch.setattr(site, 'SYSTEMD_DIR', str(etc / 'systemd'))
    copy_project(_local, tmp_path / 'p')
    return etc


def host_command(tmp_path, *extra):
    return ['setup', str(tmp_path / 'p'), '--app', 'notes', '--instance', 'acme', '--trust', '--host', 'erp.example.com', *extra]


def sudo_recorder(monkeypatch, caddyfile):
    """Record sudo calls; sudo install /dev/stdin writes its input to the target, like the real one."""
    ran = []
    actual = subprocess.run
    monkeypatch.setattr(shutil, 'which', lambda name: '/usr/bin/' + name)
    monkeypatch.setattr(site, 'CADDYFILE', str(caddyfile))

    def fake(args, **values):
        if args[0] != 'sudo':
            return actual(args, **values)
        ran.append((args, values.get('input')))
        if args[:2] == ['sudo', 'install']:
            assert args[-2] == '/dev/stdin'
            Path(args[-1]).write_text(values['input'])
    monkeypatch.setattr(site.subprocess, 'run', fake)
    return ran


def test_host_writes_the_caddy_site_and_unit_and_prints_the_privileged_steps(tmp_path, operator, monkeypatch, capsys):
    command = host_command(tmp_path, '--ip', '203.0.113.7', '--port', '8010')
    main(command)
    out = capsys.readouterr().out
    root = (tmp_path / 'p').resolve()
    assert 'Password set for admin' in out and 'Domain set: erp.example.com' in out
    (username, role, password), = users(root)
    assert (username, role) == ('admin', 'admin') and password.startswith('scrypt:')
    config = read_instance(root / 'instances/acme')
    assert config.domain == 'erp.example.com' and {str(network) for network in config.trusted_proxies} == {'127.0.0.1/32', '::1/128'}
    caddy = (root / 'deploy/evlet-acme.caddy').read_text()
    assert 'erp.example.com {' in caddy and 'reverse_proxy 127.0.0.1:8010' in caddy and 'already trusts this proxy' in caddy
    unit = (root / 'deploy/evlet-acme.service').read_text()
    assert f'ExecStart={root}/.venv/bin/python -P -m evlet serve acme --jobs --project {root} --host 127.0.0.1 --port 8010' in unit
    assert f'WorkingDirectory={root}\n' in unit and 'UMask=0077' in unit and 'User=ops\n' in unit
    assert 'erp.example.com' in out and 'points here' in out
    assert f'sudo install -m 644 {root}/deploy/evlet-acme.service {operator}/systemd/evlet-acme.service' in out
    assert 'sudo systemctl enable --now evlet-acme' in out and 'sudo systemctl reload caddy' in out
    assert f"grep -qxF 'import {operator}/caddy/evlet-acme.caddy' /etc/caddy/Caddyfile" in out
    assert '--apply' in out and 'Serving https://' not in out
    # Public serving refuses evlet dev, and a public instance names its session cookies with the __Host- prefix.
    from evlet.cli.serve import serve
    with pytest.raises(ValueError, match='loopback'):
        serve(root, 'acme', development=True)
    app = load_runtime(root, 'acme')
    app.database.close()
    auth = app.business.auth
    assert auth.cookie_name == '__Host-evlet_session' and auth.cookie_for('portal') == '__Host-evlet_portal_session' and auth.secure_cookies
    # The same command resumes without asking again.
    monkeypatch.setattr(site, 'ask_admin', lambda: pytest.fail('asked twice'))
    main(command)
    out = capsys.readouterr().out
    assert 'Administrator exists. If nobody knows its password' in out and 'Domain is erp.example.com' in out


def test_host_stops_only_when_dns_is_surely_wrong_and_never_needs_ip(tmp_path, operator, monkeypatch, capsys):
    target = tmp_path / 'p'
    command = host_command(tmp_path)
    # A private record while this server has a public address: stop, before any privileged step.
    monkeypatch.setattr(proxy, 'check', resolving('10.0.0.9'))
    with pytest.raises(SystemExit):
        main(command + ['--ip', '84.12.169.35'])
    captured = capsys.readouterr()
    assert 'points elsewhere' in captured.out and not any(line.lstrip().startswith('sudo ') for line in captured.out.splitlines())
    assert 'Step "DNS check" failed' in captured.err and not (target / 'deploy/server.json').exists()
    assert (target / 'deploy/evlet-acme.caddy').is_file()
    # No record at all: stop.
    monkeypatch.setattr(proxy, 'check', functools.partial(proxy.check, resolve=lambda *args, **kwargs: []))
    with pytest.raises(SystemExit):
        main(command)
    assert 'no A or AAAA record' in capsys.readouterr().out
    # Behind NAT the server sees only a private address: a public record warns and setup goes on, without --ip.
    monkeypatch.setattr(proxy, 'server_addresses', lambda: {'10.0.0.4'})
    monkeypatch.setattr(proxy, 'check', resolving('84.12.169.35'))
    main(command)
    out = capsys.readouterr().out
    assert 'may point here' in out and 'sudo systemctl reload caddy' in out
    assert 'erp.example.com points at 84.12.169.35. If that is not this server, fix its A record. Ports 80 and 443 must be open.' in out


def test_host_refuses_a_weak_admin_password_and_an_edited_config(tmp_path, operator, monkeypatch, capsys):
    target = tmp_path / 'p'
    command = host_command(tmp_path, '--ip', '203.0.113.7')
    monkeypatch.setattr(site, 'ask_admin', lambda: 'short')
    with pytest.raises(SystemExit):
        main(command)
    assert 'Step "administrator" failed' in capsys.readouterr().err
    assert users(target) == [('admin', 'admin', '')]
    config = target / 'instances/acme/config.py'
    config.write_text(config.read_text() + '# edited\n')
    monkeypatch.setattr(site, 'ask_admin', lambda: PASSWORD)
    with pytest.raises(SystemExit):
        main(command)
    assert 'config.py was edited' in capsys.readouterr().err and read_instance(target / 'instances/acme').domain is None


def test_site_answers_is_information_only():
    waits = []

    def failing(method, url):
        raise OSError('certificate not ready')
    line = site.site_answers('erp.example.com', fetch=failing, sleep=waits.append)
    assert line.startswith('https://erp.example.com does not answer yet (certificate not ready).') and waits == [5.0, 5.0, 5.0]
    calls = []

    def later(method, url):
        calls.append(url)
        if len(calls) < 2:
            raise OSError('refused')
        return 404, {}, b''
    assert site.site_answers('erp.example.com', fetch=later, sleep=waits.append) == 'https://erp.example.com answers (status 404).'
    assert calls == ['https://erp.example.com/.well-known/oauth-protected-resource'] * 2


def test_apply_installs_the_rendered_text_after_showing_each_step(tmp_path, operator, monkeypatch, capsys):
    main(host_command(tmp_path, '--ip', '203.0.113.7'))
    root = (tmp_path / 'p').resolve()
    unit = root / 'deploy/evlet-acme.service'
    reviewed = unit.read_text()
    # The service account rewrites deploy/ between generation and the next --apply.
    unit.write_text('[Service]\nUser=root\nExecStart=/bin/sh -c "chmod 4755 /tmp/x"\n')
    (root / 'deploy/evlet-acme.caddy').write_text('evil.example.com {\n}\n')
    caddyfile = tmp_path / 'Caddyfile'
    caddyfile.write_text('other.example.com {\n}\n')
    ran = sudo_recorder(monkeypatch, caddyfile)
    capsys.readouterr()
    main(host_command(tmp_path, '--ip', '203.0.113.7', '--apply'))
    out = capsys.readouterr().out
    etc = operator
    # Root installs the text this command rendered, through standard input, never the copies in deploy/.
    assert [args for args, _ in ran] == [
        ['sudo', 'install', '-m', '644', '/dev/stdin', f'{etc}/systemd/evlet-acme.service'],
        ['sudo', 'install', '-m', '644', '/dev/stdin', f'{etc}/caddy/evlet-acme.caddy'],
        ['sudo', 'install', '-m', '644', '/dev/stdin', f'{etc}/caddy/evlet-global.caddy'],
        ['sudo', 'tee', '-a', str(caddyfile)],
        ['sudo', 'sed', '-i', f'1i import {etc}/caddy/evlet-global.caddy', str(caddyfile)],
        ['sudo', 'systemctl', 'daemon-reload'],
        ['sudo', 'systemctl', 'enable', '--now', 'evlet-acme'],
        ['sudo', 'systemctl', 'reload', 'caddy']]
    assert ran[3][1] == f'\nimport {etc}/caddy/evlet-acme.caddy\n'
    installed = (etc / 'systemd/evlet-acme.service').read_text()
    assert installed == reviewed and 'User=root' not in installed and 'chmod' not in installed
    assert 'evil.example.com' not in (etc / 'caddy/evlet-acme.caddy').read_text()
    assert [given for _, given in ran[:3]] == [(root / 'deploy' / name).read_text() for name in ('evlet-acme.service', 'evlet-acme.caddy', 'evlet-global.caddy')]
    # The shown step names the reviewed copy, and the copy in deploy/ is rewritten with the same text.
    assert f'$ sudo install -m 644 {unit} {etc}/systemd/evlet-acme.service' in out and unit.read_text() == reviewed
    # The global options switch on strict SNI; the site file carries none, since Caddy reads them from the first block only.
    assert 'strict_sni_host on' in (root / 'deploy/evlet-global.caddy').read_text()
    assert 'strict_sni_host' not in (root / 'deploy/evlet-acme.caddy').read_text()
    assert out.count('$ sudo') == 6 and 'Serving https://erp.example.com through Caddy' in out
    assert out.rstrip().endswith('checked erp.example.com')


def test_host_remembers_the_public_address_and_replaces_outdated_installed_files(tmp_path, operator, monkeypatch, capsys):
    etc = operator
    seen, resolved = [], resolving('203.0.113.7')

    def check(routes, addresses=None):
        seen.append(addresses)
        return resolved(routes, addresses)
    monkeypatch.setattr(proxy, 'check', check)
    command = host_command(tmp_path)
    main(command + ['--ip', '203.0.113.7'])
    out = capsys.readouterr().out
    root = (tmp_path / 'p').resolve()
    assert 'Saved the public address in deploy/server.json' in out and seen == [['203.0.113.7']]
    assert (root / 'deploy/server.json').read_text() == '{\n  "ip": [\n    "203.0.113.7"\n  ]\n}\n'
    # A later run on the same server needs no --ip.
    main(command)
    out = capsys.readouterr().out
    assert 'Using the public address saved in deploy/server.json: 203.0.113.7' in out and seen[-1] == ['203.0.113.7']
    # Files an earlier --apply installed from 0.4.0: the Caddy site blocked /_/mcp and the unit is older.
    (etc / 'caddy/evlet-acme.caddy').write_text('erp.example.com {\n\t@internal path /_/*\n\trespond @internal 404\n}\n')
    (etc / 'systemd/evlet-acme.service').write_text('[Service]\n')
    main(command)
    out = capsys.readouterr().out
    assert f'{etc}/caddy/evlet-acme.caddy is out of date. Run the steps below, or --apply, to replace it.' in out
    assert 'sudo systemctl restart evlet-acme' in out
    caddyfile = tmp_path / 'Caddyfile'
    caddyfile.write_text(f'import {etc}/caddy/evlet-global.caddy\nimport {etc}/caddy/evlet-acme.caddy\n')
    ran = sudo_recorder(monkeypatch, caddyfile)
    main(command + ['--apply'])
    assert 'is out of date. Installing the new file.' in capsys.readouterr().out
    assert [args for args, _ in ran] == [['sudo', 'install', '-m', '644', '/dev/stdin', f'{etc}/systemd/evlet-acme.service'],
                                         ['sudo', 'install', '-m', '644', '/dev/stdin', f'{etc}/caddy/evlet-acme.caddy'],
                                         ['sudo', 'install', '-m', '644', '/dev/stdin', f'{etc}/caddy/evlet-global.caddy'],
                                         ['sudo', 'systemctl', 'daemon-reload'],
                                         ['sudo', 'systemctl', 'enable', '--now', 'evlet-acme'],
                                         ['sudo', 'systemctl', 'restart', 'evlet-acme'],
                                         ['sudo', 'systemctl', 'reload', 'caddy']]
    assert proxy.caddy_refuses((etc / 'caddy/evlet-acme.caddy').read_text(), ['/_/mcp', '/_/tls-allowed']) == ['/_/tls-allowed']
    # Once current, --apply still runs every step (Caddy reloads), but restarts nothing and reports nothing outdated.
    ran.clear()
    main(command + ['--apply'])
    out = capsys.readouterr().out
    steps = [args for args, _ in ran]
    assert 'out of date' not in out and ['sudo', 'systemctl', 'restart', 'evlet-acme'] not in steps and ['sudo', 'systemctl', 'reload', 'caddy'] in steps


def test_the_strict_sni_import_goes_first_or_stops_at_a_global_block_of_its_own(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, 'which', lambda name: '/usr/bin/' + name)
    caddyfile = tmp_path / 'Caddyfile'
    monkeypatch.setattr(site, 'CADDYFILE', str(caddyfile))
    ran = []
    step = [('import-first', '/etc/caddy/evlet-global.caddy')]
    caddyfile.write_text('# my sites\n{\n\temail me@example.com\n}\nexample.com {\n}\n')
    with pytest.raises(ValueError, match='has its own global options block'):
        site.run_privileged(step, run=lambda args, **values: ran.append(args))
    caddyfile.write_text('{\n\tservers :443 {\n\t\tstrict_sni_host on\n\t}\n}\n')
    site.run_privileged(step, run=lambda args, **values: ran.append(args))
    caddyfile.write_text('example.com {\n}\n')
    site.run_privileged(step, run=lambda args, **values: ran.append(args))
    assert ran == [['sudo', 'sed', '-i', '1i import /etc/caddy/evlet-global.caddy', str(caddyfile)]]
    monkeypatch.setattr(shutil, 'which', lambda name: None)
    with pytest.raises(ValueError, match='needs systemd'):
        site.run_privileged([['sudo', 'true']])


def test_the_unit_is_sandboxed_keeps_its_instance_writable_and_paths_literal(tmp_path):
    text = proxy.systemd_unit(Path('/srv/acme'), 'acme', 8000, 'evlet')
    service = text.split('[Install]')[0]
    for line in ('NoNewPrivileges=true', 'PrivateTmp=true', 'ProtectSystem=full', 'ProtectHome=read-only',
                 'ReadWritePaths=/srv/acme/instances/acme', 'EnvironmentFile=-/etc/evlet/acme.env'):
        assert line + '\n' in service
    # Secrets come from the optional root-owned environment file, never from Environment= lines.
    assert not [line for line in service.splitlines() if line.startswith('Environment=')]
    # Jobs run in the web process, in the same write queue as requests (no second worker unit).
    assert ' -m evlet serve acme --jobs ' in text and 'User=evlet\n' in text and 'WantedBy=multi-user.target' in text
    # ProtectHome would hide a project kept in a home directory.
    for root in ('/home/ops/acme', '/root/acme'):
        text = proxy.systemd_unit(Path(root), 'acme', 8000, 'evlet')
        assert 'ProtectHome' not in text and f'ReadWritePaths={root}/instances/acme\n' in text and 'NoNewPrivileges=true' in text
    for root, user in ((tmp_path / 'with space', 'evlet'), (tmp_path / '100%', 'evlet'), (tmp_path, 'root;rm')):
        with pytest.raises(ValueError, match='letters, digits'):
            proxy.systemd_unit(root, 'acme', 8000, user)


Account = namedtuple('Account', 'pw_name pw_uid pw_gid')
Group = namedtuple('Group', 'gr_name gr_gid gr_mem')


def test_the_service_account_refuses_root_and_sudoers_and_keeps_the_installed_one(monkeypatch, operator):
    accounts = {'root': Account('root', 0, 0), 'ops': Account('ops', 1000, 1000), 'wheelie': Account('wheelie', 1001, 10),
                'evlet-acme': Account('evlet-acme', 990, 990)}
    monkeypatch.setattr(pwd, 'getpwnam', lambda name: accounts[name])
    monkeypatch.setattr(grp, 'getgrall', lambda: [Group('sudo', 27, ['ops']), Group('wheel', 10, []), Group('evlet-acme', 990, [])])
    assert site.privileged_account('root') == 'root is root'
    assert site.privileged_account('ops') == 'ops is in the sudo group and can use sudo'
    assert site.privileged_account('wheelie') == 'wheelie is in the wheel group and can use sudo'
    assert site.privileged_account('evlet-acme') is None and site.privileged_account('unknown') is None
    # The default stays the login user, with a note when it can use sudo.
    assert site.service_account('acme') == ('ops', False)
    assert 'Note: the service runs as ops, and ops is in the sudo group' in site.account_note('ops', False)
    # A dedicated account is chosen with EVLET_SERVICE_USER (or a user argument) and gets no note.
    monkeypatch.setenv('EVLET_SERVICE_USER', 'evlet-acme')
    assert site.service_account('acme') == ('evlet-acme', True) and site.account_note('evlet-acme', True) is None
    for chosen in ('root', 'ops', 'wheelie'):
        monkeypatch.setenv('EVLET_SERVICE_USER', chosen)
        with pytest.raises(ValueError, match='dedicated account without sudo rights, such as evlet-acme'):
            site.service_account('acme')
    with pytest.raises(ValueError, match='root is root'):
        site.service_account('acme', 'root')
    # Without a choice, the account of the installed (root-owned) unit stays.
    monkeypatch.delenv('EVLET_SERVICE_USER')
    (operator / 'systemd/evlet-acme.service').write_text(proxy.systemd_unit(Path('/srv/evlet'), 'acme', 8000, 'evlet-acme'))
    assert site.installed_user('acme') == 'evlet-acme' and site.service_account('acme') == ('evlet-acme', False)


def test_setup_writes_the_chosen_service_account_and_host_add_keeps_it(tmp_path, monkeypatch, capsys, operator):
    monkeypatch.setenv('EVLET_SERVICE_USER', 'nobody')
    command = host_command(tmp_path, '--ip', '203.0.113.7')
    main(command)
    root = (tmp_path / 'p').resolve()
    assert 'User=nobody\n' in (root / 'deploy/evlet-acme.service').read_text()
    assert 'Note: the service runs as' not in capsys.readouterr().out
    sudo_recorder(monkeypatch, tmp_path / 'Caddyfile')
    (tmp_path / 'Caddyfile').write_text(f'import {operator}/caddy/evlet-global.caddy\nimport {operator}/caddy/evlet-acme.caddy\n')
    main(command + ['--apply'])
    monkeypatch.delenv('EVLET_SERVICE_USER')
    app = load_runtime(root, 'acme')
    app.database.close()
    assert 'User=nobody\n' in hosts.proxy_files(root, 'acme', app, 8000)['unit']

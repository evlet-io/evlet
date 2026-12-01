"""Break glass: `evlet controls grant` makes an active admin from the shell and handles the allowed networks."""

import json
import shutil
import sqlite3

import pytest

from evlet.cli.install import install
from evlet.cli.main import main
from evlet.controls import grant
from support import PASSWORD, client
from support_controls import audit_rows, forget_apps, runtime, save


@pytest.fixture(scope='module')
def installed(tmp_path_factory):
    """A project whose instance acme has the notes app and an inactive viewer mariam, built once per module."""
    import importlib
    from evlet.cli.app import create_app
    from evlet.cli.instance import create_instance
    from evlet.cli.setup import setup
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(importlib.import_module('evlet.cli.setup'), 'create_environment',
                      lambda root, framework: (root / '.venv').mkdir())
        root = setup(tmp_path_factory.mktemp('break-glass') / 'project').resolve()
    create_app(root, 'notes', legacy=True)
    create_instance(root, 'acme')
    install(root, 'acme', app_name='notes', trust=True)
    app = runtime(root)
    try:
        mariam = app.business.auth.create_user(username='mariam', password=PASSWORD, role='viewer')
        app.business.auth.update_user(mariam.id, {'active': False})
    finally:
        app.database.close()
    yield root
    forget_apps('notes')


def instance(installed, tmp_path, networks=None):
    """A copy of the installed project with, optionally, allowed networks saved in Controls."""
    project = tmp_path / 'project'
    shutil.copytree(installed, project, symlinks=True)
    path = project / 'instances/acme/data/database.sqlite3'
    if networks is not None:
        with sqlite3.connect(path) as db:
            db.execute("INSERT INTO evlet_overrides (kind, key, value) VALUES ('setting', 'security.controls_ips', ?)",
                       (json.dumps(networks),))
    return project, path


def stored(path):
    """The saved allowed networks and the areas of the audit rows the shell wrote."""
    with sqlite3.connect(path) as db:
        row = db.execute("SELECT value FROM evlet_overrides WHERE kind='setting' AND key='security.controls_ips'").fetchone()
        areas = [area for (area,) in db.execute("SELECT area FROM evlet_audit WHERE actor='cli' ORDER BY id")]
    return (json.loads(row[0]) if row else None), areas


def grant_output(project, capsys, *flags):
    capsys.readouterr()
    main(['controls', 'grant', 'acme', 'mariam', *flags, '--project', str(project)])
    return capsys.readouterr().out


def test_grant_makes_an_active_admin_with_a_cli_audit_row(installed, tmp_path, capsys):
    project, path = instance(installed, tmp_path)
    with pytest.raises(SystemExit):
        main(['controls', 'grant', 'acme', 'nobody', '--project', str(project)])
    # Without allowed networks the output says nothing about them.
    assert grant_output(project, capsys).strip() == 'mariam is now an active admin.'
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT role, active FROM evlet_users WHERE username='mariam'").fetchone() == ('admin', 1)
        assert db.execute('SELECT actor, area, target FROM evlet_audit').fetchall() == [('cli', 'Users', 'mariam')]


@pytest.mark.parametrize('ssh, expected', [
    ('203.0.113.9 50000 10.0.0.2 22', 'your SSH address 203.0.113.9 is not in them, so you are still locked out. Run this again with --clear-allowlist'),
    ('10.1.2.3 50000 10.0.0.2 22', 'Your SSH address 10.1.2.3 is in them.'),
    (None, 'If you open it from another address you are still locked out: run this again with --clear-allowlist.'),
])
def test_grant_keeps_allowed_networks_and_says_whether_they_lock_you_out(installed, tmp_path, monkeypatch, capsys, ssh, expected):
    project, path = instance(installed, tmp_path, ['10.0.0.0/8'])
    monkeypatch.delenv('SSH_CLIENT', raising=False)
    if ssh is None:
        monkeypatch.delenv('SSH_CONNECTION', raising=False)
    else:
        monkeypatch.setenv('SSH_CONNECTION', ssh)
    output = grant_output(project, capsys)
    assert 'mariam is now an active admin.' in output
    assert 'Controls still opens only from 10.0.0.0/8' in output and expected in output and 'cleared' not in output
    assert stored(path) == (['10.0.0.0/8'], ['Users'])


def test_grant_clears_allowed_networks_only_with_the_flag(installed, tmp_path, capsys):
    project, path = instance(installed, tmp_path, ['10.0.0.0/8'])
    output = grant_output(project, capsys, '--clear-allowlist')
    assert 'Allowed networks set in Controls were cleared: 10.0.0.0/8.' in output
    assert 'still' not in output.replace('routes.py still', '')
    assert stored(path) == (None, ['Users', 'Security'])


def test_grant_reports_and_clears_the_allowlist_of_a_running_instance(secured):
    admin = client(secured)
    assert save(admin, ('setting', 'security.controls_ips', ['10.0.0.0/8']))[0] == 200
    assert admin('GET', '/api/_controls/state')[0] == 404
    assert grant(secured.database.path, 'admin') == ['10.0.0.0/8']
    assert client(secured)('GET', '/api/_controls/state')[0] == 404
    grant(secured.database.path, 'admin', clear_allowlist=True)
    assert client(secured)('GET', '/api/_controls/state')[0] == 200
    assert audit_rows(secured, 'actor', 'target', where="area='Security'")[-1] == ('cli', 'security.controls_ips')

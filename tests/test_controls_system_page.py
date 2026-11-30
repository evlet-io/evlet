"""Controls System page: the read-only runtime, framework migration and backup listing, and the project mode in state."""

import json

from evlet.cli.backup import backup
from evlet.cli.install import install
from evlet.framework import STEPS, upgrade
from support import client
from test_cli_lifecycle import environment_stub, project, runtime  # noqa: F401
from test_controls import add_user, password  # noqa: F401


def test_system_lists_every_framework_step_waiting_then_applied_and_no_backups_outside_an_instance(secured):
    admin = client(secured)
    status, body, _ = admin('GET', '/api/_controls/system')
    assert status == 200
    assert [step['name'] for step in body['migrations']] == [step.name for step in STEPS]
    # The fixture never ran the framework steps: each is listed as waiting.
    assert all(step['applied_at'] is None and step['evlet_version'] is None for step in body['migrations'])
    upgrade(secured.database)
    body = admin('GET', '/api/_controls/system')[1]
    assert all(step['applied_at'] and step['evlet_version'] for step in body['migrations'])
    assert body['python'].count('.') == 2 and body['started'] > 0
    # Built in Python, not installed: no instance folder, so no backups, no shell commands and no project mode.
    assert body['backups'] is None and body['commands'] is None and body['mode'] is None and body['instance'] is None
    assert admin('GET', '/api/_controls/state')[1]['instance']['mode'] is None


def test_the_new_controls_pages_are_served_to_admins_only(secured):
    from evlet.controls import PAGES
    unbuilt = {'error': 'UI assets are not built. Run the frontend production build.'}
    admin = client(secured)
    for page in ('attention', 'settings', 'sites', 'proxy', 'backups', 'system'):
        assert page in PAGES
        status, payload, _ = admin('GET', f'/controls/{page}')
        assert status == 200 or payload == unbuilt, page
        for role in ('editor', 'viewer'):
            assert client(secured, role)('GET', f'/controls/{page}')[0] == 404, (role, page)
    assert admin('GET', '/controls/nowhere')[0] == 404


def test_system_is_404_for_roles_that_do_not_open_controls_and_has_no_write_route(secured):
    for role in ('editor', 'viewer'):
        assert client(secured, role)('GET', '/api/_controls/system')[:2] == (404, {'error': 'Route not found'})
    admin = client(secured)
    # Backups and migrations are shell commands: the browser has no route that runs them.
    for path in ('/api/_controls/system', '/api/_controls/system/backup', '/api/_controls/system/migrate', '/api/_controls/system/restore'):
        assert admin('POST', path, {})[:2] == (404, {'error': 'Route not found'}), path


def test_an_instance_lists_its_backups_newest_first_with_the_restore_command_and_its_project_mode(project):
    install(project, 'acme', app_name='notes', trust=True)
    app = runtime(project)
    try:
        add_user(app, 'admin', 'admin')
        admin = client(app)
        body = admin('GET', '/api/_controls/system')[1]
        assert body['backups'] == [] and body['instance'] == 'acme' and body['mode'] == 'development'
        assert body['commands']['backup'] == 'evlet backup --instance acme'
        assert admin('GET', '/api/_controls/state')[1]['instance']['mode'] == 'development'

        first = backup(project, 'acme')[0]
        second = backup(project, 'acme')[0]
        # Not a backup set: other files in the folder are left out.
        (first.parent / 'notes.sqlite3').write_text('x')
        listed = admin('GET', '/api/_controls/system')[1]['backups']
        assert [row['name'] for row in listed] == [second.name, first.name]
        assert listed[0]['bytes'] >= second.stat().st_size and listed[0]['at'] > 0
        assert listed[0]['restore'] == f'evlet restore instances/acme/data/backups/{second.name} --instance acme'

        record = json.loads((project / 'project.json').read_text())
        (project / 'project.json').write_text(json.dumps(record | {'mode': 'production'}))
        assert admin('GET', '/api/_controls/system')[1]['mode'] == 'production'
        assert admin('GET', '/api/_controls/state')[1]['instance']['mode'] == 'production'
    finally:
        app.database.close()

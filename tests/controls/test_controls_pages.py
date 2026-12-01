"""Controls pages: the audit log, jobs and schedules, routing and the host check, and apps waiting to be migrated."""

import sys
import threading
import types

import pytest

from evlet.cli.install import install
from support import client
from support_controls import DESK, attention, on_host, overrides, runtime, save, stale


def test_the_audit_log_pages_newest_first_with_search_and_area(secured):
    admin = client(secured)
    for index in range(55):
        assert admin('POST', '/api/_controls/roles', {'id': f'team_{index}', 'base': 'viewer'})[0] == 201
    assert save(admin, ('setting', 'security.lockout', 4))[0] == 200
    first = admin('GET', '/api/_controls/audit')[1]
    assert len(first['items']) == 50 and first['items'][0]['area'] == 'Security' and first['areas'] == ['Roles', 'Security']
    ids = [item['id'] for item in first['items']]
    assert ids == sorted(ids, reverse=True)
    rest = admin('GET', f"/api/_controls/audit?before={first['next']}")[1]
    assert len(rest['items']) == 6 and rest['next'] is None and rest['items'][0]['id'] < ids[-1]
    found = admin('GET', '/api/_controls/audit?q=TEAM_5&area=Roles')[1]['items']
    assert sorted(item['target'] for item in found) == ['team_5', 'team_50', 'team_51', 'team_52', 'team_53', 'team_54']
    # Search text is a value: LIKE wildcards match only themselves.
    assert admin('GET', '/api/_controls/audit?q=100%25')[1]['items'] == []
    assert admin('GET', '/api/_controls/audit?area=Security')[1]['items'][0]['target'] == 'security.lockout'
    for query in ('before=x', f'before={2**63}', 'page=2'):
        assert admin('GET', f'/api/_controls/audit?{query}')[0] == 422, query
    assert admin('GET', '/api/_controls/audit?area=' + 'a' * 41)[1]['fields'] == {'area': 'Choose an area from the list.'}


def test_schedules_pause_run_now_and_only_failed_jobs_retry(secured):
    admin, jobs = client(secured), secured.business.jobs
    jobs.schedule('nightly', 'project_progress', {'project_id': 404}, every=3600)
    nightly = lambda body: next(item for item in body['schedules'] if item['name'] == 'nightly')  # noqa: E731
    listed = admin('GET', '/api/_controls/jobs')[1]
    # The framework's own clean-ups are listed too: unsaved changes daily and, with rich text, held images hourly.
    assert [item['name'] for item in listed['schedules']] == ['evlet_image_purge', 'evlet_unsaved_purge', 'nightly']
    assert listed['available'] and nightly(listed) | {'next_run': 0} == {
        'name': 'nightly', 'task': 'project_progress', 'every': 3600, 'expression': None, 'timezone': None, 'next_run': 0,
        'active': True, 'paused': False, 'app': None}

    paused = admin('POST', '/api/_controls/jobs/schedules/nightly', {'active': False})[1]
    assert nightly(paused)['active'] is False and nightly(paused)['paused'] is True
    item = overrides(admin)['setting', 'schedule.nightly.active']
    assert (item['file'], item['value'], item['changed_by']) == (True, False, 'admin')
    # Only the framework clean-ups are due; the paused schedule queues nothing.
    assert jobs.tick(now=2**40) == 2
    with secured.database._connection() as connection:
        assert sorted(row[0] for row in connection.execute('SELECT task FROM evlet_jobs')) == ['evlet_image_purge', 'evlet_unsaved_purge']
    assert admin('POST', '/api/_controls/jobs/schedules/nightly/run', {})[:2] == (409, {'error': 'nightly is paused. Resume it first.'})
    resumed = nightly(admin('POST', '/api/_controls/jobs/schedules/nightly', {'active': True})[1])
    assert resumed['active'] and not resumed['paused']
    assert admin('POST', '/api/_controls/jobs/schedules/missing', {'active': False})[0] == 404
    assert admin('POST', '/api/_controls/jobs/schedules/nightly', {'active': 'no'})[0] == 422

    ran = admin('POST', '/api/_controls/jobs/schedules/nightly/run', {})[1]
    job = ran['jobs'][0]
    assert job['id'] == ran['job'] and job['state'] == 'queued' and job['task'] == 'project_progress'
    assert admin('POST', f"/api/_controls/jobs/{job['id']}/retry", {})[:2] == (409, {'error': 'Only failed jobs can be retried.'})
    assert admin('POST', '/api/_controls/jobs/999999/retry', {})[0] == 409
    with secured.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_jobs SET dedupe='kept-key' WHERE id=?", (job['id'],))
    assert jobs.run_one()
    failed = admin('GET', '/api/_controls/jobs')[1]['jobs'][0]
    assert failed['state'] == 'failed' and failed['error'] == 'NotFoundError'
    state = admin('GET', '/api/_controls/state')[1]
    assert state['jobs'] == {'failed': 1} and any(item['title'] == '1 job failed' for item in state['attention'])
    assert admin('POST', f"/api/_controls/jobs/{job['id']}/retry", {})[1]['jobs'][0]['state'] == 'queued'
    with secured.database._connection() as db:
        assert tuple(db.execute('SELECT dedupe, attempts FROM evlet_jobs WHERE id=?', (job['id'],)).fetchone()) == ('kept-key', 0)
        audit = [tuple(row) for row in db.execute("SELECT target, detail FROM evlet_audit WHERE area='Jobs' ORDER BY id")]
    assert audit == [('nightly', 'Paused'), ('nightly', 'Resumed'), ('nightly', f"Run now · job #{job['id']}"), (f"Job #{job['id']}", 'Retried')]


def test_failed_jobs_are_counted_beyond_the_recent_list(secured):
    with secured.database.transaction() as tx:
        for state in ['failed'] + ['succeeded'] * 120:
            tx.connection.execute("INSERT INTO evlet_jobs(task,payload,state,max_attempts,run_at,created_at) "
                                  "VALUES ('project_progress','{}',?,3,0,0)", (state,))
    assert client(secured)('GET', '/api/_controls/state')[1]['jobs'] == {'failed': 1}


def test_a_pause_of_a_schedule_that_is_gone_is_listed_and_can_be_reset(secured):
    admin = client(secured)
    secured.business.jobs.schedule('weekly', 'project_progress', {'project_id': 1}, every=7 * 86400)
    assert admin('POST', '/api/_controls/jobs/schedules/weekly', {'active': False})[0] == 200
    with secured.database.transaction() as tx:
        tx.connection.execute("DELETE FROM evlet_schedules WHERE name='weekly'")
        tx.connection.execute('UPDATE evlet_config SET version=version+1')
    assert any(item['title'] == 'The pause of weekly no longer applies' for item in attention(admin))
    assert save(admin, ('setting', 'schedule.weekly.active', None))[0] == 200
    assert overrides(admin).get(('setting', 'schedule.weekly.active'), {'value': None})['value'] is None


def test_routing_lists_the_route_table_and_needs_a_primary_host_for_the_proxy(secured):
    admin = client(secured)
    routing = admin('GET', '/api/_controls/routing')[1]
    controls = next(row for row in routing['rows'] if row['path'] == '/controls')
    assert controls['locked'] and controls['serves'] == 'evlet.controls'
    assert routing['planned'] == ['/report', '/dashboard', '/search', '/print']
    message = 'Set a primary host in routes.py or Instance.domain before writing a proxy configuration'
    assert routing['proxy'] is None and routing['proxy_error'] == message
    assert admin('POST', '/api/_controls/routing/check', {})[:2] == (409, {'error': message})


def test_routing_shows_the_proxy_config_and_rate_limits_the_host_check(secured, monkeypatch):
    import evlet.cli
    import evlet.controls_system as system
    report = ('This server has a private address. Pass --ip with its public address.\n'
              '127.0.0.1   127.0.0.1                       points here\n'
              'localhost   -                               no A or AAAA record\n'
              'portal.localhost   -                        no A or AAAA record\n'
              'site.localhost   -                          no A or AAAA record')
    fake = types.SimpleNamespace(caddy=lambda routes, port, name, trusted: f'caddy {port} {name} {trusted}',
                                 nginx=lambda routes, port, name, trusted: 'nginx', check=lambda routes: (report, False))
    monkeypatch.setitem(sys.modules, 'evlet.cli.proxy', fake)
    monkeypatch.setattr(evlet.cli, 'proxy', fake, raising=False)
    monkeypatch.setattr(system, 'certificate', lambda host: {'certificate': 'valid', 'expires': 1800000000})
    admin = client(secured)
    assert admin('GET', '/api/_controls/routing')[1]['proxy'] == {'caddy': 'caddy 8000 <name> ()', 'nginx': 'nginx'}
    checked = admin('POST', '/api/_controls/routing/check', {})[1]
    assert admin('POST', '/api/_controls/routing/check', {})[:2] == (429, {'error': 'Hosts were just checked. Try again in a few seconds.'})
    missing = {'records': '', 'dns': 'no A or AAAA record', 'certificate': None, 'expires': None}
    assert checked == {'ok': False, 'notes': ['This server has a private address. Pass --ip with its public address.'], 'hosts': [
        {'host': '127.0.0.1', 'records': '127.0.0.1', 'dns': 'points here', 'certificate': 'valid', 'expires': 1800000000},
        {'host': 'localhost', **missing}, {'host': 'portal.localhost', **missing}, {'host': 'site.localhost', **missing}]}


def test_routing_lists_sub_hosts_with_their_sign_in(hosts):
    import evlet.cli.proxy
    from evlet.controls_system import System
    assert System.proxy() is evlet.cli.proxy
    routing = on_host(hosts, 'admin', DESK)('GET', '/api/_controls/routing')[1]
    assert routing['hosts'] == [{'host': '127.0.0.1', 'primary': False, 'sub': False, 'realm': 'desk'},
                                {'host': 'localhost', 'primary': False, 'sub': False, 'realm': 'desk'},
                                {'host': 'portal.localhost', 'primary': False, 'sub': True, 'realm': 'portal'},
                                {'host': 'site.localhost', 'primary': False, 'sub': True, 'realm': 'public'}]
    assert {row['realm'] for row in routing['rows'] if row['host'] == 'portal.localhost'} == {'portal'}
    assert routing['proxy'] is None and routing['proxy_error'].startswith('Set a primary host')


def test_routing_writes_the_proxy_config_and_checks_dns_with_evlet_proxy(hosts, monkeypatch):
    import evlet.cli.proxy as proxy
    import evlet.controls_system as system
    from evlet import AppDefinition, Frontend, Host
    from evlet.routing import resolve_routes
    portal = Frontend('portal', kind='static', dist='dist', path='/portal', auth='portal')
    routes = resolve_routes([('shop', AppDefinition(frontends=(portal,)))], None,
                            {'primary': Host('erp.acme.com'), 'hosts': (Host('portal.acme.com', root=portal),)})
    controls = hosts.business.controls
    monkeypatch.setattr(controls, 'routes', routes)
    routing = controls.system.routing()
    assert routing['hosts'] == [{'host': 'erp.acme.com', 'primary': True, 'sub': False, 'realm': 'desk'},
                                {'host': 'portal.acme.com', 'primary': False, 'sub': True, 'realm': 'portal'}]
    assert routing['proxy_error'] is None and routing['proxy'] == {'caddy': proxy.caddy(routes, routes.port, '<name>'),
                                                                   'nginx': proxy.nginx(routes, routes.port, '<name>')}
    # Controls and Docs stay on the primary host: the sub-host block refuses them.
    assert routing['proxy']['caddy'].count('respond @primary_only 404') == 1
    records = {'erp.acme.com': '9.9.9.9', 'portal.acme.com': '1.1.1.1'}
    monkeypatch.setattr(proxy, 'server_addresses', lambda: {'9.9.9.9'})
    monkeypatch.setattr(system, 'bounded', lambda resolve: lambda host, port, **options: [(2, 1, 6, '', (records[host], 0))])
    monkeypatch.setattr(system, 'certificate', lambda host: {'certificate': 'valid', 'expires': 1800000000})
    checked = controls.system.check_hosts(types.SimpleNamespace(id=1))
    # A public record that is not this server's address only warns: it may be a NAT or a CDN in front.
    assert checked == {'ok': True, 'notes': ['portal.acme.com points at 1.1.1.1. If that is not this server, fix its A record. Ports 80 and 443 must be open.'], 'hosts': [
        {'host': 'erp.acme.com', 'records': '9.9.9.9', 'dns': 'points here', 'certificate': 'valid', 'expires': 1800000000},
        {'host': 'portal.acme.com', 'records': '1.1.1.1', 'dns': 'may point here', 'certificate': 'valid', 'expires': 1800000000}]}
    # A private record while this server has a public address is wrong for sure.
    records['portal.acme.com'] = '10.0.0.5'
    controls.system.checked.clear()
    checked = controls.system.check_hosts(types.SimpleNamespace(id=1))
    assert checked['ok'] is False and checked['notes'] == []
    assert checked['hosts'][1] == {'host': 'portal.acme.com', 'records': '10.0.0.5', 'dns': 'points elsewhere', 'certificate': None, 'expires': None}


def test_dns_lookups_in_the_host_check_time_out(monkeypatch):
    import evlet.hosts as hosts
    monkeypatch.setattr(hosts, 'LOOKUP_SECONDS', 0.05)
    release = threading.Event()
    slow = hosts.bounded(lambda host, port, **options: release.wait(5))
    with pytest.raises(OSError):
        slow('example.com', None)
    release.set()


def add_done_field(root):
    """Give the notes app's model a new field and the migration that adds it."""
    package = root / 'apps/notes/notes'
    model_file = package / 'models/__init__.py'
    original = model_file.read_text()
    model_file.write_text(original.replace('Model, Text', 'Model, Text, Boolean')
                          .replace('    class Meta:', '    done = Boolean(default=False)\n\n    class Meta:'))
    frozen = original.split('models = ')[0]
    (package / 'migrations/__init__.py').write_text(
        'from evlet import AddField, Boolean, CreateModel, Migration\n' + frozen + '\nmigrations = (Migration("0001_initial", '
        'CreateModel(NotesItem)), Migration("0002_done", AddField("notesitem", "done", Boolean(default=False))))\n')


def test_apps_show_a_waiting_migration_and_the_shell_command(project):
    from support_controls import add_user
    install(project, 'acme', app_name='notes', trust=True)
    app = runtime(project)
    try:
        add_user(app, 'admin', 'admin')
        admin = client(app)
        notes = admin('GET', '/api/_controls/state')[1]['apps'][0]
        assert notes['id'] == 'notes' and notes['source'] == 'apps/notes' and notes['update'] is None and not notes['restart']
        add_done_field(project)
        state = admin('GET', '/api/_controls/state')[1]
        assert state['apps'][0]['update'] == {'from': '0.1.0', 'to': '0.1.0', 'error': None}
        assert state['instance']['slug'] == 'acme' and state['instance']['managed']
        waiting = next(item for item in state['attention'] if item['page'] == 'apps')
        assert 'waiting to be migrated' in waiting['title'] and 'evlet migrate acme' in waiting['text'] and 'Stop the server' in waiting['text']
        # The browser never migrates: there is no route for it.
        assert admin('POST', '/api/_controls/apps/migrate', {})[:2] == (404, {'error': 'Route not found'})
        install(project, 'acme', trust=True)
        notes = admin('GET', '/api/_controls/state')[1]['apps'][0]
        assert notes['update'] is None and notes['restart']
    finally:
        app.database.close()


def test_a_stale_setting_override_is_listed_with_its_page(secured):
    stale(secured, 'setting', 'security.two_step_roles', ['gone_role'])
    admin = client(secured)
    assert any(item['page'] == 'security' for item in attention(admin) if 'security.two_step_roles' in item['title'])

"""Workspaces: declarations checked when written and at registration, and what each role sees in /api/schema."""

import json

import pytest

from evlet import Application, Database, NavGroup, Registry, Shortcut, Workspace
from support import PASSWORD, client, http
from support_controls import WORKSPACES as W, local_auth, shape, workspace_app, workspaces_of


@pytest.fixture(scope='module')
def app(tmp_path_factory):
    """Read only: the declared Sales and People workspaces."""
    app = workspace_app(tmp_path_factory.mktemp('workspaces'))
    yield app
    app.database.close()


@pytest.fixture(scope='module')
def automatic(tmp_path_factory):
    """Read only: the same app without declared workspaces."""
    app = workspace_app(tmp_path_factory.mktemp('automatic'), ())
    yield app
    app.database.close()


def test_admin_sees_every_declared_item_with_labels_and_list_filters(app):
    found = workspaces_of(client(app))
    assert shape(found) == {
        'sales': {'clients': ['model:client', 'model:client:north_clients', 'model:client:vip_clients'],
                  'deals': ['model:deal', 'model:deal:board', 'model:deal:large_deals', 'api:test.quick_deal'],
                  'reports': ['report:ClientList', 'report:PointTotals', 'url:help']},
        'hr': {'payroll': ['model:payroll']}}
    sales = found[0]
    assert {key: sales[key] for key in ('key', 'label', 'icon', 'app', 'source', 'home')} == {
        'key': 'sales', 'label': 'Sales', 'icon': 'receipt', 'app': 'app', 'source': 'declared', 'home': None}
    clients, deals, reports = sales['groups']
    plain = {'color': None, 'section': None, 'link': False}
    item = {'kind': 'model', 'view': 'list', 'icon': None, 'badge': False}
    assert clients == {'key': 'clients', 'label': 'Clients', 'icon': 'users', **plain, 'items': [
        {'key': 'model:client', 'label': 'Clients', 'model': 'client', 'filters': None, **item},
        {'key': 'model:client:north_clients', 'label': 'North clients', 'model': 'client', 'filters': [['region', 'eq', 'north']], **item},
        {'key': 'model:client:vip_clients', 'label': 'VIP clients', 'model': 'client', 'filters': [['notes', 'icontains', 'vip']], **item}]}
    assert deals['icon'] is None
    assert deals['items'][1] == {'key': 'model:deal:board', 'label': 'Deals', 'model': 'deal', 'filters': None, **item, 'view': 'board'}
    assert deals['items'][3] == {'key': 'api:test.quick_deal', 'kind': 'api', 'label': 'Quick deal', 'api': 'test.quick_deal', 'icon': None}
    assert reports['items'] == [{'key': 'report:ClientList', 'kind': 'report', 'label': 'Client list', 'report': 'ClientList', 'icon': None},
                                {'key': 'report:PointTotals', 'kind': 'report', 'label': 'Point totals', 'report': 'PointTotals', 'icon': None},
                                {'key': 'url:help', 'kind': 'url', 'label': 'Help', 'url': 'https://example.com/help', 'icon': None, 'new_tab': True}]


def test_editor_and_viewer_see_only_what_they_can_open(app):
    # The editor can't read payroll, so People (whose only group holds it) is hidden; the admin-only report is left out.
    assert shape(workspaces_of(client(app, 'editor'))) == {
        'sales': {'clients': ['model:client', 'model:client:north_clients', 'model:client:vip_clients'],
                  'deals': ['model:deal', 'model:deal:board', 'model:deal:large_deals', 'api:test.quick_deal'],
                  'reports': ['report:ClientList', 'url:help']}}
    # The viewer can't filter on notes, read the State the board follows, open the prompt (it needs create on Deal)
    # or run the point report.
    assert shape(workspaces_of(client(app, 'viewer'))) == {
        'sales': {'clients': ['model:client', 'model:client:north_clients'], 'deals': ['model:deal', 'model:deal:large_deals'],
                  'reports': ['report:ClientList', 'url:help']}}


def test_reports_say_when_their_source_is_a_ledger_model_and_ledgers_stay_out_of_the_schema(app):
    admin = client(app)
    schema = admin('GET', '/api/schema')[1]
    reports = {entry['name']: entry for entry in schema['reports']}
    assert {name: entry['source_kind'] for name, entry in reports.items()} == {'ClientList': 'model', 'PointTotals': 'ledger', 'Overview': None}
    assert reports['PointTotals']['model'] is None
    assert {entry['name']: entry['source_kind'] for entry in admin('GET', '/api/_reports')[1]['reports']} == {
        'ClientList': 'model', 'PointTotals': 'ledger', 'Overview': None}
    names = {entry['name'] for entry in schema['models']}
    assert 'pointmove' not in names and 'secret' not in names and {'client', 'deal', 'payroll'} <= names
    assert 'pointmove' not in json.dumps(schema['workspaces'])


def test_an_app_without_workspaces_gets_one_grouped_as_the_sidebar(automatic):
    [found] = workspaces_of(client(automatic))
    assert {key: found[key] for key in ('key', 'label', 'icon', 'app', 'source')} == {
        'key': 'app', 'label': 'Evlet', 'icon': 'layers', 'app': 'app', 'source': 'automatic'}
    # Documents have a State or child rows; Records are the rest; Reports without a group come first.
    assert shape([found]) == {'app': {'documents': ['model:deal'], 'records': ['model:client', 'model:payroll'],
                                      'reports': ['report:PointTotals', 'report:Overview', 'report:ClientList']}}
    assert found['groups'][0] == {'key': 'documents', 'label': 'Documents', 'icon': None, 'color': None, 'section': None, 'link': False,
                                  'items': [{'key': 'model:deal', 'kind': 'model', 'label': 'Deals', 'model': 'deal', 'view': 'list',
                                             'filters': None, 'icon': None, 'badge': False}]}
    # The viewer can't read the deal's State, so, as in the sidebar, the deal is a record for it (it has lines).
    assert shape(workspaces_of(client(automatic, 'viewer'))) == {
        'app': {'documents': ['model:deal'], 'records': ['model:client'], 'reports': ['report:ClientList']}}
    assert shape(workspaces_of(client(automatic, 'editor'))) == {
        'app': {'documents': ['model:deal'], 'records': ['model:client'], 'reports': ['report:Overview', 'report:ClientList']}}


def test_a_group_and_a_workspace_left_empty_are_hidden(tmp_path):
    only_admin = Workspace('Admin desk', groups=(NavGroup('Payroll', items=('payroll',)), NavGroup('Points', items=(Shortcut(report=W.PointTotals),))))
    mixed = Workspace('Mixed', groups=(NavGroup('Payroll', items=('payroll',)), NavGroup('Clients', items=('client',))))
    app = workspace_app(tmp_path, (only_admin, mixed))
    assert shape(workspaces_of(client(app))) == {'admin_desk': {'payroll': ['model:payroll'], 'points': ['report:PointTotals']},
                                                 'mixed': {'payroll': ['model:payroll'], 'clients': ['model:client']}}
    assert shape(workspaces_of(client(app, 'editor'))) == {'mixed': {'clients': ['model:client']}}
    app.database.close()


def registered(tmp_path, *groups, workspaces=None):
    database = Database(tmp_path / 'checks.sqlite3', Registry(*W.MODELS))
    return Application(database, auth=local_auth(database), reports=W.REPORTS, apis=W.APIS,
                       workspaces=workspaces if workspaces is not None else (Workspace('Desk', groups=groups),))


@pytest.mark.parametrize('item, message', [
    ('nothing', "Workspace 'Desk', group 'Main', item 'nothing': unknown model 'nothing'"),
    ('secret', "item 'secret': Secret has no screens"),
    ('pointmove', "item 'pointmove': PointMove has no screens"),
    ('deal_lines', 'holds child rows'),
    (Shortcut('client', view='board'), r"item Shortcut\(model='client', view='board'\): Client has no board"),
    (Shortcut('client', filters={'missing': 1}, label='X'), r"filters missing: Unknown field: missing"),
    (Shortcut('client', filters={'region__gt': 'north'}, label='X'), 'filters region__gt: Select fields do not take gt'),
    (Shortcut('client', filters={'region': 'east'}, label='X'), 'filters region'),
    (Shortcut('deal', filters={'client__title': 'Acme'}, label='X'), 'name fields of Deal itself'),
    (Shortcut('client', filters=[['title', 'like', 'x']], label='X'), 'Unknown operator: like'),
    (Shortcut(report='Missing'), "unknown report 'Missing'"),
    (Shortcut(api='missing', label='X'), "unknown endpoint 'missing'"),
    (Shortcut(api='test.quick_deal'), 'needs a label'),
])
def test_items_are_checked_against_the_application(tmp_path, item, message):
    with pytest.raises(ValueError, match=message):
        registered(tmp_path, NavGroup('Main', items=(item,)))


def test_duplicate_keys_are_refused_and_a_workspace_listed_twice_counts_once(tmp_path):
    with pytest.raises(ValueError, match=r"item 'client': the key 'model:client' is used by 'client'"):
        registered(tmp_path, NavGroup('A', items=('client',)), NavGroup('B', items=('client',)))
    with pytest.raises(ValueError, match=r"item Shortcut\(model=Client, filters=\{'region': 'north'\}, label='North'\): "
                                         r"the key 'model:client:north' is used by Shortcut\(model='client', label='North'\)"):
        registered(tmp_path, NavGroup('A', items=(Shortcut('client', label='North'), Shortcut(W.Client, filters={'region': 'north'}, label='North'))))
    with pytest.raises(ValueError, match=r"Workspace 'Sales again' in Application\(workspaces=\.\.\.\): the key 'sales' is taken by "
                                         r"workspace 'Sales' in Application\(workspaces=\.\.\.\)"):
        registered(tmp_path, workspaces=(W.SALES, Workspace('Sales again', key='sales', groups=(NavGroup('A', items=('client',)),))))
    plans = registered(tmp_path, workspaces=(W.SALES, W.PEOPLE, W.SALES)).business.workspaces.plans
    assert [plan['key'] for plan in plans] == ['sales', 'hr']
    with pytest.raises(ValueError, match='workspaces takes Workspace definitions'):
        registered(tmp_path, workspaces=(NavGroup('A', items=('client',)),))
    with pytest.raises(ValueError, match='Pass workspaces as a list or tuple'):
        registered(tmp_path, workspaces=W.SALES)
    with pytest.raises(ValueError, match='workspaces'):
        Application(Database(tmp_path / 'plain.sqlite3', Registry(W.Client)), workspaces=(W.PEOPLE,))


@pytest.mark.parametrize('url', ['javascript:alert(1)', 'JavaScript:alert(1)', 'data:text/html,hi', 'vbscript:x', 'mailto:a@b.c',
                                 '//evil.example', 'reports', 'ftp://example.com', 'https://', '/a b', '/a\\b', 'http:/x', '', 7])
def test_urls_are_app_paths_or_http_addresses(url):
    with pytest.raises(ValueError, match=r"Workspace 'Desk', group 'Links', item Shortcut\(.*a URL is an app path"):
        Workspace('Desk', groups=(NavGroup('Links', items=(Shortcut(url=url, label='Link'),)),))


def test_good_urls_are_kept():
    for url in ('/reports', '/app/client?f=[]', 'https://example.com/a?b=c', 'HTTP://example.com'):
        Workspace('Desk', groups=(NavGroup('Links', items=(Shortcut(url=url, label='Link'),)),))


def group(*items, **options):
    return (NavGroup('A', items=items or ('client',), **options),)


@pytest.mark.parametrize('build_workspace, message', [
    (lambda: Workspace('', groups=group()), r"Workspace '': label must be text of 1 to 80 characters"),
    (lambda: Workspace('  ', groups=group()), 'label must be text'),
    (lambda: Workspace('x' * 81, groups=group()), 'label must be text'),
    (lambda: Workspace('Desk', groups=(NavGroup('', items=('client',)),)), r"Workspace 'Desk', group '': label must be text"),
    (lambda: Workspace('Desk', groups=group(Shortcut('client', label=''))), r"item Shortcut\(model='client', label=''\): label must be text"),
    (lambda: Workspace('Desk', key='Bad Key', groups=group()), "key must be 1 to 64 lowercase letters.*not 'Bad Key'"),
    (lambda: Workspace('مبيعات', groups=group()), 'so give it key='),
    (lambda: Workspace('Desk', icon='Bad Icon', groups=group()), 'icon is an icon name'),
    (lambda: Workspace('Desk', groups=group(icon='x y')), r"group 'A': icon is an icon name"),
    (lambda: Workspace('Desk'), 'groups takes one or more NavSection or NavGroup'),
    (lambda: Workspace('Desk', groups=('client',)), "groups takes NavSection and NavGroup, not 'client'"),
    (lambda: Workspace('Desk', groups=(NavGroup('A'),)), r"group 'A': items takes one or more"),
    (lambda: Workspace('Desk', groups=(NavGroup('A', items=('client',)), NavGroup('a', items=('deal',)))), "two groups share the key 'a'"),
    (lambda: Workspace('Desk', groups=group(W.Client)), 'item Client: an item is a model name or a Shortcut'),
    (lambda: Workspace('Desk', groups=group(Shortcut())), 'name exactly one of model, report, api or url'),
    (lambda: Workspace('Desk', groups=group(Shortcut('client', report='x'))), 'name exactly one'),
    (lambda: Workspace('Desk', groups=group(Shortcut('client', view='table'))), "view is \"list\" or \"board\", not 'table'"),
    (lambda: Workspace('Desk', groups=group(Shortcut(report='x', view='list'))), 'view and filters go with a model'),
    (lambda: Workspace('Desk', groups=group(Shortcut('client', filters={'region': 'north'}))), 'a shortcut with filters needs a label'),
    (lambda: Workspace('Desk', groups=group(Shortcut('client', filters={}, label='X'))), 'filters is a filter object'),
    (lambda: Workspace('Desk', groups=group(Shortcut('client', filters='region', label='X'))), 'filters is a filter object'),
    (lambda: Workspace('Desk', groups=group(Shortcut('client', filters={'region': object()}, label='X'))), 'filter values are JSON values'),
    (lambda: Workspace('Desk', groups=group(Shortcut(url='/x'))), 'a URL shortcut needs a label'),
    (lambda: Workspace('Desk', groups=group(Shortcut(model=7))), 'model takes a name or the class'),
])
def test_declarations_are_checked_when_written(build_workspace, message):
    with pytest.raises(ValueError, match=message):
        build_workspace()


DESK_PY = "from evlet import NavGroup, Workspace\n\nDESK = Workspace('Desk', groups=(NavGroup('Notes', items=('{model}',)),))\n"


def installed(project, apps):
    """Install the apps in one instance and return its workspaces as an admin sees them."""
    from evlet.cli.instance import create_instance
    from evlet.cli.install import install
    from evlet.instances import load_runtime
    create_instance(project, 'acme')
    install(project, 'acme', app_names=tuple(apps), trust=True)
    app = load_runtime(project, 'acme', development=True)
    app.initialize()
    assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    try:
        return workspaces_of(client(app))
    finally:
        app.database.close()


def legacy_app(project, name, listed, extra=''):
    """A legacy app whose hooks.py imports its own workspaces.py and passes AppDefinition(workspaces=listed)."""
    from evlet.cli.app import create_app
    package = create_app(project, name, legacy=True) / name
    (package / 'workspaces.py').write_text(DESK_PY.format(model=name + 'item') + extra)
    hooks = (package / 'hooks.py').read_text().replace('from evlet import AppDefinition', 'from evlet import AppDefinition\nfrom .workspaces import DESK')
    (package / 'hooks.py').write_text(hooks.replace('migrations=migrations)', f'migrations=migrations, workspaces={listed})'))


def sources(found):
    return [(item['key'], item['app'], item['source']) for item in found]


def test_flat_apps_declare_workspaces_in_workspaces_py(empty_project):
    from evlet.cli.app import create_app
    notes = create_app(empty_project, 'notes')
    (notes / 'workspaces.py').write_text(
        'from evlet import NavGroup, Shortcut, Workspace\nfrom .models.item import NotesItem\n\n'
        "SECOND = Workspace('Writing', icon='pencil', groups=(NavGroup('Notes', items=('notesitem',)),))\n"
        "FIRST = Workspace('Reading', groups=(NavGroup('Library', items=(Shortcut(NotesItem, label='All notes'), Shortcut(url='/docs', label='Docs'))),))\n"
        'FIRST_AGAIN = FIRST\n')
    # A workspace imported from another app still belongs to the app that declares it.
    (create_app(empty_project, 'tasks') / 'workspaces.py').write_text('from notes.workspaces import SECOND\n')
    found = installed(empty_project, ['notes', 'tasks'])
    # The notes app's workspaces in the order they are defined, then the tasks app's automatic one.
    assert sources(found) == [('writing', 'notes', 'declared'), ('reading', 'notes', 'declared'), ('tasks', 'tasks', 'automatic')]
    assert shape(found)['reading'] == {'library': ['model:notesitem:all_notes', 'url:docs']}
    # The automatic workspace holds only its own app's models.
    assert shape(found)['tasks'] == {'records': ['model:tasksitem']} and found[2]['label'] == 'Tasks'


def test_a_legacy_apps_appdefinition_list_is_its_only_source_of_workspaces(empty_project):
    # workspaces.py also defines a workspace hooks.py does not list: the list wins, and a workspace listed twice counts once.
    legacy_app(empty_project, 'notes', '(DESK, DESK)', extra="UNLISTED = Workspace('Unlisted', groups=(NavGroup('A', items=('notesitem',)),))\n")
    assert sources(installed(empty_project, ['notes'])) == [('desk', 'notes', 'declared')]


def test_two_workspaces_with_one_key_name_both_sources(empty_project):
    from evlet.cli.app import create_app
    (create_app(empty_project, 'notes') / 'workspaces.py').write_text(DESK_PY.format(model='notesitem'))
    legacy_app(empty_project, 'tasks', '(DESK,)')
    with pytest.raises(ValueError, match=r"Workspace 'Desk' in app tasks \(AppDefinition\): the key 'desk' is taken by "
                                         r"workspace 'Desk' in app notes \(notes/workspaces.py\)"):
        installed(empty_project, ['notes', 'tasks'])

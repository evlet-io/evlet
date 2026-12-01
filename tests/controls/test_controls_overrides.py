"""Permission and setting overrides: stricter-only checks, atomic saves, fail-closed stale values, resets and roles."""

import json

import pytest

from evlet import Application, AppDefinition, Database, Policy, Rule, qb
from evlet.auth import User
from evlet.permissions import default_rule
from examples.playground.app import create_app
from examples.playground.models import Customer, Project, registry
from support import PASSWORD, client
from support_controls import (DESK, add_user, attention, audit_rows, local_auth, on_host, overrides, save, stale,
                              user_id, version)

READ = {'ops': ['read'], 'read': None, 'write': None, 'scope': None}
NOTHING = {'ops': [], 'read': None, 'write': None, 'scope': None}


@pytest.fixture(scope='module')
def strict(tmp_path_factory):
    """An app whose clerk role has field lists and a row scope from the app file; only refused saves run on it."""
    database = Database(tmp_path_factory.mktemp('strict') / 'strict.sqlite3', registry)
    rules = {('clerk', Customer): Rule(('read', 'update'), read_fields=('customer_name', 'email'), write_fields=('email',)),
             ('clerk', Project): Rule(('read',), scope=lambda user: {'customer': user.id})}
    roles = {'admin': 'admin', 'editor': 'editor', 'viewer': 'viewer', 'clerk': 'editor'}
    app = Application(database, auth=local_auth(database), policy=Policy(registry, rules=rules, roles=roles))
    app.initialize()
    add_user(app, 'admin', 'admin')
    yield app, client(app)
    database.close()


@pytest.mark.parametrize('kind, key, value, message', [
    ('perm', 'viewer|Customer', {**READ, 'ops': ['read', 'create']}, 'can only take access away'),
    ('perm', 'clerk|Customer', {**READ, 'read': ['customer_name', 'email', 'notes']}, 'can only hide more'),
    ('perm', 'clerk|Customer', {**READ, 'ops': ['read', 'update'], 'read': ['customer_name'], 'write': ['customer_name']}, 'can only allow fewer'),
    ('perm', 'clerk|Project', READ, 'comes from the app'),
    ('perm', 'admin|Customer', NOTHING, 'Admin always has full access. Its rules cannot be changed.'),
    ('perm', 'editor|Customer', {**READ, 'ops': ['create']}, 'need read access'),
    ('perm', 'editor|Customer', {**READ, 'write': ['customer_name']}, 'need create or update'),
    ('perm', 'editor|Customer', {**NOTHING, 'scope': 'owner'}, 'must be empty'),
    ('perm', 'editor|Customer', {**READ, 'ops': ['read', 'update'], 'read': ['customer_name'], 'write': ['email']}, 'must also be readable'),
    ('perm', 'editor|Customer', {**READ, 'read': []}, 'at least one readable field'),
    ('perm', 'editor|Customer', {**READ, 'scope': 'owner'}, 'not available for Customer'),
    ('perm', 'nobody|Customer', READ, 'Choose an existing role and model.'),
    ('setting', 'security.password_min', 0, 'from 1 to 64'),
    ('setting', 'security.password_min', 65, 'from 1 to 64'),
    ('setting', 'security.two_step', 'yes', 'on or off'),
    ('setting', 'security.session_hours', 13, 'can only go down'),
    ('setting', 'security.lockout', 6, 'can only go down'),
    ('setting', 'security.lockout', 2, 'to 3'),
    ('setting', 'security.two_step_roles', ['nobody'], 'Choose existing roles'),
    ('setting', 'security.controls_ips', ['example.com'], "isn't an IP address or range"),
    ('workspace', 'sales', {'label': 'X'}, 'Choose a known kind of change.'),
])
def test_overrides_can_only_make_access_stricter(strict, kind, key, value, message):
    _, admin = strict
    status, payload, _ = save(admin, (kind, key, value))
    assert status == 422 and message in payload['fields']['changes.0'], payload


@pytest.mark.parametrize('change', [
    {'kind': [], 'key': 'x', 'value': None}, {'kind': {}, 'key': 'x', 'value': None}, {'kind': 'perm', 'key': 5, 'value': None},
    {'kind': 'perm', 'key': 'editor|Customer', 'value': {**READ, 'scope': []}},
    {'kind': 'perm', 'key': 'editor|Customer', 'value': {**READ, 'scope': {}}},
    {'kind': 'perm', 'key': 'editor|Customer', 'value': {**READ, 'ops': [['read']]}},
    {'kind': 'perm', 'key': 'editor|Customer', 'value': {**READ, 'read': [['customer_name']]}},
    {'kind': 'setting', 'key': 'security.controls_ips', 'value': [['1.2.3.4']]},
    {'kind': 'unknown', 'key': 'x', 'value': None}, {'kind': 'custom', 'key': 'Customer', 'value': None},
])
def test_malformed_items_are_refused_not_crashing(strict, change):
    _, admin = strict
    status, payload, _ = admin('POST', '/api/_controls/overrides', {'changes': [change]})
    assert status == 422 and 'changes.0' in payload['fields'], payload


def test_a_save_is_atomic_and_reports_each_invalid_item(secured):
    admin = client(secured)
    before = version(secured)
    status, payload, _ = save(admin, ('perm', 'editor|Customer', READ), ('setting', 'security.password_min', 65),
                              ('perm', 'admin|Customer', NOTHING))
    assert status == 422 and set(payload['fields']) == {'changes.1', 'changes.2'}
    assert version(secured) == before
    assert all(item['value'] is None for item in overrides(admin).values())
    assert client(secured, 'editor')('POST', '/api/customer', {'customer_name': 'Still allowed'})[0] == 201


def test_saved_overrides_apply_are_audited_and_an_equal_value_is_not_stored(secured):
    admin, editor = client(secured), client(secured, 'editor')
    assert save(admin, ('perm', 'editor|Customer', {**READ, 'read': ['customer_name']}),
                ('setting', 'security.password_min', 20), ('setting', 'security.lockout', 5))[0] == 200
    items = overrides(admin)
    perm = items['perm', 'editor|Customer']
    assert perm['value']['read'] == ['customer_name'] and perm['changed_by'] == 'admin'
    assert items['setting', 'security.lockout']['value'] is None and items['setting', 'security.password_min']['value'] == 20
    assert editor('POST', '/api/customer', {'customer_name': 'Blocked'})[0] == 403
    assert admin('POST', '/api/customer', {'customer_name': 'Visible'})[0] == 201
    assert set(editor('GET', '/api/customer')[1]['items'][0]) == {'id', 'customer_name'}
    status, payload, _ = admin('POST', '/api/_controls/users', {'username': 'short', 'password': 'x' * 19, 'role': 'viewer'})
    assert status == 422 and payload['fields']['password'] == 'Use between 20 and 128 characters'
    assert save(admin, ('perm', 'editor|Customer', None))[0] == 200
    assert editor('POST', '/api/customer', {'customer_name': 'Allowed again'})[0] == 201
    assert audit_rows(secured, 'actor', 'area', 'target', 'detail')[-1] == ('admin', 'Permissions', 'editor · Customer', 'Reset to the file value')
    events = admin('GET', '/api/_events?cursor=0')[1]['items']
    assert {'type': 'config.changed', 'version': version(secured)} in events


def test_a_second_application_on_the_same_database_picks_up_the_new_policy(secured):
    other = create_app()
    other.database.initialize()
    other.business.initialize()
    editor = client(other, 'editor')
    assert editor('POST', '/api/customer', {'customer_name': 'Before'})[0] == 201
    assert save(client(secured), ('perm', 'editor|Customer', READ))[0] == 200
    assert editor('POST', '/api/customer', {'customer_name': 'After'})[0] == 403
    assert other.business.controls.version == version(secured)
    other.database.close()


def test_a_custom_role_falls_back_to_its_base_and_takes_its_own_overrides(secured):
    admin = client(secured)
    assert admin('POST', '/api/_controls/roles', {'id': 'clerk', 'base': 'viewer'})[0] == 201
    assert admin('POST', '/api/_controls/roles', {'id': 'sales', 'base': 'editor'})[0] == 201
    add_user(secured, 'clerkuser', 'clerk')
    add_user(secured, 'salesuser', 'sales')
    clerk, sales = client(secured, 'clerkuser'), client(secured, 'salesuser')
    assert clerk('GET', '/api/customer')[0] == 200 and clerk('POST', '/api/customer', {'customer_name': 'No'})[0] == 403
    assert sales('POST', '/api/customer', {'customer_name': 'Yes'})[0] == 201
    assert save(admin, ('perm', 'sales|Customer', READ))[0] == 200
    assert sales('POST', '/api/customer', {'customer_name': 'Not now'})[0] == 403
    assert client(secured, 'editor')('POST', '/api/customer', {'customer_name': 'Editor still can'})[0] == 201
    for role_id, message in (('Sales', 'Use 2 to 31'), ('controls', 'That name is taken'), ('sales', 'That name is taken'),
                             ('portal', 'That name is taken'), ('public', 'That name is taken')):
        status, payload, _ = admin('POST', '/api/_controls/roles', {'id': role_id, 'base': 'editor'})
        assert status == 422 and message in payload['fields']['id'], (role_id, payload)
    with pytest.raises(ValueError):
        AppDefinition(roles={'portal': 'viewer'})


def test_a_role_on_an_unknown_base_gets_nothing_by_default():
    assert Policy(registry).rule(User(9, 'x', 'guest'), Customer).operations == ()
    assert default_rule('portal').operations == ()
    assert default_rule('editor').operations == ('read', 'create', 'update', 'delete')


def test_an_app_rule_for_a_custom_role_applies_and_keeps_the_role(tmp_path):
    database = Database(tmp_path / 'app-rule.sqlite3', registry)
    roles = {'admin': 'admin', 'editor': 'editor', 'viewer': 'viewer', 'sales': 'editor'}
    app = Application(database, auth=local_auth(database), policy=Policy(registry, rules={('sales', Customer): Rule(('read',))}, roles=roles))
    app.initialize()
    add_user(app, 'admin', 'admin')
    add_user(app, 'salesuser', 'sales')
    sales, admin = client(app, 'salesuser'), client(app)
    assert sales('POST', '/api/customer', {'customer_name': 'Refused'})[0] == 403
    assert sales('POST', '/api/project', {'title': 'From editor'})[0] == 201
    assert next(role for role in admin('GET', '/api/_controls/roles')[1]['items'] if role['id'] == 'sales')['base'] == 'editor'
    status, payload, _ = admin('DELETE', '/api/_controls/roles/sales')
    assert status == 409 and 'declares this role' in payload['error']
    database.close()


def test_deleting_a_role_still_assigned_is_refused_and_removes_its_overrides(secured):
    admin = client(secured)
    assert admin('POST', '/api/_controls/roles', {'id': 'sales', 'base': 'editor'})[0] == 201
    add_user(secured, 'salesuser', 'sales')
    assert save(admin, ('perm', 'sales|Customer', READ), ('setting', 'security.two_step_roles', ['admin', 'sales']))[0] == 200
    assert admin('DELETE', '/api/_controls/roles/sales')[:2] == (409, {'error': '1 user has the sales role. Move them to another role first.'})
    assert admin('DELETE', '/api/_controls/roles/editor')[:2] == (409, {'error': 'Framework roles cannot be deleted.'})
    assert admin('PATCH', f"/api/_controls/users/{user_id(admin, 'salesuser')}", {'role': 'viewer'})[0] == 204
    assert admin('DELETE', '/api/_controls/roles/sales')[0] == 200
    with secured.database._connection() as db:
        assert db.execute('SELECT count(*) FROM evlet_overrides').fetchone()[0] == 0


def test_an_override_that_no_longer_validates_fails_closed_and_is_reported(secured):
    admin, editor = client(secured), client(secured, 'editor')
    assert save(admin, ('perm', 'editor|Customer', NOTHING), ('setting', 'security.lockout', 4), ('setting', 'security.password_min', 30))[0] == 200
    stale(secured, 'perm', 'editor|Customer', {**READ, 'read': ['gone']})
    stale(secured, 'setting', 'security.lockout', 99)
    stale(secured, 'setting', 'security.password_min', 'long')
    assert editor('GET', '/api/customer')[0] == 403 and editor('POST', '/api/customer', {'customer_name': 'x'})[0] == 403
    assert editor('GET', '/api/project')[0] == 200
    assert (secured.business.auth.lockout, secured.business.auth.password_min) == (5, 64)
    assert {item['title'] for item in attention(admin)} >= {'No access for editor on Customer until this is fixed',
                                                            'security.lockout uses its strictest value until this is fixed'}


def test_a_policy_that_cannot_be_built_denies_everyone_but_admin(secured, monkeypatch):
    from evlet import controls
    admin, editor = client(secured), client(secured, 'editor')
    real = controls.Policy

    def policy(*args, **kwargs):
        if kwargs.get('overrides') and not all(rule == Rule(()) for rule in kwargs['overrides'].values()):
            raise ValueError('Broken rule')
        return real(*args, **kwargs)
    monkeypatch.setattr(controls, 'Policy', policy)
    assert save(admin, ('perm', 'viewer|Customer', {**READ, 'read': ['customer_name']}))[0] == 200
    assert editor('GET', '/api/project')[0] == 403
    assert admin('GET', '/api/project')[0] == 200
    assert any(item['title'] == 'Every role but admin is denied' for item in attention(admin))


RETIRED = [
    ('field', 'RetiredModel.retired_field', {'label': 'Old label'}),
    ('layout', 'RetiredModel', [{'title': 'Old section', 'fields': []}]),
    ('list', 'RetiredModel', {'columns': ['old'], 'page_size': 25, 'sort': '-id'}),
    ('naming', 'RetiredModel', [{'id': 'old', 'format': 'OLD-{####}', 'when': ''}]),
    ('perm', 'retired_role|Customer', READ),
    ('perm', 'editor|RetiredModel', NOTHING),
    ('setting', 'retired.setting', True),
    ('state', 'RetiredModel.old', {'label': 'Old state'}),
    ('rule', 'RetiredModel.old', {'label': 'Old rule'}),
]


def seed(app, changes):
    with app.database.transaction() as tx:
        for kind, key, value in changes:
            tx.connection.run(qb.insert('evlet_overrides', kind=kind, key=key, value=json.dumps(value), changed_at=1))
    app.business.controls.refresh(force=True)


def test_overrides_of_removed_targets_are_listed_and_reset_together(secured):
    seed(secured, RETIRED)
    admin = client(secured)
    initial = admin('GET', '/api/_controls/overrides')[1]
    keys = {(kind, key) for kind, key, _ in RETIRED}
    assert keys <= {(row['kind'], row['key']) for row in initial['items']} and initial['problems']
    status, result, _ = save(admin, *((kind, key, None) for kind, key in keys))
    assert status == 200 and result['saved'] == len(keys), result
    current = admin('GET', '/api/_controls/overrides')[1]
    assert current['version'] > initial['version'] and not current['problems']
    assert keys.isdisjoint((row['kind'], row['key']) for row in current['items'])
    with secured.database._connection() as connection:
        rows = connection.run(qb.select('evlet_audit', 'actor', 'before', 'after').where(detail='Reset to the file value')).all()
    assert len(rows) == len(keys) and all(row['actor'] == 'admin' and row['before'] is not None and row['after'] is None for row in rows)


def test_a_removed_target_can_only_be_reset_and_never_in_a_partial_batch(secured):
    seed(secured, [('field', 'RetiredModel.old', {'hidden': True})])
    admin = client(secured)
    for changes in ([('field', 'RetiredModel.old', None), ('field', 'RetiredModel.other', {'hidden': True})],
                    [('field', 'RetiredModel.other', None)], [('unknown', 'RetiredModel.old', None)]):
        assert save(admin, *changes)[0] == 422, changes
    assert overrides(admin)['field', 'RetiredModel.old']['value'] == {'hidden': True}
    assert save(client(secured, 'viewer'), ('field', 'RetiredModel.old', None))[0] == 404


def test_the_own_customer_scope_uses_the_links_the_session_preloads(hosts):
    admin = on_host(hosts, 'admin', DESK)
    add_user(hosts, 'rep', 'editor')
    ids = [admin('POST', '/api/customer', {'customer_name': name, 'email': f'{name}@example.com'})[1]['id'] for name in ('Mine', 'Theirs')]
    for customer_id in ids:
        assert admin('POST', '/api/project', {'title': f'Project {customer_id}', 'customer': customer_id})[0] == 201
    rep = on_host(hosts, 'rep', DESK)
    assert len(rep('GET', '/api/project')[1]['items']) == 2
    value = {'ops': ['read', 'create', 'update', 'delete'], 'read': None, 'write': None, 'scope': 'own_customer'}
    assert save(admin, ('perm', 'editor|Project', value), ('perm', 'editor|Customer', value))[0] == 200
    assert rep('GET', '/api/project')[1]['items'] == [] and rep('GET', '/api/customer')[1]['items'] == []
    hosts.business.auth.link_user(user_id(admin, 'rep'), Customer, ids[0])
    assert [row['customer'] for row in rep('GET', '/api/project')[1]['items']] == [ids[0]]
    assert [row['id'] for row in rep('GET', '/api/customer')[1]['items']] == [ids[0]]
    assert overrides(admin)['perm', 'editor|Project']['value']['scope'] == 'own_customer'


def test_a_changed_password_meets_the_controls_minimum(secured):
    admin = client(secured)
    assert save(admin, ('setting', 'security.password_min', 40))[0] == 200
    status, payload, _ = admin('PATCH', f"/api/_controls/users/{user_id(admin, 'editor')}", {'password': PASSWORD})
    assert status == 422 and 'Use between 40 and 128 characters' in payload['fields']['password']

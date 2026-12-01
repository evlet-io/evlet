"""Who opens Controls: roles, sub-hosts, API keys, allowed networks, trusted proxies and two-step sign-in."""

import pytest

from evlet import Application, ControlsAccess, Database
from evlet.auth import User
from evlet.controls import ADMIN_ONLY, TWO_STEP
from evlet.routing import resolve_routes
from examples.playground.models import Customer, Project, registry
from support import PASSWORD, client, http
from support_controls import DESK, PORTAL, add_user, local_auth, on_host, save, user_id

NOT_FOUND = (404, {'error': 'Route not found'})
# Every Controls API route; each one checks access before it reads its body or path.
ENDPOINTS = (
    ('GET', '/api/_controls'), ('GET', '/api/_controls/state'), ('GET', '/api/_controls/missing'),
    ('GET', '/api/_controls/overrides'), ('POST', '/api/_controls/overrides'), ('GET', '/api/_controls/overrides/export'),
    ('GET', '/api/_controls/users'), ('POST', '/api/_controls/users'), ('PATCH', '/api/_controls/users/1'),
    ('GET', '/api/_controls/roles'), ('POST', '/api/_controls/roles'), ('PATCH', '/api/_controls/roles/editor'),
    ('DELETE', '/api/_controls/roles/editor'),
    ('POST', '/api/_controls/fields/Customer'), ('DELETE', '/api/_controls/fields/Customer/x_code'),
    ('GET', '/api/_controls/naming/Invoice/counters'), ('POST', '/api/_controls/naming/Invoice/counters'),
    ('POST', '/api/_controls/naming/Invoice/try'), ('GET', '/api/_controls/periods'), ('POST', '/api/_controls/periods'),
    ('GET', '/api/_controls/audit'), ('GET', '/api/_controls/routing'), ('POST', '/api/_controls/routing/check'),
    ('GET', '/api/_controls/routing/hosts'), ('GET', '/api/_controls/jobs'), ('POST', '/api/_controls/jobs/schedules/nightly'),
    ('POST', '/api/_controls/jobs/schedules/nightly/run'), ('POST', '/api/_controls/jobs/1/retry'),
    ('GET', '/api/_controls/unsaved'), ('POST', '/api/_controls/unsaved/clear'),
    ('GET', '/api/_controls/connectors'), ('GET', '/api/_controls/connectors/openai'),
    ('GET', '/api/_controls/mcp'), ('POST', '/api/_controls/mcp/reach'), ('DELETE', '/api/_controls/mcp/1'),
    ('GET', '/api/_controls/tools'), ('GET', '/api/_controls/eva'), ('GET', '/api/_controls/eva/usage'),
    ('GET', '/api/_controls/keys'), ('POST', '/api/_controls/keys'), ('DELETE', '/api/_controls/keys/1'),
    ('GET', '/api/_controls/workspaces'), ('PUT', '/api/_controls/workspaces/sales'), ('DELETE', '/api/_controls/workspaces/sales'),
)
PAGES = ('/controls', '/controls/users', '/controls/apps', '/controls/routing', '/controls/jobs', '/controls/overrides',
         '/controls/audit')


def test_roles_without_controls_get_404_on_every_page_and_endpoint(secured):
    for role in ('editor', 'viewer'):
        call = client(secured, role)
        for path in PAGES:
            assert call('GET', path)[0] == 404, (role, path)
        for method, path in ENDPOINTS:
            assert call(method, path, {})[:2] == NOT_FOUND, (role, method, path)
    admin = client(secured)
    for path in PAGES:
        status, _, headers = admin('GET', path)
        assert status == 200 and headers[b'content-type'].startswith(b'text/html'), path
    assert admin('GET', '/api/_controls/state')[0] == 200
    assert admin('GET', '/controls/nothing')[0] == 404
    status, _, headers = http(secured, 'GET', '/controls/users')
    assert status == 302 and headers[b'location'] == b'/login?next=/controls/users'
    assert http(secured, 'GET', '/api/_controls/state')[0] == 401
    status, _, headers = http(secured, 'GET', '/settings/accounts')
    assert status == 301 and headers[b'location'] == b'/controls/users'


def test_api_keys_never_open_controls(secured):
    admin = client(secured)
    status, made, _ = admin('POST', '/api/_controls/keys', {'user': 'admin', 'name': 'Script', 'scope': {'access': 'write', 'models': None}})
    assert status == 201, made
    bearer = {b'authorization': f"Bearer {made['token']}".encode(), b'x-evlet-request': b''}
    assert http(secured, 'GET', '/api/schema', headers=bearer)[0] == 200
    assert http(secured, 'GET', '/api/_controls/state', headers=bearer)[:2] == NOT_FOUND


def test_a_role_that_opens_controls_gets_in_and_admin_cannot_be_locked_out(secured):
    admin = client(secured)
    assert admin('POST', '/api/_controls/roles', {'id': 'ops', 'base': 'editor', 'description': 'Runs the instance'})[0] == 201
    add_user(secured, 'opsuser', 'ops')
    assert client(secured, 'opsuser')('GET', '/api/_controls/state')[:2] == NOT_FOUND
    assert admin('PATCH', '/api/_controls/roles/ops', {'opens_controls': True})[0] == 200
    state = client(secured, 'opsuser')('GET', '/api/_controls/state')[1]
    assert state['me']['role'] == 'ops' and next(role for role in state['roles'] if role['id'] == 'ops')['opens_controls']
    status, payload, _ = admin('PATCH', '/api/_controls/roles/admin', {'opens_controls': False})
    assert status == 422 and 'Admin always opens Controls' in payload['fields']['opens_controls']


def test_only_admins_manage_admins_roles_and_who_opens_controls(secured):
    admin = client(secured)
    assert admin('POST', '/api/_controls/roles', {'id': 'ops', 'base': 'viewer'})[0] == 201
    assert admin('PATCH', '/api/_controls/roles/ops', {'opens_controls': True})[0] == 200
    add_user(secured, 'opsuser', 'ops')
    ops = client(secured, 'opsuser')
    me, root, editor = user_id(admin, 'opsuser'), user_id(admin, 'admin'), user_id(admin, 'editor')
    refused = (403, {'error': ADMIN_ONLY})
    for method, path, body in (
            ('PATCH', f'/api/_controls/users/{me}', {'role': 'admin'}),
            ('PATCH', f'/api/_controls/users/{root}', {'password': 'z' * 30}),
            ('PATCH', f'/api/_controls/users/{root}', {'sessions': 'end'}),
            ('POST', '/api/_controls/users', {'username': 'backdoor', 'password': PASSWORD, 'role': 'admin'}),
            ('POST', '/api/auth/users', {'username': 'backdoor', 'password': PASSWORD, 'role': 'admin'}),
            ('PATCH', '/api/_controls/roles/editor', {'opens_controls': True}),
            ('PATCH', '/api/_controls/roles/ops', {'opens_controls': False}),
            ('PATCH', '/api/_controls/roles/editor', {'description': 'Mine'}),
            ('POST', '/api/_controls/roles', {'id': 'more', 'base': 'editor'}),
            ('DELETE', '/api/_controls/roles/ops', None)):
        assert ops(method, path, body)[:2] == refused, (method, path, body)
    with secured.database._connection() as db:
        assert db.execute("SELECT role FROM evlet_users WHERE username='opsuser'").fetchone()[0] == 'ops'
        assert not db.execute("SELECT 1 FROM evlet_users WHERE username='backdoor'").fetchone()
    # Everything that does not touch admins or roles stays open to a role that opens Controls.
    assert ops('PATCH', f'/api/_controls/users/{editor}', {'role': 'viewer'})[0] == 204
    assert ops('POST', '/api/_controls/users', {'username': 'helper', 'password': PASSWORD, 'role': 'editor'})[0] == 201
    assert ops('PATCH', '/api/_controls/roles/ops', {'description': 'Runs the instance'})[0] == 200
    assert save(ops, ('setting', 'security.lockout', 4))[0] == 200
    # Admin-only settings: only an admin resets them too.
    assert save(admin, ('setting', 'security.controls_two_step', False))[0] == 200
    assert save(ops, ('setting', 'security.controls_two_step', None))[0] == 403
    assert save(admin, ('setting', 'security.controls_two_step', None))[0] == 200


def test_controls_and_account_routes_answer_404_on_a_sub_host(hosts):
    admin, buyer = on_host(hosts, 'admin', DESK), on_host(hosts, 'buyer', PORTAL)
    assert admin('GET', '/api/_controls/state')[0] == 200 and admin('GET', '/api/auth/users')[0] == 200
    accounts = (('GET', '/api/auth/users'), ('POST', '/api/auth/users'), ('PATCH', '/api/auth/users/1'))
    for method, path in (*ENDPOINTS, *accounts):
        assert buyer(method, path, {})[0] == 404, (method, path)
        # A desk session sent to the sub-host is refused there as well.
        assert http(hosts, method, path, {}, cookie=admin.cookie, headers={b'host': PORTAL})[0] == 404, (method, path)
    for path in ('/controls', '/controls/users', '/settings/accounts'):
        assert buyer('GET', path)[0] == 404
        assert http(hosts, 'GET', path, cookie=admin.cookie, headers={b'host': PORTAL})[0] == 404
    assert not hosts.business.controls.host_allowed({'headers': [(b'host', PORTAL)], 'client': ('127.0.0.1', 1)})


def test_portal_is_a_framework_role_and_portal_custom_roles_never_open_controls(hosts):
    admin = on_host(hosts, 'admin', DESK)
    roles = {role['id']: role for role in admin('GET', '/api/_controls/roles')[1]['items']}
    assert {key: roles['portal'][key] for key in ('kind', 'base', 'realm', 'opens_controls')} == {
        'kind': 'framework', 'base': None, 'realm': 'portal', 'opens_controls': False}
    assert 'public' not in roles
    assert admin('POST', '/api/_controls/roles', {'id': 'partner', 'base': 'editor', 'realm': 'portal'})[0] == 422
    assert admin('POST', '/api/_controls/roles', {'id': 'partner', 'realm': 'portal', 'description': 'Resellers'})[0] == 201
    partner = next(role for role in admin('GET', '/api/_controls/roles')[1]['items'] if role['id'] == 'partner')
    assert (partner['base'], partner['realm'], partner['opens_controls']) == ('portal', 'portal', False)
    status, payload, _ = admin('PATCH', '/api/_controls/roles/partner', {'opens_controls': True})
    assert status == 422 and 'Portal roles can never open Controls' in payload['fields']['opens_controls']
    assert admin('POST', '/api/_controls/users', {'username': 'xpublic', 'password': PASSWORD, 'role': 'public'})[0] == 422
    assert admin('POST', '/api/_controls/users', {'username': 'xportal', 'password': PASSWORD, 'role': 'portal'})[0] == 201
    assert admin('POST', '/api/_controls/users', {'username': 'reseller', 'password': PASSWORD, 'role': 'partner'})[0] == 201
    # A portal account signs in on the portal host only.
    assert http(hosts, 'POST', '/api/auth/login', {'username': 'reseller', 'password': PASSWORD})[0] == 401
    reseller = on_host(hosts, 'reseller', PORTAL)
    # A role based on portal gets portal's app rules (its own customers only) and nothing else.
    status, customers, _ = reseller('GET', '/api/customer')
    assert status == 200 and customers['items'] == []
    policy = hosts.business.policy
    assert policy.rule(User(0, 'r', 'partner'), Customer) == policy.rule(User(0, 'b', 'portal'), Customer)
    assert policy.rule(User(0, 'r', 'partner'), Project).operations == ()


def test_allowed_networks_match_addresses_and_ranges(secured):
    admin = client(secured)
    assert save(admin, ('setting', 'security.controls_ips', ['10.0.0.0/8', '192.168.1.5']))[0] == 200
    assert admin('GET', '/api/_controls/state')[:2] == NOT_FOUND
    assert admin('GET', '/api/_controls/state', client='10.2.3.4')[0] == 200
    assert admin('GET', '/api/_controls/state', client='::ffff:192.168.1.5')[0] == 200
    # The account routes follow the same boundary, as a refusal rather than a hidden route.
    assert admin('GET', '/api/auth/users')[0] == 403
    assert admin('GET', '/api/auth/users', client='10.0.0.9')[0] == 200


def test_routes_py_can_require_two_step_sign_in(tmp_path):
    database = Database(tmp_path / 'two.sqlite3', registry)
    app = Application(database, auth=local_auth(database),
                      routes=resolve_routes(routes_module={'controls': ControlsAccess(require_two_step=True)}))
    app.initialize()
    add_user(app, 'admin', 'admin')
    assert client(app)('GET', '/api/_controls/state')[:2] == (403, {'error': TWO_STEP})
    app.database.close()


@pytest.fixture
def proxied(tmp_path):
    """Two instances with Controls open only from 10.0.0.0/8: one behind a trusted proxy at 127.0.0.1, one direct."""
    apps, opened = {}, []
    for name, proxies in (('proxied', ('127.0.0.1',)), ('direct', ())):
        database = Database(tmp_path / f'{name}.sqlite3', registry)
        app = Application(database, auth=local_auth(database, trusted_proxies=proxies))
        app.initialize()
        opened.append(database)
        add_user(app, 'admin', 'admin')
        admin = client(app)
        assert save(admin, ('setting', 'security.controls_ips', ['10.0.0.0/8']))[0] == 200
        apps[name] = admin
    yield apps
    for database in opened:
        database.close()


def test_the_client_address_comes_through_trusted_proxies_only(proxied):
    admin, direct = proxied['proxied'], proxied['direct']
    forwarded = lambda value: {b'x-forwarded-for': value}  # noqa: E731
    status, state, _ = admin('GET', '/api/_controls/state', headers=forwarded(b'10.1.1.1'))
    assert status == 200 and state['client'] == '10.1.1.1'
    # A client adds its own entry on the left; the proxy appends the real address, which is not allowed.
    assert admin('GET', '/api/_controls/state', headers=forwarded(b'10.1.1.1, 203.0.113.5'))[0] == 404
    assert admin('GET', '/api/auth/users', headers=forwarded(b'203.0.113.5'))[0] == 403
    # From a peer that is not a trusted proxy the header is ignored.
    assert admin('GET', '/api/_controls/state', client='203.0.113.9', headers=forwarded(b'10.1.1.1'))[0] == 404
    assert direct('GET', '/api/_controls/state', headers=forwarded(b'10.1.1.1'))[0] == 404
    assert direct('GET', '/api/_controls/state', client='10.1.1.1')[0] == 200


def test_forwarded_headers_from_an_untrusted_proxy_are_noted_under_needs_attention(tmp_path, monkeypatch):
    import evlet.auth as auth_module
    monkeypatch.setattr(auth_module, 'FORWARDED_REQUESTS', 5)
    path = tmp_path / 'proxy.sqlite3'
    database = Database(path, registry)
    app = Application(database, auth=local_auth(database))
    app.initialize()
    add_user(app, 'admin', 'admin')
    admin = client(app)
    forwarded = {b'x-forwarded-for': b'203.0.113.5'}

    def peers():
        with database._connection() as db:
            return [row[0] for row in db.execute('SELECT peer FROM evlet_forwarded_peers ORDER BY peer')]

    def globe():
        return [item for item in admin('GET', '/api/_controls/state')[1]['attention'] if item['icon'] == 'globe']
    # The header is ignored, so the proxy's own address is the client.
    assert admin('GET', '/api/_controls/state', headers=forwarded)[1]['client'] == '127.0.0.1'
    # A few requests are not a proxy: nothing is noted until a steady stream arrives.
    for _ in range(auth_module.FORWARDED_REQUESTS - 2):
        admin('GET', '/api/schema', headers={b'forwarded': b'for=203.0.113.5'})
    assert peers() == [] and globe() == []
    admin('GET', '/api/schema', headers=forwarded)
    [item] = globe()
    assert item['page'] == 'security' and item['title'] == 'Requests from 127.0.0.1 name a forwarded client address'
    assert item['line'] == 'trusted_proxies=("127.0.0.1",)' and 'Add this only if 127.0.0.1 is your reverse proxy' in item['text']
    assert 'put trusted_proxies=("127.0.0.1",) in LocalAuth(...)' in item['text']
    # Further requests stay in memory: no write until ten minutes have passed.
    with database._connection() as db:
        before = db.execute('SELECT last_seen FROM evlet_forwarded_peers').fetchone()[0]
    for _ in range(10):
        admin('GET', '/api/schema', headers=forwarded)
    with database._connection() as db:
        assert db.execute('SELECT last_seen FROM evlet_forwarded_peers').fetchone()[0] == before
    # Another device, even without signing in, gets its own item and line, never a merged one.
    for _ in range(auth_module.FORWARDED_REQUESTS):
        http(app, 'GET', '/api/auth/session', client='10.0.0.7', headers=forwarded)
    items = globe()
    assert sorted(item['line'] for item in items) == ['trusted_proxies=("10.0.0.7",)', 'trusted_proxies=("127.0.0.1",)']
    assert all(item['text'].count('Add this only if') == 1 for item in items)
    # Public peers are people behind their own proxies, not ours.
    for _ in range(auth_module.FORWARDED_REQUESTS):
        admin('GET', '/api/schema', client='93.184.216.34', headers={b'x-forwarded-for': b'10.0.0.1'})
    assert peers() == ['10.0.0.7', '127.0.0.1']
    database.close()
    # Once the proxy is listed its item goes away, without waiting for the note to expire.
    database = Database(path, registry)
    trusted = Application(database, auth=local_auth(database, trusted_proxies=('127.0.0.1',)))
    trusted.initialize()
    state = client(trusted)('GET', '/api/_controls/state', headers={b'x-forwarded-for': b'10.9.9.9'})[1]
    assert state['client'] == '10.9.9.9'
    assert [item['line'] for item in state['attention'] if item['icon'] == 'globe'] == ['trusted_proxies=("127.0.0.1", "10.0.0.7")']
    database.close()


def test_forwarded_peer_notes_stay_bounded(tmp_path, monkeypatch):
    import evlet.auth as auth_module
    database = Database(tmp_path / 'bounded.sqlite3', registry)
    auth = local_auth(database)
    auth.initialize()
    scope = lambda index: {'client': (f'10.1.{index // 250}.{index % 250 + 1}', 1), 'headers': []}  # noqa: E731
    # The in-memory cache drops the peer it saw longest ago, so a busy proxy keeps its count.
    for index in range(auth_module.FORWARDED_CACHE + 6):
        auth.note_forwarded(scope(0))
        auth.note_forwarded(scope(index + 1))
    assert len(auth._forwarded) == auth_module.FORWARDED_CACHE and '10.1.0.1' in auth._forwarded and '10.1.0.2' not in auth._forwarded
    # The table keeps the newest peers only.
    monkeypatch.setattr(auth_module, 'FORWARDED_REQUESTS', 1)
    for index in range(auth_module.FORWARDED_ROWS + 10):
        auth.note_forwarded(scope(500 + index))
    database.logs.flush()
    with database._connection() as db:
        assert db.execute('SELECT count(*) FROM evlet_forwarded_peers').fetchone()[0] == auth_module.FORWARDED_ROWS
    database.close()

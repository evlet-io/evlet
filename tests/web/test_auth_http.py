"""Sign-in over HTTP on the Playground: cookies, CSRF, cross-site refusals, setup, accounts and their paging."""

from concurrent.futures import ThreadPoolExecutor
import hashlib

import pytest

from evlet import Application, Database, LocalAuth, Policy, Rule, ValidationError
from evlet.auth import AccessError, password_hash
from examples.playground.models import Customer, registry
from support import PASSWORD, client, http


def test_password_hashes_are_salted_scrypt(hashed):
    other = password_hash(PASSWORD)
    assert other != hashed and other.startswith('scrypt:')
    assert password_hash(PASSWORD, hashed.split(':')[1]) == hashed
    with pytest.raises(ValidationError):
        password_hash('short')


def test_session_cookie_csrf_logout_and_expiry(secured):
    assert http(secured, 'GET', '/api/schema')[0] == 401
    session = http(secured, 'GET', '/api/auth/session')[1]
    assert session['user'] is None and session['setup'] is False and session['application']['playground'] is True
    c = client(secured)
    assert c('GET', '/api/auth/session')[1]['user']['role'] == 'admin'
    assert http(secured, 'POST', '/api/customer', {'customer_name': 'No token'}, cookie=c.cookie)[0] == 403
    assert c('POST', '/api/customer', {'customer_name': 'Blocked'}, headers={b'x-evlet-request': b''})[0] == 403
    assert c('POST', '/api/customer', {'customer_name': 'Bad token'}, headers={b'x-csrf-token': b'\xff'})[0] == 403
    assert c('POST', '/api/customer', {'customer_name': 'Allowed'})[0] == 201
    with secured.database._connection() as db:
        # Only a hash of the cookie's token is stored.
        assert db.execute('SELECT token FROM evlet_sessions').fetchone()[0] == hashlib.sha256(c.cookie.split('=')[1].encode()).hexdigest()
    # Writes are JSON only: a sign-out without the JSON type is refused and the session stays.
    assert c('POST', '/api/auth/logout', headers={b'content-type': b''})[0] == 415
    assert c('GET', '/api/schema')[0] == 200
    assert c('POST', '/api/auth/logout')[0] == 204
    assert c('GET', '/api/schema')[0] == 401
    c = client(secured)
    with secured.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_sessions SET expires=0')
    assert c('GET', '/api/schema')[0] == 401


@pytest.mark.parametrize('headers', [{b'host': b'evil.test'}, {b'origin': b'http://evil.test'}, {b'origin': b'null'},
                                     {b'sec-fetch-site': b'cross-site'}])
def test_cross_origin_and_dns_rebinding_sign_ins_are_refused(secured, headers):
    assert http(secured, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD}, headers=headers)[0] == 403


def test_secure_cookie_flags_and_login_throttle(secured):
    secured.business.auth.secure_cookies = True
    status, _, headers = http(secured, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})
    assert status == 200 and all(part in headers[b'set-cookie'] for part in (b'HttpOnly', b'SameSite=Strict', b'Secure', b'Path=/'))
    for _ in range(5):
        assert http(secured, 'POST', '/api/auth/login', {'username': 'unknown', 'password': 'bad'})[0] == 401
    assert http(secured, 'POST', '/api/auth/login', {'username': 'unknown', 'password': 'bad'})[0] == 429
    assert http(secured, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})[0] == 200


def test_first_run_setup_is_loopback_only_once_and_always_admin(tmp_path):
    db = Database(tmp_path / 'setup.sqlite3', registry)
    db.initialize()
    auth = LocalAuth(db, origins=['http://127.0.0.1:8000'], secure_cookies=False, allow_setup=True)
    app = Application(db, auth=auth)
    app.business.initialize()
    payload = {'username': 'owner', 'password': PASSWORD, 'role': 'viewer'}
    assert http(app, 'POST', '/api/auth/setup', payload, client='192.0.2.1')[0] == 403
    assert http(app, 'POST', '/api/auth/setup', payload)[0] == 201
    assert http(app, 'POST', '/api/auth/setup', payload)[0] == 403
    assert auth.users()[0]['role'] == 'admin' and http(app, 'GET', '/api/auth/session')[1]['setup'] is False
    db.close()


def test_auth_configuration_mistakes_fail_early(secured):
    with pytest.raises(ValueError):
        Policy(registry, rules={('editor', Customer): Rule(read_fields=('missing',))})
    with pytest.raises(ValueError):
        LocalAuth(secured.database, origins=['http://example.test'], secure_cookies=False)


def test_account_changes_revoke_sessions_and_keep_the_administrator(secured):
    admin, viewer = client(secured), client(secured, 'viewer')
    assert viewer('GET', '/api/auth/users')[0] == 403
    users = {row['username']: row['id'] for row in admin('GET', '/api/auth/users')[1]['items']}
    # The built-in Administrator (account 1) can't be disabled or lose its role.
    assert users['admin'] == 1
    assert admin('PATCH', '/api/auth/users/1', {'active': False})[0] == 409
    assert admin('PATCH', '/api/auth/users/1', {'role': 'editor'})[0] == 409
    assert admin('POST', '/api/auth/users', {'username': 'other', 'password': PASSWORD, 'role': 'editor'})[0] == 201
    assert admin('PATCH', f'/api/auth/users/{users["viewer"]}', {'role': 'editor'})[0] == 204
    assert viewer('GET', '/api/schema')[0] == 401
    assert all('password' not in row for row in admin('GET', '/api/auth/users')[1]['items'])


def test_concurrent_disables_keep_one_active_admin(secured):
    with secured.database.transaction() as tx:
        # Two ordinary admins; the built-in Administrator has no password, so it does not count.
        tx.connection.execute("UPDATE evlet_users SET role='admin' WHERE username IN ('editor', 'viewer')")
        tx.connection.execute("UPDATE evlet_users SET password='' WHERE id=1")
        ids = [row[0] for row in tx.connection.execute("SELECT id FROM evlet_users WHERE username IN ('editor', 'viewer')")]

    def disable(user_id):
        try:
            secured.business.auth.update_user(user_id, {'active': False})
            return 204
        except AccessError as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(disable, ids)) == [204, 409]
    assert sum(user['active'] and user['role'] == 'admin' and user['username'] != 'admin' for user in secured.business.auth.users()) == 1


def test_account_listing_pages_without_passwords(secured, hashed):
    with secured.database.transaction() as tx:
        tx.connection.executemany("INSERT INTO evlet_users(username,password,role) VALUES (?,?,'viewer')", [(f'user{i}', hashed) for i in range(102)])
    c = client(secured)
    first, second = c('GET', '/api/auth/users')[1], c('GET', '/api/auth/users?offset=100')[1]
    assert len(first['items']) == 100 and len(second['items']) == 5 and second['total'] == 105
    assert first['items'][-1]['id'] < second['items'][0]['id']
    assert all(set(row) == {'id', 'username', 'role', 'active'} for row in second['items'])
    for query in ('offset=-1', 'offset=x', 'offset=1&offset=2', 'other=x'):
        assert c('GET', '/api/auth/users?' + query)[0] == 422

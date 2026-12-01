"""Security settings in Controls: session length and lockout defaults, and how a shorter session ends old ones."""

from evlet.controls import SETTINGS
from support import PASSWORD, client, http
from support_controls import DESK, PORTAL, on_host, save


def test_defaults_are_twelve_hour_sessions_and_five_failed_sign_ins_and_only_go_down(secured):
    auth = secured.business.auth
    assert (SETTINGS['security.session_hours'], SETTINGS['security.lockout']) == (12, 5)
    assert (auth.session_hours, auth.lockout) == (12, 5)
    status, _, headers = http(secured, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})
    assert status == 200 and b'Max-Age=43200' in headers[b'set-cookie']
    admin = client(secured)
    for key, value in (('security.session_hours', 13), ('security.lockout', 6), ('security.lockout', 2)):
        assert save(admin, ('setting', key, value))[0] == 422, (key, value)
    assert save(admin, ('setting', 'security.lockout', 3), ('setting', 'security.session_hours', 8))[0] == 200
    assert (auth.session_hours, auth.lockout) == (8, 3)


def test_a_shorter_session_length_ends_sessions_older_than_it(secured):
    admin, editor = client(secured), client(secured, 'editor')
    with secured.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_sessions SET expires=expires-7200 WHERE user_id=(SELECT id FROM evlet_users WHERE username='editor')")
    assert save(admin, ('setting', 'security.session_hours', 4))[0] == 200
    assert admin('GET', '/api/schema')[0] == 200 and editor('GET', '/api/schema')[0] == 200
    assert save(admin, ('setting', 'security.session_hours', 1))[0] == 200
    assert editor('GET', '/api/schema')[0] == 401 and admin('GET', '/api/schema')[0] == 200


def test_the_session_length_applies_to_every_realm(hosts):
    admin = on_host(hosts, 'admin', DESK)
    assert save(admin, ('setting', 'security.session_hours', 2))[0] == 200
    buyer = on_host(hosts, 'buyer', PORTAL)
    assert 'Max-Age=7200' in buyer.set_cookie and buyer.set_cookie.startswith('evlet_portal_session=')
    assert 'Max-Age=7200' in on_host(hosts, 'admin', DESK).set_cookie
    with hosts.database._connection() as db:
        assert db.execute("SELECT max(expires) - strftime('%s','now') FROM evlet_sessions WHERE realm='portal'").fetchone()[0] <= 7200
    with hosts.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_sessions SET expires=expires-5400 WHERE realm='portal'")
    assert buyer('GET', '/api/auth/session')[1]['user']['username'] == 'buyer'
    assert save(admin, ('setting', 'security.session_hours', 1))[0] == 200
    assert buyer('GET', '/api/auth/session')[1]['user'] is None
    assert admin('GET', '/api/auth/session')[1]['user']['username'] == 'admin'

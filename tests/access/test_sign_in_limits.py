"""Sign-in limits: a user lock after Security.lockout failures, a network block after NETWORK_FAILURES, busy hashing,
client networks, and evlet unblock."""

import hashlib
import threading

import pytest

import evlet.auth as auth_module
from evlet import qb
from evlet.auth import AccessError, client_network
from evlet.settings import totp
from support import PASSWORD, http
from support_access import enrol, step, travel


def attempts(app, key):
    with app.database._connection() as connection:
        return app.business.auth._attempts(connection, key)


def login(auth, address, username, password=PASSWORD):
    """The status of one sign-in from address: 200, or the refusal's status."""
    try:
        auth.login({'client': (address, 1), 'headers': []} if address else {'client': None}, {'username': username, 'password': password})
    except AccessError as failure:
        return failure.status
    return 200


def test_failures_from_mixed_addresses_lock_only_that_user_until_the_lock_ends(secured, monkeypatch):
    clock = travel(monkeypatch, auth_module)
    auth = secured.business.auth
    addresses = [f'203.0.113.{number}' for number in range(auth.lockout)]
    assert [login(auth, address, 'admin', 'wrong') for address in addresses] == [401] * auth.lockout
    # The right password is refused too while the lock lasts, from any address.
    with pytest.raises(AccessError, match='Try again in 15 minutes') as refused:
        auth.login({'client': ('198.51.100.1', 1), 'headers': []}, {'username': 'admin', 'password': PASSWORD})
    assert refused.value.status == 429
    # Another user on the same address, and everyone else, still signs in.
    assert login(auth, addresses[-1], 'editor') == 200 and login(auth, '198.51.100.1', 'viewer') == 200
    # The lock runs for 15 minutes from the last failure, not from the first.
    clock.advance(auth_module.USER_LOCK - 1)
    assert login(auth, '198.51.100.1', 'admin') == 429
    clock.advance(1)
    assert login(auth, '198.51.100.1', 'admin') == 200


def test_a_right_password_clears_the_users_failures(secured):
    auth = secured.business.auth
    assert [login(auth, '203.0.113.1', 'editor', 'wrong') for _ in range(auth.lockout - 1)] == [401] * (auth.lockout - 1)
    assert login(auth, '203.0.113.2', 'editor') == 200
    assert [login(auth, '203.0.113.3', 'editor', 'wrong') for _ in range(auth.lockout - 1)] == [401] * (auth.lockout - 1)
    assert login(auth, '203.0.113.3', 'editor') == 200


def test_unknown_usernames_lock_like_real_ones(secured):
    auth = secured.business.auth
    assert [login(auth, f'203.0.113.{n}', 'nobody', 'wrong') for n in range(auth.lockout)] == [401] * auth.lockout
    assert login(auth, '203.0.113.99', 'nobody', 'wrong') == 429


def test_failures_across_usernames_block_the_network_for_an_hour(secured, monkeypatch):
    clock = travel(monkeypatch, auth_module)
    auth = secured.business.auth
    network = auth._limit_keys('198.51.100.40', 'admin')[0]
    # Successful sign-ins from the same office never count.
    assert [login(auth, '198.51.100.40', name) for name in ('admin', 'editor', 'viewer') * 5] == [200] * 15
    assert attempts(secured, network) == 0
    # Guessing across many usernames stays under each user's lock but adds up for the network.
    names = [f'guess{number}' for number in range(auth_module.NETWORK_FAILURES)]
    assert [login(auth, '198.51.100.40', name, 'wrong') for name in names] == [401] * auth_module.NETWORK_FAILURES
    assert attempts(secured, network) == auth_module.NETWORK_FAILURES
    # Now the network is blocked, even with a right password; other networks are not.
    with pytest.raises(AccessError, match='from this network') as refused:
        auth.login({'client': ('198.51.100.40', 1), 'headers': []}, {'username': 'editor', 'password': PASSWORD})
    assert refused.value.status == 429
    assert login(auth, '198.51.100.41', 'editor') == 200
    # The block lasts an hour from the last failure, well past the 15-minute counting window.
    # The clock keeps running, so a slow machine gets a few seconds.
    clock.advance(auth_module.NETWORK_BLOCK - 10)
    assert login(auth, '198.51.100.40', 'editor') == 429
    clock.advance(10)
    assert login(auth, '198.51.100.40', 'editor') == 200


def test_failures_spread_beyond_the_window_do_not_add_up(secured, monkeypatch):
    clock = travel(monkeypatch, auth_module)
    auth = secured.business.auth
    assert [login(auth, '203.0.113.5', 'viewer', 'wrong') for _ in range(auth.lockout - 1)] == [401] * (auth.lockout - 1)
    clock.advance(auth_module.LIMIT_WINDOW)
    assert login(auth, '203.0.113.5', 'viewer', 'wrong') == 401
    assert login(auth, '203.0.113.5', 'viewer') == 200


def test_a_finished_two_step_sign_in_gives_the_network_its_attempt_back(settled):
    _, raw, _ = enrol(settled, 'editor')
    network, user = settled.business.auth._limit_keys('192.0.2.30', 'editor')
    data = http(settled, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD}, client='192.0.2.30')[1]
    # The password was right but the sign-in is not finished: the network's attempt still counts, the user's does not.
    assert [attempts(settled, key) for key in (network, user)] == [1, 0]
    assert http(settled, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': totp(raw, step(1))}, client='192.0.2.30')[0] == 200
    assert [attempts(settled, key) for key in (network, user)] == [0, 0]


def test_an_ipv6_slash_64_shares_one_network_block_and_socket_clients_sign_in(secured):
    auth = secured.business.auth
    failures = auth_module.NETWORK_FAILURES
    assert [login(auth, f'2001:db8::{index + 1}', f'guess{index}', 'wrong') for index in range(failures)] == [401] * failures
    assert login(auth, '2001:db8::99', 'admin') == 429
    assert login(auth, '2001:db8:0:1::1', 'admin') == 200
    # A Unix socket has no client address.
    assert login(auth, None, 'admin') == 200
    with pytest.raises(AccessError) as failure:
        auth.setup({'client': None}, {'username': 'owner', 'password': PASSWORD})
    assert failure.value.status == 403


def test_mapped_ipv4_is_its_plain_address_and_loopback_is_its_own(secured):
    auth = secured.business.auth
    failures = auth_module.NETWORK_FAILURES
    assert [login(auth, '::ffff:198.51.100.200', f'guess{index}', 'wrong') for index in range(failures)] == [401] * failures
    assert login(auth, '198.51.100.200', 'editor') == 429
    assert login(auth, '::ffff:203.0.113.77', 'editor') == 200 and login(auth, '::1', 'editor') == 200


@pytest.mark.parametrize('address,network', [
    ('fe80::1', 'fe80::1'), ('fe80::2', 'fe80::2'), ('2001:db8::1', '2001:db8::/64'), ('2001:db8::ffff', '2001:db8::/64'),
    ('::ffff:10.0.0.1', '10.0.0.1'), ('::', '::'), ('::10.0.0.2', '10.0.0.2'), ('::1', '::1'),
    ('not an address', 'unknown'), (None, 'unknown')])
def test_client_network(address, network):
    assert client_network(address) == network


def test_a_busy_password_service_charges_the_network_but_not_the_user(secured, monkeypatch):
    auth = secured.business.auth
    busy = threading.BoundedSemaphore(1)
    assert busy.acquire(blocking=False)
    monkeypatch.setattr(auth_module, '_HASH_SLOTS', busy)
    monkeypatch.setattr(auth_module, 'HASH_QUEUE', 0)
    assert [login(auth, '203.0.113.9', 'admin') for _ in range(12)] == [503] * 12
    network, user = auth._limit_keys('203.0.113.9', 'admin')
    assert [attempts(secured, key) for key in (network, user)] == [12, 0]
    assert (network, user) == (hashlib.sha256(b'network:203.0.113.9').hexdigest(), hashlib.sha256(b'user:admin').hexdigest())
    busy.release()
    assert login(auth, '203.0.113.9', 'admin') == 200
    assert login(auth, '203.0.113.9', 'admin', 'wrong') == 401


def test_unblock_clears_every_lock_and_block_for_every_process(instance, capsys):
    from evlet.auth import password_hash
    from evlet.cli.main import main
    from evlet.instances import load_runtime
    project, app = instance
    auth = app.business.auth
    with app.database.transaction() as tx:
        tx.connection.run(qb.insert('evlet_users', username='mariam', password=password_hash(PASSWORD), role='admin'))
    # Lock mariam and block a network in one application...
    assert [login(auth, f'203.0.113.{n}', 'mariam', 'wrong') for n in range(auth.lockout)] == [401] * auth.lockout
    failures = auth_module.NETWORK_FAILURES
    assert [login(auth, '198.51.100.7', f'guess{n}', 'wrong') for n in range(failures)] == [401] * failures
    # ...and a second application on the same database sees both.
    other = load_runtime(project, 'acme')
    try:
        other.initialize()
        assert login(other.business.auth, '192.0.2.1', 'mariam') == 429
        assert login(other.business.auth, '198.51.100.7', 'nobody') == 429
        with app.database._connection() as connection:
            rows = connection.execute('SELECT count(*) FROM evlet_login_limits').fetchone()[0]
        # Each address and each username tried: 5 + 1 networks and 1 + 30 usernames.
        assert rows == auth.lockout + 1 + 1 + failures
        main(['unblock', 'acme', '--project', str(project)])
        assert capsys.readouterr().out == f'Cleared {rows} sign-in limits. Locked users and blocked networks can sign in again.\n'
        main(['unblock', 'acme', '--project', str(project)])
        assert capsys.readouterr().out == 'Cleared 0 sign-in limits. Locked users and blocked networks can sign in again.\n'
        # Both applications let people in again at once.
        assert login(other.business.auth, '198.51.100.7', 'mariam') != 429
        assert login(auth, '192.0.2.1', 'nobody', 'wrong') == 401
    finally:
        other.database.close()
    with app.database._connection() as connection:
        assert [tuple(row) for row in connection.execute("SELECT actor, area, detail FROM evlet_audit ORDER BY id DESC LIMIT 2")] == [
            ('cli', 'Security', 'Cleared every sign-in lock and block (0 cleared)'),
            ('cli', 'Security', f'Cleared every sign-in lock and block ({rows} cleared)')]

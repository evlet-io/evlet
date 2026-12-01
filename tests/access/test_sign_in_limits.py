"""Sign-in throttles: per network and account pair, per account from every network, busy hashing, and client networks."""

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


def test_failures_lock_the_account_on_that_network_until_the_window_passes(secured, monkeypatch):
    clock = travel(monkeypatch, auth_module)
    auth = secured.business.auth
    assert [login(auth, '127.0.0.1', 'admin', 'wrong') for _ in range(auth.lockout - 1)] == [401] * (auth.lockout - 1)
    # Another person signing in from the same network does not reset admin's count.
    assert login(auth, '127.0.0.1', 'viewer') == 200
    assert login(auth, '127.0.0.1', 'admin', 'wrong') == 401
    assert login(auth, '127.0.0.1', 'admin') == 429
    # Other accounts on that network and admin elsewhere are unaffected.
    assert login(auth, '127.0.0.1', 'editor') == 200
    assert login(auth, '10.0.0.1', 'admin') == 200
    clock.advance(auth_module.LIMIT_WINDOW)
    assert login(auth, '127.0.0.1', 'admin') == 200


def test_many_failures_for_one_account_slow_new_networks_but_not_known_ones(secured, monkeypatch):
    clock = travel(monkeypatch, auth_module)
    monkeypatch.setattr(auth_module, 'ACCOUNT_FAILURES', 3)
    auth = secured.business.auth
    # The editor signed in from their office before: that network is remembered for the account.
    assert login(auth, '198.51.100.7', 'editor') == 200
    # Spread-out guessing: each network stays far below its own limits.
    assert [login(auth, f'203.0.113.{number}', 'editor', 'wrong') for number in range(3)] == [401] * 3
    # Past the account limit a new network gets one attempt; the next within the spacing is turned away.
    assert login(auth, '203.0.113.50', 'editor', 'wrong') == 401
    with pytest.raises(AccessError, match='many failed sign-ins'):
        auth.login({'client': ('203.0.113.51', 1), 'headers': []}, {'username': 'editor', 'password': PASSWORD})
    # The refused attempt cost its network one, and nothing for the account.
    network, pair, account = auth._limit_keys('203.0.113.51', 'editor')[:3]
    assert (attempts(secured, network), attempts(secured, pair), attempts(secured, account)) == (1, 0, 4)
    # The office is not held up, and its success does not add to the account's failures.
    assert login(auth, '198.51.100.7', 'editor') == 200 and attempts(secured, account) == 4
    assert login(auth, '203.0.113.52', 'viewer') == 200
    clock.advance(auth_module.ACCOUNT_SPACING)
    assert login(auth, '203.0.113.53', 'editor') == 200


def test_a_finished_two_step_sign_in_gives_the_network_its_attempt_back(settled):
    _, raw, _ = enrol(settled, 'editor')
    network, pair, account, known, _ = settled.business.auth._limit_keys('192.0.2.30', 'editor')
    data = http(settled, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD}, client='192.0.2.30')[1]
    # The password was right but the sign-in is not finished: the attempt still counts.
    assert [attempts(settled, key) for key in (network, pair, account)] == [1, 1, 1]
    assert http(settled, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': totp(raw, step(1))}, client='192.0.2.30')[0] == 200
    assert [attempts(settled, key) for key in (network, pair, account, known)] == [0, 0, 0, 1]


def test_an_ipv6_slash_64_shares_one_limit_and_socket_clients_sign_in(secured):
    auth = secured.business.auth
    assert [login(auth, f'2001:db8::{index + 1}', 'admin', 'wrong') for index in range(auth.lockout)] == [401] * auth.lockout
    assert login(auth, '2001:db8::99', 'admin') == 429
    # A Unix socket has no client address.
    assert login(auth, None, 'admin') == 200
    with pytest.raises(AccessError) as failure:
        auth.setup({'client': None}, {'username': 'owner', 'password': PASSWORD})
    assert failure.value.status == 403


def test_mapped_ipv4_is_its_plain_address_and_loopback_is_its_own(secured):
    auth = secured.business.auth
    assert [login(auth, f'::ffff:198.51.100.{index + 1}', 'admin', 'wrong') for index in range(10)] == [401] * 10
    assert login(auth, '::ffff:203.0.113.77', 'admin') == 200 and login(auth, '::1', 'admin') == 200
    for _ in range(10):
        login(auth, '::ffff:198.51.100.200', 'editor', 'wrong')
    assert login(auth, '198.51.100.200', 'editor') == 429


@pytest.mark.parametrize('address,network', [
    ('fe80::1', 'fe80::1'), ('fe80::2', 'fe80::2'), ('2001:db8::1', '2001:db8::/64'), ('2001:db8::ffff', '2001:db8::/64'),
    ('::ffff:10.0.0.1', '10.0.0.1'), ('::', '::'), ('::10.0.0.2', '10.0.0.2'), ('::1', '::1'),
    ('not an address', 'unknown'), (None, 'unknown')])
def test_client_network(address, network):
    assert client_network(address) == network


def test_a_busy_password_service_charges_the_network_but_not_the_account(secured, monkeypatch):
    auth = secured.business.auth
    busy = threading.BoundedSemaphore(1)
    assert busy.acquire(blocking=False)
    monkeypatch.setattr(auth_module, '_HASH_SLOTS', busy)
    monkeypatch.setattr(auth_module, 'HASH_QUEUE', 0)
    assert [login(auth, '203.0.113.9', 'admin') for _ in range(12)] == [503] * 12
    network, pair, account = auth._limit_keys('203.0.113.9', 'admin')[:3]
    assert [attempts(secured, key) for key in (network, pair, account)] == [12, 0, 0]
    assert network == hashlib.sha256(b'network:203.0.113.9').hexdigest()
    busy.release()
    assert login(auth, '203.0.113.9', 'admin') == 200
    assert login(auth, '203.0.113.9', 'admin', 'wrong') == 401


def test_successful_sign_ins_do_not_count_toward_the_network_limit(secured, monkeypatch):
    clock = travel(monkeypatch, auth_module)
    auth = secured.business.auth
    network = hashlib.sha256(b'network:198.51.100.40').hexdigest()
    # An office behind one address, one attempt from its ceiling: correct passwords keep working.
    with secured.database.transaction(store='sessions') as tx:
        tx.connection.run(qb.insert('evlet_login_limits', client=network, attempts=auth_module.NETWORK_FAILURES - 1,
                                    resets=int(clock.time()) + auth_module.LIMIT_WINDOW))
    assert [login(auth, '198.51.100.40', name) for name in ('admin', 'editor', 'viewer', 'admin')] == [200] * 4
    assert attempts(secured, network) == auth_module.NETWORK_FAILURES - 1
    # Failures still count, and at the ceiling everyone on the network waits until the window passes.
    assert login(auth, '198.51.100.40', 'viewer', 'wrong') == 401
    assert attempts(secured, network) == auth_module.NETWORK_FAILURES
    assert login(auth, '198.51.100.40', 'editor') == 429
    clock.advance(auth_module.LIMIT_WINDOW)
    assert login(auth, '198.51.100.40', 'editor') == 200

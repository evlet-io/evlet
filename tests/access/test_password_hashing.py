"""Password hashing: the production scrypt cost and format, and the bounded hashing slots and their queue."""

import hashlib
import re
import threading

import pytest

import evlet.auth as auth_module
from evlet.auth import AccessError, password_hash
from evlet.runtime import HTTPRuntime
from support import PASSWORD, REAL_SCRYPT_COST
from support_access import until


def test_production_scrypt_cost_and_hash_format(real_scrypt, monkeypatch):
    assert REAL_SCRYPT_COST == 2**17 and auth_module.SCRYPT_COST == 2**17
    seen = []
    real = hashlib.scrypt

    def recording(password, **options):
        seen.append(options)
        return real(password, **{**options, 'n': 2**4})
    monkeypatch.setattr(auth_module.hashlib, 'scrypt', recording)
    stored = password_hash(PASSWORD)
    assert re.fullmatch(r'scrypt:[0-9a-f]{32}:[0-9a-f]{128}', stored)
    assert seen[0]['n'] == 2**17 and seen[0]['r'] == 8 and seen[0]['p'] == 1
    # The salt is the one stored in the hash.
    assert seen[0]['salt'] == bytes.fromhex(stored.split(':')[1])


@pytest.fixture
def one_slot(monkeypatch):
    """One hashing slot, held by the test, and a hash function that costs nothing."""
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(auth_module, '_HASH_SLOTS', slots)
    monkeypatch.setattr(auth_module, '_hash_waiting', [0])
    monkeypatch.setattr(auth_module.hashlib, 'scrypt', lambda *args, **kwargs: b'x' * 64)
    monkeypatch.setattr(auth_module, 'HASH_WAIT', 5.0)
    monkeypatch.setattr(auth_module, 'HASH_QUEUE', 1)
    assert slots.acquire(blocking=False)
    yield slots


def test_a_busy_slot_is_waited_for_in_turn(one_slot):
    result = []
    waiter = threading.Thread(target=lambda: result.append(password_hash(PASSWORD)))
    waiter.start()
    until(lambda: auth_module._hash_waiting[0] == 1)
    assert not result
    one_slot.release()
    waiter.join(5)
    assert result[0].startswith('scrypt:') and auth_module._hash_waiting[0] == 0


def test_a_full_queue_is_refused_at_once(one_slot, monkeypatch):
    monkeypatch.setattr(auth_module, '_hash_waiting', [1])
    with pytest.raises(AccessError) as failure:
        password_hash(PASSWORD)
    assert failure.value.status == 503 and 'busy' in failure.value.message


def test_a_wait_that_runs_out_is_refused(one_slot, monkeypatch):
    monkeypatch.setattr(auth_module, 'HASH_WAIT', 0)
    with pytest.raises(AccessError) as failure:
        password_hash(PASSWORD)
    assert failure.value.status == 503 and auth_module._hash_waiting[0] == 0


def test_excess_hashing_is_refused_and_capacity_recovers(monkeypatch):
    entered, release = threading.Barrier(3), threading.Event()

    def hashing(*args, **kwargs):
        entered.wait(5)
        assert release.wait(5)
        return b'x' * 64
    monkeypatch.setattr(auth_module.hashlib, 'scrypt', hashing)
    monkeypatch.setattr(auth_module, '_HASH_SLOTS', threading.BoundedSemaphore(2))
    monkeypatch.setattr(auth_module, '_hash_waiting', [0])
    monkeypatch.setattr(auth_module, 'HASH_QUEUE', 0)
    results = []
    workers = [threading.Thread(target=lambda: results.append(password_hash(PASSWORD))) for _ in range(2)]
    for worker in workers:
        worker.start()
    entered.wait(5)
    try:
        with pytest.raises(AccessError) as failure:
            password_hash(PASSWORD)
        assert failure.value.status == 503
    finally:
        release.set()
        for worker in workers:
            worker.join(5)
    assert len(results) == 2 and all(value.startswith('scrypt:') for value in results)
    monkeypatch.setattr(auth_module.hashlib, 'scrypt', lambda *args, **kwargs: b'x' * 64)
    assert password_hash(PASSWORD).startswith('scrypt:')


@pytest.mark.parametrize('value,expected', [('1', 1), ('8', 8), ('0', ValueError), ('9', ValueError), ('two', ValueError), ('', None)])
def test_password_slots_follow_the_environment_within_bounds(monkeypatch, value, expected):
    monkeypatch.setenv('EVLET_PASSWORD_SLOTS', value)
    if expected is ValueError:
        with pytest.raises(ValueError, match='1 to 8'):
            auth_module._password_slots()
    elif expected is None:
        assert 1 <= auth_module._password_slots() <= 2
    else:
        assert auth_module._password_slots() == expected


def test_a_bad_slots_setting_warns_at_import_instead_of_failing(monkeypatch):
    monkeypatch.setenv('EVLET_PASSWORD_SLOTS', 'two')
    with pytest.warns(RuntimeWarning):
        assert 1 <= auth_module._startup_password_slots() <= 2


def test_the_hash_queue_always_leaves_a_write_slot_free(monkeypatch):
    monkeypatch.setattr(auth_module, 'HASH_QUEUE', auth_module.HASH_QUEUE)
    for slots, write in ((1, 2), (2, 3), (2, 4), (1, 4), (2, 40)):
        monkeypatch.setattr(auth_module, 'PASSWORD_SLOTS', slots)
        queue = auth_module.fit_hash_queue(write)
        assert 0 <= queue <= 8 * slots and (queue == 0 or slots + queue <= write - 1)
    # Building the HTTP runtime sizes the queue to its write lane.
    monkeypatch.setattr(auth_module, 'PASSWORD_SLOTS', 1)
    HTTPRuntime({'write': 3}).close()
    assert auth_module.HASH_QUEUE == 1

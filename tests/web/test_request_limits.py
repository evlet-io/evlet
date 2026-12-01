"""Request deadlines, bounded counts, pool sizing, worker detection, JSON encoding, the schema timezone and the shared event poller."""

import asyncio
import sqlite3
import threading

import pytest

import evlet.app
from evlet import qb, writes
from evlet.database import DEADLINE, Deadline, capped_count, page_total
from examples.playground.models import Customer
from examples.playground.reports import MOST_CUSTOMERS, SalesByCustomer
from support import client

ENDLESS = 'WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM n'


def test_report_runs_stop_at_their_deadline(secured, monkeypatch):
    admin = client(secured)
    assert admin('POST', '/api/_reports/SalesByCustomer', {'filters': {}})[0] == 200
    original = SalesByCustomer.run
    monkeypatch.setattr(SalesByCustomer, 'run', lambda report: report.context._tx.connection.execute(ENDLESS).fetchone())
    monkeypatch.setenv('EVLET_REPORT_SECONDS', '0.2')
    status, payload, _ = admin('POST', '/api/_reports/SalesByCustomer', {'filters': {}})
    assert status == 504 and 'time limit' in payload['error']
    # Other requests have no limit unless EVLET_REQUEST_SECONDS sets one, and pooled connections lose the handler.
    assert admin('GET', '/api/customer')[0] == 200
    monkeypatch.setattr(SalesByCustomer, 'run', original)
    monkeypatch.setenv('EVLET_REPORT_SECONDS', '0')
    assert admin('POST', '/api/_reports/SalesByCustomer', {'filters': {}})[0] == 200
    monkeypatch.setenv('EVLET_REPORT_SECONDS', 'soon')
    with pytest.raises(ValueError):
        evlet.app.deadline_seconds('/api/_reports/SalesByCustomer', 'POST')


def test_a_cancelled_deadline_interrupts_sqlite(secured):
    deadline = Deadline(60)
    token = DEADLINE.set(deadline)
    try:
        secured.database.check()
        deadline.cancel()
        assert deadline.passed()
        with pytest.raises(sqlite3.OperationalError, match='interrupt'):
            with secured.database._connection() as connection:
                connection.execute(ENDLESS).fetchone()
    finally:
        DEADLINE.reset(token)
    secured.database.check()


def test_list_totals_skip_the_count_when_the_page_tells_it(secured):
    assert page_total(50, 0, 0) == 0 and page_total(50, 100, 7) == 107
    assert page_total(50, 0, 50) is None and page_total(50, 100, 0) is None
    database = secured.database
    with database.transaction() as tx:
        for number in range(5):
            tx.create(Customer, customer_name=f'Counted {number}', currency='AED')
    total = database.count(Customer)
    assert database.page(Customer, limit=2, offset=0)[1] == database.page(Customer, limit=50, offset=0)[1] == total
    assert database.count(Customer, cap=3) == min(3, total)
    with database._connection() as connection:
        query = qb.select(qb.table('customer', 'record'), qb.col('record.id'))
        assert capped_count(connection, query, total + 10) == total
        with pytest.raises(ValueError):
            capped_count(connection, query, 0)


def test_the_playground_report_asks_for_one_customer_past_its_keyset_limit(secured):
    with secured.database.transaction() as tx:
        for number in range(MOST_CUSTOMERS + 1):
            tx.create(Customer, customer_name=f'Keyset {number}', currency='AED')
    status, payload, _ = client(secured)('POST', '/api/_reports/SalesByCustomer', {'filters': {}})
    assert status == 422 and 'pick one customer' in str(payload)


def test_the_schema_names_the_instance_timezone(secured):
    admin = client(secured)
    status, schema, _ = admin('GET', '/api/schema')
    assert status == 200 and schema['timezone'] == 'UTC'
    secured.business.timezone = 'Asia/Dubai'
    assert admin('GET', '/api/schema')[1]['timezone'] == 'Asia/Dubai'


def test_the_idle_pool_follows_the_descriptor_limit(monkeypatch):
    monkeypatch.setattr(writes, 'IDLE_LIMIT', None)
    assert 8 <= writes.idle_limit() <= 32
    monkeypatch.setenv('EVLET_IDLE_CONNECTIONS', '64')
    assert writes._configured_idle() == 64
    monkeypatch.setenv('EVLET_IDLE_CONNECTIONS', 'many')
    assert writes._configured_idle() is None


@pytest.mark.parametrize('argv, concurrency, several', [
    (['uvicorn', 'app:app'], None, False), (['uvicorn', 'app:app', '--workers', '4'], None, True), (['uvicorn'], '2', True)])
def test_several_workers_are_detected(monkeypatch, argv, concurrency, several):
    monkeypatch.setattr(evlet.app.sys, 'argv', argv)
    if concurrency is None:
        monkeypatch.delenv('WEB_CONCURRENCY', raising=False)
    else:
        monkeypatch.setenv('WEB_CONCURRENCY', concurrency)
    assert evlet.app.several_workers() is several


def test_json_is_encoded_in_the_worker(application):
    status, payload, _ = application._encoded(lambda: (200, {'a': 1}, []))
    assert isinstance(payload, evlet.app._Encoded) and payload.content == b'{"a": 1}'
    assert application._encoded(lambda: (204, None, []))[1] is None


def test_open_streams_share_one_poller_and_wake_on_a_write(secured, monkeypatch):
    monkeypatch.setattr(evlet.app, 'STREAM_RECHECK', 30)
    admin = client(secured)
    reads = threading.Semaphore(0)
    latest = secured._latest_event

    def counted():
        try:
            return latest()
        finally:
            reads.release()
    monkeypatch.setattr(secured, '_latest_event', counted)

    async def until(condition, seconds):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        while not condition():
            assert loop.time() < deadline
            await asyncio.sleep(0.02)

    async def run():
        closed = asyncio.Event()
        bodies = [[], []]

        async def receive():
            await closed.wait()
            return {'type': 'http.disconnect'}

        def sender(index):
            async def send(event):
                if event['type'] == 'http.response.body' and b'event: evlet' in event.get('body', b''):
                    bodies[index].append(event['body'])
            return send
        scope = {'type': 'http', 'method': 'GET', 'path': '/api/_events/stream', 'query_string': b'',
                 'headers': [(b'host', b'127.0.0.1:8000'), (b'cookie', admin.cookie.encode())]}
        streams = [asyncio.create_task(secured(dict(scope), receive, sender(index))) for index in range(2)]
        await until(lambda: all(bodies), 5)
        pump = secured._event_pump
        assert pump is not None and secured._event_streams == 2
        # The poller's first read is its baseline; the write comes after it.
        await asyncio.to_thread(reads.acquire, timeout=5)
        await asyncio.to_thread(admin, 'POST', '/api/customer', {'customer_name': 'Woken', 'currency': 'AED'})
        await until(lambda: all(any(b'"customer"' in body for body in items) for items in bodies), 5)
        assert secured._event_pump is pump
        closed.set()
        await asyncio.gather(*streams)
    asyncio.run(run())

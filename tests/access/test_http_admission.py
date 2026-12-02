"""HTTP admission on real SQLite: bounded lanes and queues, cancellation, slow bodies and responses, streams and shutdown."""

import asyncio
import importlib
import json
import logging
import threading

import pytest

from evlet import Application, Database, Model, Registry, Text
from evlet.cli.serve import ManagedRuntime
from support import client

runtime_module = importlib.import_module('evlet.runtime')
HTTPRuntime = runtime_module.HTTPRuntime


class Item(Model):
    title = Text(required=True)


@pytest.fixture
def bounded(tmp_path, monkeypatch):
    """An application whose every lane has one slot; overload reaches its 503 quickly."""
    runtime = HTTPRuntime({name: 1 for name in HTTPRuntime.DEFAULTS})
    runtime.queue_seconds = .05
    monkeypatch.setattr(runtime_module, '_runtime', runtime)
    app = Application(Database(tmp_path / 'data.sqlite3', Registry(Item)))
    app.initialize()
    yield app, runtime
    runtime.close()
    app.database.close()


async def request(app, method='GET', path='/health', body=None, receive=None, send=None, headers=()):
    sent = []

    async def incoming():
        return {'type': 'http.request', 'body': json.dumps(body or {}).encode()}

    async def outgoing(event):
        sent.append(event)
        if send is not None:
            await send(event)
    await app({'type': 'http', 'method': method, 'path': path,
               'headers': [(b'host', b'127.0.0.1:8000'), (b'content-type', b'application/json'), *headers]}, receive or incoming, outgoing)
    return sent


async def until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(.002)


def status(sent):
    return sent[0]['status']


@pytest.fixture
def held_database(bounded):
    """A transaction held open in another thread until release is set."""
    app, _ = bounded
    held, release = threading.Event(), threading.Event()

    def hold():
        with app.database.transaction():
            held.set()
            assert release.wait(5)
    blocker = threading.Thread(target=hold)
    blocker.start()
    assert held.wait(2)
    yield release
    release.set()
    blocker.join(3)


def test_lane_defaults_follow_the_cpu_count():
    small, large = HTTPRuntime.defaults(1), HTTPRuntime.defaults(16)
    assert (small['write'], small['heavy'], small['init']) == (2, 1, 2)
    assert large == HTTPRuntime.DEFAULTS


@pytest.mark.parametrize('name,value', [('EVLET_HTTP_WRITE', '0'), ('EVLET_HTTP_WRITE', '257'), ('EVLET_HTTP_READ', 'many'),
                                        ('EVLET_HTTP_READ_WORKERS', '0'), ('EVLET_HTTP_QUEUE', '-1'), ('EVLET_HTTP_QUEUE', '65'),
                                        ('EVLET_HTTP_QUEUE', 'x'), ('EVLET_HTTP_QUEUE_SECONDS', '0'), ('EVLET_HTTP_BODY_IDLE_SECONDS', '3601'),
                                        ('EVLET_PASSWORD_SLOTS', '9')])
def test_runtime_limits_from_the_environment_are_checked(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        HTTPRuntime()


def test_a_full_lane_queue_refuses_at_once_and_waiters_are_served_in_turn(monkeypatch):
    monkeypatch.setenv('EVLET_HTTP_QUEUE', '1')
    pool = HTTPRuntime({'write': 1})
    lane = pool.lanes['write']
    assert lane.queue == 1

    async def run():
        held = await lane.acquire(5)
        waiter = asyncio.create_task(lane.acquire(5))
        await until(lambda: lane.waiting() == 1)
        with pytest.raises(runtime_module.Busy):
            await lane.acquire(5)
        held.release()
        (await waiter).release()
        assert lane.active() == 0 and lane.waiting() == 0
        # A wait that runs out is Busy too, and leaves the queue.
        held = await lane.acquire(5)
        with pytest.raises(runtime_module.Busy):
            await lane.acquire(0.001)
        assert lane.waiting() == 0
        held.release()
    try:
        asyncio.run(run())
    finally:
        pool.close()


def test_a_cancelled_writer_keeps_its_admission_and_reads_keep_capacity(bounded, held_database):
    app, runtime = bounded

    async def run():
        writer = asyncio.create_task(request(app, 'POST', '/api/item', {'title': 'One'}))
        await until(lambda: bool(app._work.futures))
        writer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await writer
        assert status(await request(app, 'POST', '/api/item', {'title': 'Too many'})) == 503
        assert status(await asyncio.wait_for(request(app, path='/api/item'), 1)) == 200
        assert status(await asyncio.wait_for(request(app), 1)) == 200
        assert len(app._work.futures) == 1 and runtime.lanes['write'].executor._work_queue.qsize() <= 1
        held_database.set()
        await until(lambda: not app._work.futures)
        assert status(await request(app, 'POST', '/api/item', {'title': 'Two'})) == 201
        assert sorted(item.title for item in app.database.list(Item)) == ['One', 'Two']
    asyncio.run(run())


def test_a_stalled_body_holds_no_write_slot_and_times_out_when_idle(bounded):
    app, runtime = bounded
    runtime.body_idle_seconds = .05

    async def run():
        reading = asyncio.Event()

        async def stalled():
            reading.set()
            await asyncio.Future()
        first = asyncio.create_task(request(app, 'POST', '/api/item', receive=stalled))
        await reading.wait()
        # The only write slot stays free while the first body has not arrived.
        assert runtime.lanes['write'].active() == 0
        assert status(await asyncio.wait_for(request(app, 'POST', '/api/item', {'title': 'Other'}), 1)) == 201
        assert status(await asyncio.wait_for(first, 1)) == 408
        assert status(await request(app, 'POST', '/api/item', {'title': 'Recovered'})) == 201
    asyncio.run(run())


def test_a_slow_steady_body_is_accepted_beyond_the_idle_limit(bounded):
    app, runtime = bounded
    runtime.body_idle_seconds = .05
    payload = json.dumps({'title': 'Slow but steady'}).encode()
    chunks = [payload[index:index + 4] for index in range(0, len(payload), 4)]

    async def run():
        sent = iter(range(len(chunks)))

        async def dribble():
            index = next(sent)
            await asyncio.sleep(.02)  # Each gap within the idle limit, the whole body well beyond it.
            return {'type': 'http.request', 'body': chunks[index], 'more_body': index < len(chunks) - 1}
        started = asyncio.get_running_loop().time()
        response = await request(app, 'POST', '/api/item', receive=dribble)
        assert asyncio.get_running_loop().time() - started > 2 * runtime.body_idle_seconds
        assert status(response) == 201
    asyncio.run(run())
    assert [item.title for item in app.database.list(Item)] == ['Slow but steady']


def test_a_full_lane_queues_then_refuses_with_retry_after(bounded):
    app, runtime = bounded
    held, release = threading.Event(), threading.Event()
    original = app._dispatch

    def gated(scope, body):
        if body and body.get('title') == 'Hold':
            held.set()
            assert release.wait(5)
        return original(scope, body)
    app._dispatch = gated

    async def run():
        first = asyncio.create_task(request(app, 'POST', '/api/item', {'title': 'Hold'}))
        await until(held.is_set)
        rejected = await request(app, 'POST', '/api/item', {'title': 'Refused'})
        assert status(rejected) == 503 and (b'retry-after', b'1') in rejected[0]['headers']
        runtime.queue_seconds = 3
        queued = asyncio.create_task(request(app, 'POST', '/api/item', {'title': 'Queued'}))
        await until(lambda: runtime.lanes['write'].waiting() == 1)
        release.set()
        assert status(await first) == 201
        assert status(await asyncio.wait_for(queued, 2)) == 201
        assert runtime.lanes['write'].active() == 0 and runtime.lanes['write'].waiting() == 0
    try:
        asyncio.run(run())
    finally:
        release.set()
    assert sorted(item.title for item in app.database.list(Item)) == ['Hold', 'Queued']


def test_a_slow_response_retains_its_admission(bounded):
    app, _ = bounded

    async def run():
        sending, release = asyncio.Event(), asyncio.Event()

        async def stalled(event):
            if event['type'] == 'http.response.body':
                sending.set()
                await release.wait()
        first = asyncio.create_task(request(app, path='/api/item', send=stalled))
        await sending.wait()
        assert status(await request(app, path='/api/item')) == 503
        # The health probe has its own lane.
        assert status(await request(app)) == 200
        release.set()
        await first
    asyncio.run(run())


def test_shutdown_waits_for_cancelled_sqlite_work(bounded, held_database, monkeypatch):
    app, _ = bounded
    closed = threading.Event()
    original = app.database.close

    def close():
        assert not app._work.futures
        original()
        closed.set()
    monkeypatch.setattr(app.database, 'close', close)

    async def run():
        writer = asyncio.create_task(request(app, 'POST', '/api/item', {'title': 'Commit before close'}))
        await until(lambda: bool(app._work.futures))
        writer.cancel()
        await asyncio.gather(writer, return_exceptions=True)
        sent = []

        async def receive():
            return {'type': 'lifespan.shutdown'}

        async def send(event):
            sent.append(event)
        shutdown = asyncio.create_task(app({'type': 'lifespan'}, receive, send))
        await asyncio.sleep(.03)
        assert not closed.is_set() and not shutdown.done()
        assert status(await request(app)) == 503
        held_database.set()
        await asyncio.wait_for(shutdown, 2)
        assert closed.is_set() and sent == [{'type': 'lifespan.shutdown.complete'}]
    asyncio.run(run())


def test_request_logs_carry_a_bounded_id_and_no_raw_path(bounded, caplog):
    app, runtime = bounded
    runtime.log_requests = True
    with caplog.at_level(logging.INFO, logger='evlet.http'):
        sent = asyncio.run(request(app, path='/api/secret-user-value'))
    request_id = dict(sent[0]['headers'])[b'x-request-id'].decode()
    assert len(request_id) == 32 and int(request_id, 16) >= 0
    record = next(row for row in caplog.records if row.name == 'evlet.http')
    assert record.request_id == request_id and record.http_route == '/api/{unknown}'
    assert record.http_status == 404 and record.duration_ms >= 0
    assert 'secret-user-value' not in str(record.__dict__)


def test_streams_are_admitted_but_do_not_park_read_workers(bounded, secured):
    _, runtime = bounded
    headers = [(b'cookie', client(secured, 'editor').cookie.encode())]

    async def run():
        first_page, disconnect = asyncio.Event(), asyncio.Event()

        async def receive():
            await disconnect.wait()
            return {'type': 'http.disconnect'}

        async def send(event):
            if event['type'] == 'http.response.body':
                first_page.set()
        stream = asyncio.create_task(request(secured, path='/api/_events/stream', receive=receive, send=send, headers=headers))
        try:
            await asyncio.wait_for(first_page.wait(), 2)
            assert runtime.lanes['stream'].active() == 1 and not secured._work.futures
            assert status(await request(secured, path='/api/_events/stream', headers=headers)) == 503
            assert status(await request(secured, path='/api/customer', headers=headers)) == 200
            assert status(await request(secured)) == 200
        finally:
            disconnect.set()
            await asyncio.wait_for(stream, 2)
        assert runtime.lanes['stream'].active() == 0
    asyncio.run(run())


def test_a_stream_finishes_promptly_when_the_application_stops(secured):
    cookie = client(secured).cookie

    async def check():
        events = asyncio.Queue()
        events.put_nowait({'type': 'http.request', 'body': b''})
        ready = asyncio.Event()
        sent = []

        async def send(message):
            sent.append(message)
            if message['type'] == 'http.response.body' and message.get('more_body'):
                ready.set()
        scope = {'type': 'http', 'method': 'GET', 'path': '/api/_events/stream',
                 'headers': [(b'host', b'127.0.0.1:8000'), (b'cookie', cookie.encode())]}
        task = asyncio.create_task(secured(scope, events.get, send))
        await asyncio.wait_for(ready.wait(), 2)
        secured.stop()
        await asyncio.wait_for(task, 0.5)
        assert sent[0]['status'] == 200 and sent[-1]['more_body'] is False
    asyncio.run(check())


@pytest.mark.parametrize('cancel_queued', [False, True])
def test_a_read_burst_has_a_bounded_queue_and_an_independent_probe(bounded, http_capacity, monkeypatch, cancel_queued):
    app, _ = bounded
    # Eight read threads whatever this host's CPU count.
    monkeypatch.setenv('EVLET_HTTP_READ_WORKERS', '8')
    http_capacity(read=32)
    runtime = runtime_module.runtime()
    assert runtime.lanes['read'].workers == 8
    release, entered, lock = threading.Event(), [], threading.Lock()
    original = app._dispatch

    def gated(scope, body):
        if scope['path'] == '/api/item':
            with lock:
                entered.append(1)
            assert release.wait(5)
        return original(scope, body)
    monkeypatch.setattr(app, '_dispatch', gated)

    async def run():
        readers = [asyncio.create_task(request(app, path='/api/item')) for _ in range(32)]
        try:
            await until(lambda: len(app._work.futures) == 32 and len(entered) == 8)
            runtime.queue_seconds = .05
            assert runtime.lanes['read'].active() == 32 and runtime.lanes['read'].executor._work_queue.qsize() == 24
            assert status(await request(app, path='/api/item')) == 503
            assert status(await asyncio.wait_for(request(app), 1)) == 200
            if cancel_queued:
                # A cancelled waiter's work still holds its slot until it runs.
                readers[-1].cancel()
                await asyncio.gather(readers[-1], return_exceptions=True)
                assert runtime.lanes['read'].active() == 32
                assert status(await request(app, path='/api/item')) == 503
            release.set()
            results = await asyncio.gather(*readers, return_exceptions=True)
            assert sum(isinstance(row, list) and status(row) == 200 for row in results) == 32 - int(cancel_queued)
            await until(lambda: not app._work.futures)
            assert len(entered) == 32 and runtime.lanes['read'].active() == 0
            assert status(await request(app, path='/api/item')) == 200
        finally:
            release.set()
            await asyncio.gather(*readers, return_exceptions=True)
    asyncio.run(run())


def test_a_restarted_application_refuses_a_body_from_the_previous_generation(bounded):
    app, _ = bounded

    async def run():
        receiving, release = asyncio.Event(), asyncio.Event()

        async def old_body():
            receiving.set()
            await release.wait()
            return {'type': 'http.request', 'body': b'{"title":"Old request"}'}
        old = asyncio.create_task(request(app, 'POST', '/api/item', receive=old_body))
        await receiving.wait()
        app.stop()
        await app._work.drain()
        app._work.start()
        release.set()
        assert status(await old) == 503
        assert app.database.count(Item) == 0
        assert status(await request(app, 'POST', '/api/item', {'title': 'New request'})) == 201
    asyncio.run(run())


def test_disabled_stream_shapes_use_normal_dispatch(bounded, secured):
    app, _ = bounded
    for path in ('/api/_events/stream', '/api/_eva/runs/1/stream'):
        assert status(asyncio.run(request(app, path=path))) == 404
    # An authenticated app still asks for a sign-in on unavailable Eva routes.
    assert status(asyncio.run(request(secured, path='/api/_eva/runs/1/stream'))) == 401


def test_a_wrong_health_method_does_not_reserve_the_probe_while_its_body_waits(bounded):
    app, runtime = bounded

    async def run():
        read_body = False

        async def stalled():
            nonlocal read_body
            read_body = True
            await asyncio.Future()
        invalid = asyncio.create_task(request(app, 'POST', '/health', receive=stalled))
        try:
            await asyncio.sleep(0)
            assert status(await asyncio.wait_for(request(app), 1)) == 200
            assert status(await asyncio.wait_for(invalid, 1)) == 405
            assert not read_body and runtime.lanes['probe'].active() == 0
        finally:
            invalid.cancel()
            await asyncio.gather(invalid, return_exceptions=True)
    asyncio.run(run())


def test_stalled_bodies_do_not_block_writes_to_another_application(tmp_path, http_capacity):
    http_capacity()  # The default write lane, shared by every application in the process.
    apps = [Application(Database(tmp_path / f'{name}.sqlite3', Registry(Item))) for name in ('slow', 'other')]
    for app in apps:
        app.initialize()
    slow, other = apps

    async def run():
        stalled, started = asyncio.Event(), []

        async def never():
            started.append(1)
            await stalled.wait()
            return {'type': 'http.disconnect'}
        # Four clients that started a sign-in or create and stopped sending its body.
        held = [asyncio.create_task(request(slow, 'POST', path, receive=never)) for path in ('/api/auth/login', '/api/item', '/api/item', '/api/item')]
        await until(lambda: len(started) == 4)
        try:
            assert status(await asyncio.wait_for(request(other, 'POST', '/api/item', {'title': 'Other app'}), 1)) == 201
            assert status(await asyncio.wait_for(request(slow, 'POST', '/api/item', {'title': 'Same app'}), 1)) == 201
        finally:
            stalled.set()
            await asyncio.gather(*held, return_exceptions=True)
    try:
        asyncio.run(run())
    finally:
        for app in apps:
            app.database.close()


@pytest.mark.parametrize('debug', [False, True])
def test_expected_runtime_startup_errors_trace_only_in_debug(debug, caplog):
    def factory():
        raise ValueError('notes differs from apps.lock')

    async def check():
        sent = []

        async def receive():
            return {'type': 'lifespan.startup'}

        async def send(message):
            sent.append(message)
        await ManagedRuntime(factory, debug=debug)({'type': 'lifespan'}, receive, send)
        assert sent == [{'type': 'lifespan.startup.failed', 'message': 'notes differs from apps.lock'}]
    asyncio.run(check())
    assert bool(caplog.records[-1].exc_info) is debug

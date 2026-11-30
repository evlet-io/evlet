"""Record events: transactional publishing, filtered replay, retention and the live stream."""

import asyncio
import json

import pytest

from evlet import EventStore, Policy, Rule, User
from examples.playground.models import Customer
from support import client, http


def test_events_publish_with_their_transaction_and_replay_from_a_cursor(secured):
    admin = client(secured)
    assert admin('GET', '/api/_events')[1]['cursor'] == '0'
    customer = admin('POST', '/api/customer', {'customer_name': 'Visible'})[1]
    page = admin('GET', '/api/_events?cursor=0')[1]
    assert page['items'] == [{'model': 'customer', 'id': customer['id'], 'deleted': False}]
    assert len(page['cursor']) == 48
    assert admin('GET', '/api/_events?cursor=' + page['cursor'])[1]['items'] == []
    with pytest.raises(RuntimeError):
        with secured.database.transaction() as tx:
            secured.business.events.publish(tx, Customer, 1)
            raise RuntimeError('rollback')
    assert admin('GET', '/api/_events?cursor=' + page['cursor'])[1]['items'] == []
    assert http(secured, 'GET', '/api/_events')[0] == 401
    assert admin('GET', '/api/_events?cursor=bad')[0] == 422
    assert admin('GET', '/api/_events?cursor=0&cursor=0')[0] == 422


def test_events_never_show_hidden_rows_fields_or_deleted_rows_out_of_scope(secured):
    admin = client(secured)
    visible = admin('POST', '/api/customer', {'customer_name': 'visible', 'notes': 'secret'})[1]
    admin('POST', '/api/customer', {'customer_name': 'hidden', 'notes': 'secret'})
    secured.business.policy = Policy(secured.registry, rules={('viewer', Customer): Rule(
        ('read',), read_fields=('customer_name',), scope=lambda user: {'customer_name': 'visible'})})
    viewer = client(secured, 'viewer')
    page = viewer('GET', '/api/_events?cursor=0')[1]
    assert page['items'] == [{'model': 'customer', 'id': visible['id'], 'deleted': False}]
    assert 'secret' not in json.dumps(page) and 'hidden' not in json.dumps(page)
    etag = admin('GET', f"/api/customer/{visible['id']}")[2][b'etag']
    assert admin('DELETE', f"/api/customer/{visible['id']}", headers={b'if-match': etag})[0] == 204
    assert viewer('GET', '/api/_events?cursor=' + page['cursor'])[1]['items'] == []
    assert admin('GET', '/api/_events?cursor=' + page['cursor'])[1]['items'][0]['deleted'] is True


def test_a_cursor_older_than_retention_resets(secured):
    events = EventStore(secured.database, retention=100)
    secured.database.create(Customer, customer_name='One')
    with secured.database.transaction() as tx:
        old = events.publish(tx, Customer, 1)
        for _ in range(101):
            events.publish(tx, Customer, 1)
    admin = User(1, 'admin', 'admin')
    page = events.page(admin, secured.business.policy, after=old)
    assert page['reset'] and page['items'] == []
    assert events.page(admin, secured.business.policy, after='0')['reset']


def stream(app, cookie, on_send, **scope):
    """Run GET /api/_events/stream until the server closes it; returns what it sent."""
    async def run():
        sent, blocker = [], asyncio.Event()

        async def receive():
            await blocker.wait()
            return {'type': 'http.disconnect'}

        async def send(event):
            sent.append(event)
            on_send(event)
        request = {'type': 'http', 'method': 'GET', 'path': '/api/_events/stream', 'query_string': b'',
                   'headers': [(b'host', b'127.0.0.1:8000'), (b'cookie', cookie.encode())], **scope}
        await asyncio.wait_for(app(request, receive, send), timeout=5)
        return sent
    return asyncio.run(run())


@pytest.fixture
def quick_recheck(monkeypatch):
    # An idle stream rereads its page (and so its session) every STREAM_RECHECK seconds.
    import evlet.app
    monkeypatch.setattr(evlet.app, 'STREAM_RECHECK', 0.05)


def test_the_stream_closes_when_its_session_is_revoked(secured, quick_recheck):
    admin = client(secured)

    def revoke(event):
        if event['type'] == 'http.response.body' and event.get('more_body') and b'event: evlet' in event['body']:
            with secured.database.transaction() as tx:
                tx.connection.execute('DELETE FROM evlet_sessions')
    sent = stream(secured, admin.cookie, revoke)
    assert sent[0]['status'] == 200
    assert any(b'event: unavailable' in event.get('body', b'') for event in sent)
    assert sent[-1]['more_body'] is False


def test_the_stream_closes_when_its_tenant_is_disabled(secured, quick_recheck):
    admin = client(secured)
    assert http(secured, 'GET', '/api/_events/stream', headers={b'host': b'evil.test'})[0] == 403
    active = [True]

    def disable(event):
        if event['type'] == 'http.response.body':
            active[0] = False
    sent = stream(secured, admin.cookie, disable, **{'evlet.tenant_active': lambda: active[0]})
    assert any(b'event: unavailable' in event.get('body', b'') for event in sent)

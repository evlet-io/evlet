"""Request hardening: repeated security headers, DNS rebinding without auth, concurrent writers, and hidden child rows."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from evlet import Application, Database, Integer, LocalAuth, Model, Policy, Registry, Rule
from examples.playground.models import ProjectTask, registry
from support import client, http


@pytest.fixture(scope='module')
def plain(tmp_path_factory):
    database = Database(tmp_path_factory.mktemp('headers') / 'headers.sqlite3', Registry())
    app = Application(database, auth=LocalAuth(database, origins=['http://127.0.0.1:8000'], secure_cookies=False))
    app.initialize()
    yield app
    database.close()


@pytest.mark.parametrize('header', [b'host', b'origin', b'cookie', b'x-csrf-token', b'x-evlet-request', b'sec-fetch-site'])
def test_repeated_security_headers_are_refused_before_authentication(plain, header):
    async def run():
        sent = []

        async def receive():
            return {'type': 'http.request'}

        async def send(event):
            sent.append(event)
        headers = [(header, b'first'), (header, b'second')] + ([] if header == b'host' else [(b'host', b'127.0.0.1:8000')])
        await plain({'type': 'http', 'method': 'GET', 'path': '/api/auth/session', 'headers': headers}, receive, send)
        return sent
    events = asyncio.run(run())
    assert events[0]['status'] == 403 and json.loads(events[1]['body'])['error'] == 'Repeated security header'


def test_an_application_without_auth_refuses_rebinding_before_database_access(database):
    app = Application(database)
    attacker = {b'host': b'attacker.example', b'origin': b'http://attacker.example'}
    for method, path, body in [('GET', '/api/customer', None), ('POST', '/api/customer', {'customer_name': 'No'})]:
        assert http(app, method, path, body, headers=attacker)[0] == 403
    assert http(app, 'GET', '/api/customer', headers={b'origin': b'http://attacker.example'})[0] == 403
    assert http(app, 'POST', '/api/customer', {'customer_name': 'Allowed'})[0] == 201
    custom = Application(database, hosts=['development.example'])
    assert http(custom, 'GET', '/api/customer', headers={b'host': b'development.example', b'origin': b'http://development.example'})[0] == 200


def test_fifty_concurrent_writers_lose_no_read_modify_write_update(tmp_path):
    class Counter(Model):
        value = Integer(default=0)
    database = Database(tmp_path / 'counter.sqlite3', Registry(Counter))
    database.initialize()
    record = database.create(Counter)

    def increment(_):
        with database.transaction() as tx:
            tx.update(Counter, record.id, value=tx.get(Counter, record.id).value + 1)
    with ThreadPoolExecutor(max_workers=50) as pool:
        list(pool.map(increment, range(200)))
    assert database.get(Counter, record.id).value == 200
    database.close()


def test_a_scoped_child_edit_keeps_hidden_children(secured):
    editor = client(secured, 'editor')
    parent = editor('POST', '/api/project', {'title': 'Rows', 'children': {'tasks': [{'title': 'Visible', 'done': True},
                                                                                     {'title': 'Hidden', 'done': False}]}})[1]
    secured.business.policy = Policy(registry, rules={('editor', ProjectTask): Rule(('read', 'create', 'update', 'delete'), scope=lambda user: {'done': True})})
    path = f"/api/project/{parent['id']}"
    visible = editor('GET', path)[1]['children']['tasks'][0]
    assert editor('PATCH', path, {'children': {'tasks': [{'id': visible['id'], 'title': 'Edited', 'done': True}]}})[0] == 200
    assert secured.database.count(ProjectTask) == 2
    hidden = next(row for row in secured.database.list(ProjectTask) if not row.done)
    assert hidden.title == 'Hidden'
    assert editor('PATCH', path, {'children': {'tasks': [{'id': hidden.id, 'title': 'Forbidden'}]}})[0] == 422
    assert secured.database.get(ProjectTask, hidden.id).title == 'Hidden'

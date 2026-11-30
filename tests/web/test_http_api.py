"""The generic model API over ASGI: CRUD, error answers, body limits, lifespan and database failures."""

import json

import pytest

from evlet import Application, CreateModel, Database, Migration, Model, Registry, Text
from examples.playground.models import Customer, registry
from support import http
from support_web import asgi


def request(app, method, path, data=None, *, body=None, content_type=b'application/json', chunks=None):
    route, _, query = path.partition('?')
    pieces = chunks if chunks is not None else [json.dumps(data).encode() if body is None else body]
    events = [{'type': 'http.request', 'body': piece, 'more_body': index < len(pieces) - 1} for index, piece in enumerate(pieces)]
    sent = asgi(app, {'type': 'http', 'method': method, 'path': route, 'query_string': query.encode(),
                      'headers': [(b'host', b'localhost'), (b'content-type', content_type)]}, events)
    content = b''.join(event.get('body', b'') for event in sent[1:])
    return sent[0]['status'], json.loads(content) if content else None, dict(sent[0]['headers'])


def test_customer_invoice_and_payment_round_trip(application):
    assert request(application, 'GET', '/health')[:2] == (200, {'status': 'ok'})
    status, schema, _ = request(application, 'GET', '/api/schema')
    assert status == 200 and {'customer', 'invoice', 'payment', 'project', 'projecttask'} <= {model['name'] for model in schema['models']}
    status, customer, headers = request(application, 'POST', '/api/customer', {'customer_name': 'Studio'})
    assert status == 201 and headers[b'location'] == f'/api/customer/{customer["id"]}'.encode()
    status, invoice, _ = request(application, 'POST', '/api/invoice', {'customer': customer['id'], 'reference': 'INV-1', 'total': '19.95'})
    assert status == 201 and invoice['total'] == '19.95'
    status, payment, _ = request(application, 'POST', '/api/payment', {'invoice': invoice['id'], 'reference': 'PAY-1', 'amount': '19.95'})
    assert status == 201 and payment['invoice'] == invoice['id']
    status, read, headers = request(application, 'GET', f'/api/payment/{payment["id"]}')
    assert read == payment and headers[b'x-content-type-options'] == b'nosniff' and headers[b'cache-control'] == b'no-store'
    assert request(application, 'GET', '/api/customer?limit=1&offset=0')[1]['items'] == [customer]


@pytest.mark.parametrize('method,path,data,status', [
    ('GET', '/assets/missing.js', None, 404),
    ('GET', '/api/missing', None, 404),
    ('GET', '/api/customer/99', None, 404),
    ('GET', '/api/customer/no', None, 404),
    ('DELETE', '/api/customer/1', None, 404),
    ('PUT', '/api/customer', None, 405),
    ('POST', '/health', {}, 405),
    ('POST', '/api/customer', {}, 422),
    ('POST', '/api/customer', {'customer_name': 'A', 'model': 'fake'}, 422),
    ('POST', '/api/customer', [], 422),
    ('POST', '/api/invoice', {'customer': 99, 'reference': 'A', 'total': '1.00'}, 409),
    ('GET', '/api/customer?limit=0', None, 422),
    ('GET', '/api/customer?limit=101', None, 422),
    ('GET', '/api/customer?offset=-1', None, 422),
    ('GET', '/api/customer?offset=words', None, 422),
    ('GET', '/api/customer?limit=1&limit=2', None, 422),
    ('GET', '/api/customer?filter=anything', None, 422),
])
def test_errors_are_json_with_their_status(application, method, path, data, status):
    actual, payload, headers = request(application, method, path, data)
    assert actual == status and 'error' in payload
    assert headers[b'content-type'].startswith(b'application/json')
    assert (b'allow' in headers) == (status == 405)
    assert headers[b'x-content-type-options'] == b'nosniff' and headers[b'cache-control'] == b'no-store'


def test_bodies_are_validated_bounded_and_may_arrive_in_chunks(application):
    status, error, _ = request(application, 'POST', '/api/customer', {'customer_name': ''})
    assert status == 422 and 'customer_name' in error['fields']
    for raw in (b'{', b'{"customer_name": NaN}', b'\xff', b'[' * 2000):
        assert request(application, 'POST', '/api/customer', body=raw)[0] == 400
    assert request(application, 'POST', '/api/customer', body=b'x' * 65537)[0] == 413
    assert request(application, 'POST', '/api/customer', {}, content_type=b'text/plain')[0] == 415
    status, record, _ = request(application, 'POST', '/api/customer', chunks=[b'{"customer_name":', b'"Chunked"}'])
    assert status == 201 and record['customer_name'] == 'Chunked'


def test_lifespan_creates_the_database_and_shutdown_refuses_new_work(tmp_path, monkeypatch):
    from examples.playground.app import create_app
    from examples.playground.migrate import migrations
    path = tmp_path / 'nested' / 'playground.sqlite3'
    monkeypatch.setenv('EVLET_DATABASE', str(path))
    app = create_app()
    sent = asgi(app, {'type': 'lifespan'}, [{'type': 'lifespan.startup'}, {'type': 'lifespan.shutdown'}])
    assert sent == [{'type': 'lifespan.startup.complete'}, {'type': 'lifespan.shutdown.complete'}]
    assert path.is_file()
    assert http(app, 'POST', '/api/customer', {'customer_name': 'Ready'})[0] == 503
    ready = app.database.create(Customer, customer_name='Ready')

    class Note(Model):
        message = Text()
    # Table rows are registered through their document, not on their own.
    owned = {child.model for child in registry.children}
    target = Database(path, Registry(*(model for model in registry.models.values() if model not in owned), Note))
    assert target.migrate([*migrations, Migration('9999_notes', CreateModel(Note))]) == ['9999_notes']
    assert target.get(Customer, ready.id).customer_name == 'Ready'
    target.close()


def test_an_unreachable_database_answers_503(tmp_path):
    app = Application(Database(tmp_path / 'missing' / 'db.sqlite3', registry))
    assert request(app, 'GET', '/health')[:2] == (503, {'error': 'Database temporarily unavailable'})

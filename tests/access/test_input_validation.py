"""Input validation on the HTTP API: extreme numbers, invalid Unicode keys, NUL text, operator-named fields and stored rows."""

import json
from urllib.parse import urlencode

import pytest

from evlet import Database, Integer, Model, Registry, Text, ValidationError, validate
from support import http
from support_billing import Customer, Invoice, database  # noqa: F401

EXTREMES = ['1e999999999', '-1e999999999']


def call(app, method, path, data=None):
    # No host or request header: the application has no auth, so it serves localhost directly.
    return http(app, method, path, data, headers={b'host': b'localhost'})


def healthy(app):
    return call(app, 'GET', '/health')[:2] == (200, {'status': 'ok'})


@pytest.mark.parametrize('field', ['total', 'tax_rate'])
@pytest.mark.parametrize('amount', EXTREMES)
def test_extreme_decimals_are_field_errors_in_create_update_and_filters(application, database, field, amount):
    customer = database.create(Customer, customer_name='Decimal check')
    values = {'customer': customer.id, 'reference': 'VALID', 'total': '12.50'}
    status, payload, headers = call(application, 'POST', '/api/invoice', {**values, field: amount})
    assert status == 422 and field in payload['fields'] and headers[b'content-type'].startswith(b'application/json')
    assert database.list(Invoice) == []
    invoice = database.create(Invoice, **values)
    status, payload, _ = call(application, 'PATCH', f'/api/invoice/{invoice.id}', {field: amount})
    assert status == 422 and field in payload['fields']
    assert database.get(Invoice, invoice.id).to_dict() == invoice.to_dict()
    status, payload, _ = call(application, 'GET', '/api/invoice?' + urlencode({'filters': json.dumps({field + '__gte': amount})}))
    assert status == 422 and 'error' in payload
    assert healthy(application)


@pytest.mark.parametrize('key', ['\ud800', '\udfff', 'invalid\ud800name'])
def test_an_invalid_unicode_key_is_an_unknown_field(application, database, key):
    status, payload, headers = call(application, 'POST', '/api/customer', {'customer_name': 'Unicode check', key: 1})
    assert status == 422 and payload['fields'][key] == 'Unknown field' and headers[b'content-type'].startswith(b'application/json')
    assert database.list(Customer) == []
    customer = database.create(Customer, customer_name='Keep this name')
    status, payload, _ = call(application, 'PATCH', f'/api/customer/{customer.id}', {'customer_name': 'Changed', key: 1})
    assert status == 422 and payload['fields'][key] == 'Unknown field'
    assert database.get(Customer, customer.id).customer_name == 'Keep this name'
    assert healthy(application)


def test_valid_unicode_round_trips(application):
    name = 'مقهى دبي ☕'
    status, customer, _ = call(application, 'POST', '/api/customer', {'customer_name': name})
    assert status == 201 and customer['customer_name'] == name and customer['title'] == name
    assert call(application, 'GET', f"/api/customer/{customer['id']}")[1] == customer


def test_text_refuses_nul():
    with pytest.raises(ValueError, match='NUL'):
        Text().clean('before\0after')


def test_fields_named_like_operators_can_be_filtered(tmp_path):
    record = type('Named', (Model,), {'gt': Text(), 'contains': Text()})
    database = Database(tmp_path / 'names.sqlite3', Registry(record))
    database.initialize()
    saved = database.create(record, gt='x', contains='abc')
    assert database.list(record, filters={'gt': 'x', 'contains': 'abc'})[0].id == saved.id
    assert database.list(record, filters={'contains__contains': 'b'})[0].id == saved.id
    database.close()


def test_stored_rows_stay_readable_and_repairable_after_validation_tightens(tmp_path):
    path = tmp_path / 'stored.sqlite3'
    original = type('Stock', (Model,), {'qty': Integer()})
    database = Database(path, Registry(original))
    database.initialize()
    item = database.create(original, qty=-5)
    database.close()

    def nonnegative(value):
        if value < 0:
            raise ValueError('Use a nonnegative quantity')

    @validate
    def check(self):
        if self.qty < 0:
            raise ValidationError({'qty': 'Use a nonnegative quantity'})
    revised = type('Stock', (Model,), {'qty': Integer(validator=nonnegative), 'check': check})
    database = Database(path, Registry(revised))
    database.initialize()
    assert database.get(revised, item.id).qty == -5 and database.list(revised)[0].qty == -5
    with pytest.raises(ValidationError):
        database.update(revised, item.id, qty=-1)
    assert database.update(revised, item.id, qty=1).qty == 1
    database.close()

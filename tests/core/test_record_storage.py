"""Records on real SQLite: field types round trip, validation on partial updates, links, rollback, filters and the HTTP forms."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timezone
from decimal import Decimal as D, localcontext
import json
from urllib.parse import quote, urlencode

import pytest

from evlet import (AddField, AddIndex, AnyLink, Boolean, ConflictError, Currency, Database, Date, DateTime, Decimal, Duration,
                   Email, Integer, LongText, Migration, Model, NotFoundError, Percent, Phone, Ref, Registry, RenameField, Rule,
                   SchemaError, Select, Tags, Text, Time, URL, ValidationError, validate)
from evlet.identity import RecordId, encode
from support import client, http
from support_billing import Customer, Invoice, Payment, database  # noqa: F401
from support_core import ALL


class Example(Model):
    active = Boolean(default=True, required=True)
    day = Date(default=date.today)
    recorded = DateTime()
    ratio = Decimal(scale=4)
    status = Select(['draft', 'sent'], default='draft')
    email = Email()
    website = URL()
    notes = LongText()


class Contact(Model):
    title = Text(default='')
    phone = Phone()
    share = Percent()
    opens = Time()
    spent = Duration()
    labels = Tags()
    about = AnyLink()
    price = Currency(currency='AED')
    code = Text(default='USD')
    local = Currency(currency='code')


def test_field_types_round_trip_and_filter(tmp_path):
    db = Database(tmp_path / 'fields.sqlite3', Registry(Example))
    db.initialize()
    record = db.create(Example, day='2024-02-29', recorded='2026-10-28T12:00:00+04:00',
                       ratio='0.1234', email='a@example.test', website='https://example.test/a', notes='x' * 1000)
    assert record.day == date(2024, 2, 29)
    assert record.recorded == datetime(2026, 10, 28, 8, tzinfo=timezone.utc)
    assert record.to_dict()['recorded'] == '2026-10-28T08:00:00.000000Z' and record.to_dict()['ratio'] == '0.1234'
    assert db.get(Example, record.id).active is True and Example().day == date.today()
    assert db.list(Example, filters={'ratio__gt': '0.12', 'active': True})[0].id == record.id
    db.update(Example, record.id, active=False, email=None)
    assert db.get(Example, record.id).email is None


def test_newer_field_types_store_and_filter(tmp_path):
    database = Database(tmp_path / 'types.sqlite3', Registry(Contact))
    database.initialize()
    other = database.create(Contact, title='Target')
    first = database.create(Contact, title='A', phone='+44 20 7946 0000', share='12.5', opens='09:00', spent='PT2H',
                            labels=['vip', 'north'], about={'model': 'contact', 'id': other.id}, price='10.00')
    database.create(Contact, title='B', share='50', opens='14:30:00', spent=600, labels=['north'])
    assert database.get(Contact, first.id).to_dict() | {'id': 0} == {
        'id': 0, 'name': None, 'title': 'A', 'phone': '+442079460000', 'share': '12.50', 'opens': '09:00:00', 'spent': 'PT2H',
        'labels': ['vip', 'north'], 'about': {'model': 'contact', 'id': other.id}, 'price': '10.00', 'code': 'USD', 'local': None}

    def names(**filters):
        return sorted(record.title for record in database.list(Contact, filters=filters))
    assert names(labels__contains='north') == ['A', 'B'] and names(labels__contains='vip') == ['A'] and names(labels__contains='nort') == []
    assert names(about={'model': 'contact', 'id': other.id}) == ['A'] and names(about__isnull=True) == ['B', 'Target']
    assert names(spent__gte='PT1H') == ['A'] and names(spent__lt=3600) == ['B']
    assert names(opens__lt='12:00') == ['A'] and names(share__gt='20') == ['B'] and names(phone__startswith='+44') == ['A']
    with pytest.raises(ValidationError):
        database.list(Contact, filters={'about__contains': 'x'})
    with pytest.raises(ValidationError):
        database.list(Contact, order_by=('about',))
    with pytest.raises(ValidationError, match='does not exist'):
        database.create(Contact, about={'model': 'contact', 'id': 999})
    with pytest.raises(ValidationError, match='registered model'):
        database.update(Contact, first.id, about={'model': 'nothing', 'id': 1})
    assert database.update(Contact, first.id, about=None, labels=[]).to_dict()['labels'] == []
    with database._connection() as connection:
        columns = {row[1] for row in connection.execute('PRAGMA table_info(contact)')}
    assert {'about_model', 'about_id'} <= columns and 'about' not in columns


def test_newer_field_types_are_added_by_migration(tmp_path):
    class Contact(Model):
        title = Text(default='')
    path = tmp_path / 'add.sqlite3'
    database = Database(path, Registry(Contact), migrations=[])
    database.initialize()
    database.create(Contact, title='Existing')
    database.close()

    class Contact(Model):  # noqa: F811 - the upgraded definition
        title = Text(default='')
        phone = Phone()
        share = Percent(default='5')
        opens = Time()
        spent = Duration(default=0)
        labels = Tags()
        about = AnyLink()
    migration = Migration('0001_types', AddField('contact', 'phone', Phone()), AddField('contact', 'share', Percent(default='5')),
                          AddField('contact', 'opens', Time()), AddField('contact', 'spent', Duration(default=0)),
                          AddField('contact', 'labels', Tags()), AddField('contact', 'about', AnyLink()))
    upgraded = Database(path, Registry(Contact), migrations=[migration])
    upgraded.migrate([migration])
    record = upgraded.list(Contact)[0]
    assert record.to_dict() | {'id': 0} == {'id': 0, 'name': None, 'title': 'Existing', 'phone': None, 'share': '5.00', 'opens': None,
                                            'spent': 'PT0S', 'labels': None, 'about': None}
    assert upgraded.update(Contact, record.id, about={'model': 'contact', 'id': record.id}, labels=['a']).to_dict()['about'] == {
        'model': 'contact', 'id': record.id}
    with pytest.raises(SchemaError, match='null backfill'):
        AddField('contact', 'other', AnyLink(), backfill={'model': 'contact', 'id': 1}).apply(None)


def test_renaming_an_any_link_renames_both_columns(tmp_path):
    class Card(Model):
        storage_name = 'card'
        label = Text(default='', index=True)
        about = AnyLink()
    base = Migration('0000', AddIndex('card', 'label'))
    path = tmp_path / 'rename.sqlite3'
    database = Database(path, Registry(Card), migrations=[base])
    database.initialize()
    first = database.create(Card, label='a')
    database.update(Card, first.id, about={'model': 'card', 'id': first.id})
    database.close()

    class Card(Model):  # noqa: F811
        storage_name = 'card'
        label = Text(default='', index=True)
        target = AnyLink()
    steps = [base, Migration('0001', RenameField('card', 'about', 'target'))]
    renamed = Database(path, Registry(Card), migrations=steps)
    renamed.migrate(steps)
    assert renamed.get(Card, first.id).to_dict()['target'] == {'model': 'card', 'id': first.id}


def test_validators_run_on_partial_updates(tmp_path):
    def reject_reserved(value):
        if value == 'reserved':
            raise ValueError('Reserved name')

    class Booking(Model):
        title = Text(required=True, validator=reject_reserved)
        start = Date(required=True)
        end = Date(required=True)

        @validate
        def ordered(self):
            if self.end < self.start:
                raise ValidationError({'end': 'End precedes start'})
    db = Database(tmp_path / 'rules.sqlite3', Registry(Booking))
    db.initialize()
    booking = db.create(Booking, title='One', start='2026-10-01', end='2026-10-02')
    with pytest.raises(ValidationError):
        db.update(Booking, booking.id, end='2026-09-30')
    with pytest.raises(ValidationError):
        db.update(Booking, booking.id, title='reserved')
    assert db.get(Booking, booking.id).end == date(2026, 10, 2)
    assert db.update(Booking, booking.id, title='Two').start == booking.start


def test_links_restrict_deletes_and_a_failed_transaction_rolls_back(database):
    customer = database.create(Customer, customer_name='Original')
    invoice = database.create(Invoice, customer=customer.id, reference='INV', total='10.00')
    payment = database.create(Payment, invoice=invoice.id, reference='PAY', amount='10.00')
    assert database.related(invoice, 'customer').id == customer.id
    assert database.related(database.related(payment, 'invoice'), 'customer').customer_name == 'Original'
    with pytest.raises(ConflictError):
        database.delete(Customer, customer.id)
    with pytest.raises(ConflictError):
        database.update(Invoice, invoice.id, customer=999)
    with pytest.raises(ValidationError):
        database.update(Customer, customer.id, id=999)
    with pytest.raises(RuntimeError):
        with database.transaction() as tx:
            tx.update(Customer, customer.id, customer_name='Rolled back')
            tx.delete(Payment, payment.id)
            raise RuntimeError('cancel')
    assert database.get(Customer, customer.id).customer_name == 'Original'
    assert database.get(Payment, payment.id).id == payment.id
    changed = database.update(Invoice, invoice.id, total='12.34')
    assert changed.reference == 'INV' and changed.total == D('12.34')
    assert invoice.total == D('10.00')  # an earlier snapshot stays unchanged
    database.delete(Payment, payment.id)
    database.delete(Invoice, invoice.id)
    database.delete(Customer, customer.id)
    with pytest.raises(NotFoundError):
        database.delete(Customer, customer.id)


def test_queries_filter_through_links_and_order_stably(database):
    a = database.create(Customer, customer_name='Alpha 100%_')
    b = database.create(Customer, customer_name="B'); DROP TABLE customer;--")
    inv_a = database.create(Invoice, customer=a.id, reference='A', total='10.00')
    inv_b = database.create(Invoice, customer=b.id, reference='B', total='2.00')
    payment = database.create(Payment, invoice=inv_a.id, reference='P', amount='10.00')
    assert database.list(Invoice, order_by='total')[0].id == inv_b.id
    assert database.list(Invoice, filters={'total__gte': '0', 'customer__customer_name__contains': '%_'})[0].id == inv_a.id
    assert database.list(Payment, filters={'invoice__customer__customer_name__icontains': 'ALPHA'})[0].id == payment.id
    assert database.list(Invoice, order_by='customer__customer_name')[0].id == inv_a.id
    assert database.count(Customer, filters={'email__isnull': True}) == 2
    assert database.count(Customer, filters={'id__in': [a.id, b.id]}) == 2 and database.count(Customer, filters={'id__in': []}) == 0
    assert database.count(Customer, filters={'customer_name': b.customer_name}) == 1
    assert database.count(Customer, filters={'customer_name__startswith': 'Alpha'}) == 1
    assert [x.id for x in database.list(Invoice, order_by=['total'], limit=1, offset=1)] == [inv_a.id]


@pytest.mark.parametrize('kwargs', [
    {'filters': [['customer_name']]}, {'filters': 'customer_name'}, {'filters': {'customer_name; DROP TABLE customer': 'x'}},
    {'filters': {'customer_name__contains': 5}}, {'filters': {'customer_name__gt': None}},
    {'filters': {'id__in': [None]}}, {'filters': {'id__in': list(range(101))}},
    {'filters': {'customer_name__isnull': 1}}, {'filters': {'customer_name__fake': 'x'}},
    {'filters': {'customer_name__id': 1}}, {'order_by': 'id DESC; DROP TABLE customer'},
    {'order_by': []}, {'order_by': [True]},
])
def test_queries_refuse_unsafe_or_invalid_inputs(database, kwargs):
    with pytest.raises(ValidationError):
        database.list(Customer, **kwargs)
    assert database.count(Customer) == 0


def test_concurrent_partial_updates_keep_each_others_fields(database):
    customer = database.create(Customer, customer_name='Before', email='before@example.test')
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in [pool.submit(database.update, Customer, customer.id, **changes)
                       for changes in ({'customer_name': 'After'}, {'email': 'after@example.test'})]:
            future.result()
    saved = database.get(Customer, customer.id)
    assert saved.customer_name == 'After' and saved.email == 'after@example.test'


def test_http_update_delete_and_filters(application):
    def request(method, path, data=None, **options):
        return http(application, method, path, data, **options)
    customer = request('POST', '/api/customer', {'customer_name': 'Before'})[1]
    url = f'/api/customer/{customer["id"]}'
    assert request('PATCH', url, {'customer_name': 'After'})[1]['customer_name'] == 'After'
    assert request('PATCH', url, {'customer_name': ''})[0] == 422
    query = urlencode({'filters': '{"customer_name__contains":"Aft"}', 'order_by': 'customer_name', 'limit': 1})
    assert request('GET', '/api/customer?' + query)[1]['items'][0]['customer_name'] == 'After'
    status, body, headers = request('DELETE', url)
    # A delete answers 204 with no body and no content headers.
    assert (status, body) == (204, b'') and b'content-length' not in headers and b'content-type' not in headers
    assert request('GET', url)[0] == 404 and request('PATCH', url, {'customer_name': 'Missing'})[0] == 404
    for filters in ('[["customer_name"]]', '"customer_name"', '{"id__in": [null]}', '{"unknown": 1}', '{"id": NaN}'):
        assert request('GET', '/api/customer?' + urlencode({'filters': filters}))[0] == 422
    assert request('PATCH', '/api/customer/2', body=b'bad')[0] == 400
    assert request('PATCH', '/api/customer/2', body=b'x' * 65537)[0] == 413


# Field values

@pytest.mark.parametrize('field, value', [
    (Boolean(), 1), (Boolean(), 'false'), (Boolean(), []),
    (Date(), '2023-02-29'), (Date(), '20260101'), (Date(), datetime.now()),
    (DateTime(), '2026-10-28T12:00:00'), (DateTime(), datetime.now()), (DateTime(), '0001-01-01T00:00:00+14:00'),
    (DateTime(), '2026-01-01T24:00:00Z'), (DateTime(), '2026-01-01 24:00+04:00'), (DateTime(), '2026-01-01T9:00:00Z'),
    (Decimal(scale=3), '0.0001'), (Decimal(), 1.2), (Decimal(), 'NaN'), (Decimal(), '1e10000'),
    (Select(['a', 'b']), 'c'), (Email(), 'no-at-sign'), (Email(), 'a @example.test'),
    (URL(), 'javascript:alert(1)'), (URL(), 'https://example.test:bad'), (Integer(maximum=3), 4),
    *[(Time(), bad) for bad in ('24:00', '24:00:00', '9:30', '12:60', '12:00:60', '12:00:00.5', '1200', time(1, 2, 3, 4))],
    *[(Phone(), bad) for bad in ('12a', '+1+2', '12', '+' + '1' * 16)],
    *[(Percent(), bad) for bad in ('-1', '100.01', '1.234')],
    *[(Duration(), bad) for bad in ('PT', 'P', '1H', 'PT1.5H', -1, 1.5)],
    *[(Tags(), bad) for bad in (['a', 'A'], ['a,b'], ['"q"'], [''], ['x' * 41], [str(i) for i in range(21)], 'a, A', [1], 7)],
    *[(AnyLink(), bad) for bad in ({'model': 'Product', 'id': 3}, {'model': 'product', 'id': 0}, {'model': 'product'}, 'product:3')],
])
def test_fields_refuse_invalid_values(field, value):
    with pytest.raises(ValueError):
        field.clean(value)


def test_fields_normalize_valid_values():
    assert DateTime().clean('0001-01-02T00:00:00Z').year == 1
    with pytest.raises(ValueError, match='supported UTC range'):
        DateTime().clean('0001-01-01T00:00:00+14:00')
    assert DateTime().validate('2026-01-01T23:59:59Z').hour == 23
    assert Time().validate('00:00') == time(0, 0) and Time().validate('23:59:59') == time(23, 59, 59)
    assert Time().validate('09:30') == time(9, 30) and Time().serialize(time(9, 30)) == '09:30:00'
    assert Phone().validate(' +971 (50) 123-4567 ') == '+971501234567' and Phone().validate('050 123 4567') == '050 123 4567'
    assert str(Percent().validate('12.5')) == '12.50' and Percent(maximum='200').validate('150') is not None
    assert Duration().validate('PT1H30M') == 5400 and Duration().validate('P1DT2S') == 86402 and Duration().validate(60) == 60
    assert [Duration().serialize(value) for value in (0, 5400, 86461)] == ['PT0S', 'PT1H30M', 'P1DT1M1S']
    assert Tags().validate([' vip ', 'Gold']) == ('vip', 'Gold') and Tags().validate('vip, north,') == ('vip', 'north')
    assert AnyLink().validate({'model': 'product', 'id': 3}) == ('product', 3)


def test_decimal_is_independent_of_the_callers_context():
    field = Decimal(scale=4)
    with localcontext() as context:
        context.prec = 2
        value = field.clean('123456789.1234')
        assert field.to_storage(value) == 1234567891234
        assert field.serialize(field.from_storage(1234567891234)) == '123456789.1234'
    assert Currency().serialize(Currency().clean('12.5')) == '12.50'
    for kwargs in ({'scale': True}, {'scale': 10}, {'minimum': 'NaN'}, {'minimum': '3', 'maximum': '1'}):
        with pytest.raises(ValueError):
            Decimal(**kwargs)


def test_the_ui_schema_types_newer_fields_and_currency_codes():
    fields = {field['name']: field for field in Registry(Contact).ui_schema()['models'][0]['fields']}
    assert (fields['price']['currency'], fields['local']['currency_source'], fields['labels']['type'], fields['about']['type']) == (
        'AED', {'field': 'code'}, 'tags', 'reference')
    assert 'currency' not in fields['local'] and 'currency_source' not in fields['price']


def test_any_link_declaration_rules():
    # index=True indexes both columns together; an AnyLink is never unique.
    assert AnyLink(index=True).index
    with pytest.raises(ValueError, match="cannot be unique"):
        AnyLink(unique=True)
    with pytest.raises(ValueError, match='collide'):
        type('Clash', (Model,), {'about': AnyLink(), 'about_id': Integer()})
    assert Ref('parent.warehouse').path == 'parent.warehouse'
    with pytest.raises(TypeError):
        Ref()


# Over HTTP

class Slot(Model):
    permissions = ALL
    title = Text(default='')
    day = Date()
    starts = DateTime()
    at = Time()
    length = Duration()


class Secret(Model):
    permissions = {**ALL, 'viewer': Rule(())}
    title = Text(default='')


class Memo(Model):
    permissions = ALL
    title = Text(default='')
    about = AnyLink()


REGISTRY = Registry(Slot, Secret, Memo)


@pytest.fixture
def api(make_app):
    app = make_app(REGISTRY, users=('editor', 'viewer'))
    return app, client(app)


def test_the_api_takes_canonical_typed_values(api):
    _, c = api
    status, slot, _ = c('POST', '/api/slot', {'day': '2027-06-12', 'starts': '2027-06-12T09:30:00+04:00', 'at': '09:30', 'length': 'PT1H30M'})
    assert status == 201, slot
    assert (slot['day'], slot['starts'], slot['at'], slot['length']) == ('2027-06-12', '2027-06-12T05:30:00.000000Z', '09:30:00', 'PT1H30M')
    # Whole seconds are the duration's stored form, so they are canonical too.
    assert c('POST', '/api/slot', {'length': 5400})[1]['length'] == 'PT1H30M'


# The forgiving typed forms (120627, 1.30, 12.35pm) are a browser convenience: over HTTP they are refused, never coerced.
FORGIVING = [
    ('day', '2027-02-31'), ('day', '120627'), ('day', '12/06/2027'), ('day', '12-06-2027'), ('day', 'today'), ('day', '2027-6-12'),
    ('day', 20270612), ('starts', '2027-06-12 09:30'), ('starts', '2027-06-12T09:30'), ('starts', '12/06/2027 09:30'),
    ('starts', '120627 1235'), ('starts', '2027-02-31T09:30:00Z'), ('at', '25:00'), ('at', '9am'), ('at', '935'), ('at', '12.35'),
    ('at', '9:30'), ('at', '12:60'), ('at', '09:30:00+04:00'), ('length', '1.62'), ('length', 1.5), ('length', '1.30'),
    ('length', '1h 30m'), ('length', '90'), ('length', 'PT1.5H'), ('length', -60), ('length', True)]


def test_the_api_refuses_other_typed_forms(api):
    _, c = api
    for field, value in FORGIVING:
        status, payload, _ = c('POST', '/api/slot', {field: value})
        assert status == 422 and field in payload['fields'], (field, value, payload)


def test_any_links_check_their_target_and_hide_unreadable_ones(api):
    app, c = api
    secret = c('POST', '/api/secret', {'title': 'x'})[1]['id']
    status, memo, _ = c('POST', '/api/memo', {'about': {'model': 'secret', 'id': secret}})
    assert status == 201 and memo['about'] == {'model': 'secret', 'id': secret}
    assert c('POST', '/api/memo', {'about': {'model': 'secret', 'id': encode(RecordId(secret) + 50)}})[0] == 404
    assert c('POST', '/api/memo', {'about': {'model': 'nothing', 'id': 1}})[0] == 422
    viewer = client(app, 'viewer')
    assert viewer('GET', f"/api/memo/{memo['id']}")[1]['about'] is None
    assert viewer('GET', '/api/memo')[1]['items'][0]['about'] is None
    # Filtering on a target the caller cannot read is refused, whichever operator spells it.
    for name in ('about', 'about__eq'):
        query = '/api/memo?filters=' + quote(json.dumps({name: {'model': 'secret', 'id': secret}}))
        assert viewer('GET', query)[0] == 403 and c('GET', query)[1]['total'] == 1
    assert viewer('GET', '/api/memo?filters=' + quote(json.dumps({'about__isnull': False})))[0] == 403
    assert client(app, 'editor')('POST', '/api/memo', {'about': {'model': 'memo', 'id': memo['id']}})[0] == 201

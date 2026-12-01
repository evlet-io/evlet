"""Naming series and their conditions: which series names a record, counters, Try it, and the condition language."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal as D
import sqlite3

import pytest

from evlet import Model, Naming, Registry, Series, Text
from evlet.expressions import ConditionError, UnknownField, parse
from support import client
from support_controls import attention, build, field_of, models, save, schema_of, stale

COUNTERS = '/api/_controls/naming/Invoice/counters'
TRY = '/api/_controls/naming/Invoice/try'
FIELDS = models()[2].__declared_fields__


def invoice(call, **values):
    status, record, _ = call('POST', '/api/invoice', {'customer': 'A', **values})
    assert status == 201, record
    return record['reference']


@pytest.mark.parametrize('source', [
    'total >= 250000', 'status == "sent"', "status == 'sent'", 'status != "draft"', 'total > 1', 'total < 1', 'total <= 1',
    'status in ("sent", "draft")', 'customer != empty', 'not status == "sent"', '(total > 1 or tax_rate == 0) and status == "sent"',
    'posting_date >= "2026-01-01"', 'total == -5.25',
])
def test_each_grammar_rule_parses(source):
    assert parse(source, FIELDS).fields


@pytest.mark.parametrize('source, message', [
    ('status = "sent"', 'Use == to compare, not =.'),
    ('totl > 5', "totl isn't a field on this model. Did you mean total?"),
    ('status == export', 'Put text values in quotes, like "export".'),
    ('status == "sent', 'A quote is not closed.'),
    ('zzz == 1', "zzz isn't a field on this model."),
    ('total > ', 'A value is missing at the end.'),
    ('total >= 1 and', 'The condition ends too early.'),
    ('total 5', 'Compare total with ==, !=, >, >=, < or <=.'),
    ('total > 1 status == "sent"', 'Unexpected "status". Join conditions with and / or.'),
    ('len(customer) > 2', "len isn't a field on this model."),
    ('customer.name == "a"', '"." isn\'t allowed here.'),
    ('total + 1 > 2', '"+" isn\'t allowed here.'),
    ('(total > 1', 'A bracket is not closed.'),
    ('status in "sent"', 'Put the values in brackets'),
    ('total == "5"', 'total is a number, so leave out the quotes.'),
    ('status == 5', 'Put text values in quotes, like "5".'),
    ('x' * 501, 'Keep a condition under 500 characters.'),
    ('not ' * 11 + 'total > 1', 'Nest brackets and not at most 10 deep.'),
    ('== 1', 'Start with a field name'),
])
def test_each_grammar_error_has_its_message(source, message):
    with pytest.raises(ConditionError) as raised:
        parse(source, FIELDS)
    assert str(raised.value).startswith(message)


def test_conditions_compare_by_type():
    values = {'total': D('250000.00'), 'status': 'sent', 'customer': '', 'tax_rate': D('0'), 'posting_date': date(2026, 3, 1)}
    assert parse('total >= 250000 and status == "sent"', FIELDS).matches(values)
    assert parse('customer == empty and tax_rate == 0', FIELDS).matches(values)
    assert parse('posting_date < "2026-12-31"', FIELDS).matches(values)
    assert not parse('status in ("draft")', FIELDS).matches(values)
    assert parse('not (total < 1)', FIELDS).matches(values)
    with pytest.raises(UnknownField):
        parse('x_gone == "a"', FIELDS)


def test_the_first_matching_series_wins_and_the_last_catches_everything_else(custom):
    admin = client(custom)
    assert invoice(admin, tax_rate='0', posting_date='2026-03-01') == 'ZR-2026-0001'
    assert invoice(admin, posting_date='2026-03-01') == 'INV-2026-0001'
    series = [{'id': 'large', 'label': 'Large contracts', 'format': 'LC-{YY}{MM}-{customer}-{###}', 'when': 'total >= 250000 and status == "sent"'},
              {'id': 'zero', 'label': 'Zero-rated', 'format': 'ZR-{YYYY}-{####}', 'when': 'tax_rate == 0'},
              {'id': 'default', 'label': 'Invoices', 'format': 'INV-{YYYY}-{####}', 'when': ''}]
    assert save(admin, ('naming', 'Invoice', series))[0] == 200
    big = {'customer': 'Gulf Steel', 'total': '300000', 'status': 'sent', 'tax_rate': '0', 'posting_date': '2026-11-02'}
    assert invoice(admin, **big) == 'LC-2611-Gulf-Steel-001'
    assert invoice(admin, **{**big, 'status': 'draft'}) == 'ZR-2026-0002'
    assert invoice(admin, posting_date='2026-11-02') == 'INV-2026-0002'
    # The name is the server's: people can't set it.
    assert admin('POST', '/api/invoice', {'customer': 'D', 'reference': 'MINE-1'})[0] == 403
    assert admin('POST', '/api/invoice', {'customer': 'B', 'reference': None})[0] == 201
    assert field_of(schema_of(admin, 'invoice'), 'reference')['read_only'] is True
    assert admin('POST', '/api/order', {})[1]['reference'] == 'ORD-00001'


def series(when='', fmt='A-{####}', key='a'):
    return [{'id': key, 'label': key.title(), 'format': fmt, 'when': when}]


@pytest.mark.parametrize('value, message', [
    (series('total > 1'), 'The last series has no condition'),
    (series() + series(key='b'), 'Only the last series'),
    (series('totl > 1') + series(key='b'), 'Did you mean total?'),
    (series(fmt='A-{##}'), 'A counter has 3 to 8 #'),
    (series(fmt='A-{YYYY}'), 'Use exactly one counter'),
    (series(fmt='A-{####'), 'A brace is not closed.'),
    (series(fmt='A-{branch}-{####}'), "{branch} isn't a token or a field on Invoice."),
    (series(fmt='A-{total}-{####}'), 'must be a short text field'),
    (series(fmt='A' * 37 + '{####}'), 'Names from this format would be longer than 40 characters.'),
    # Condition values are checked against the field.
    (series('status == "snet"') + series(key='default'), "snet isn't an option of status. Use draft, sent."),
    (series('posting_date >= "1/1/2026"') + series(key='default'), 'Write dates as year-month-day'),
    (series('total > empty') + series(key='default'), 'Compare with empty using == or !=, like total != empty.'),
    (series('status == "a"\x00') + series(key='default'), "A condition can't contain control characters."),
])
def test_naming_overrides_are_checked_when_saved(refusing, value, message):
    status, payload, _ = save(refusing, ('naming', 'Invoice', value))
    assert status == 422 and message in payload['fields']['changes.0'], payload


def test_a_series_whose_condition_names_a_missing_field_is_skipped_and_listed(custom):
    stale(custom, 'naming', 'Invoice', [{'id': 'gone', 'label': 'Gone', 'format': 'G-{####}', 'when': 'x_gone == "a"'},
                                        {'id': 'default', 'label': 'Invoices', 'format': 'N-{####}', 'when': ''}])
    admin = client(custom)
    assert invoice(admin) == 'N-0001'
    [item] = attention(admin)
    assert item['page'] == 'naming' and 'Series gone is skipped' in item['text']


def test_a_format_counts_its_length_after_expansion(custom):
    admin = client(custom)
    assert save(admin, ('naming', 'Invoice', series(fmt='A-{customer}-{YYYY}-{MM}-{DD}-{########}-LONGER')))[0] == 200
    assert invoice(admin, customer='Gulf', posting_date='2026-03-04') == 'A-Gulf-2026-03-04-00000001-LONGER'
    assert admin('POST', '/api/invoice', {'customer': 'x' * 20})[1]['fields'] == {'reference': 'This name would be longer than 40 characters'}


def test_a_year_change_starts_a_new_counter(custom):
    admin = client(custom)
    names = [invoice(admin, posting_date=day) for day in ('2025-12-31', '2026-01-01', '2025-12-30', '2026-01-02')]
    assert names == ['INV-2025-0001', 'INV-2026-0001', 'INV-2025-0002', 'INV-2026-0002']
    counters = admin('GET', COUNTERS)[1]['items']
    assert {item['prefix']: (item['value'], item['last_name'], item['next']) for item in counters} == {
        'INV-2025-': (2, 'INV-2025-0002', 'INV-2025-0003'), 'INV-2026-': (2, 'INV-2026-0002', 'INV-2026-0003')}
    assert {item['changed_by'] for item in counters} == {'admin'}


def test_concurrent_creates_get_distinct_names(custom, http_capacity):
    http_capacity(write=10)
    admin = client(custom)
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda index: admin('POST', '/api/invoice', {'customer': f'C{index}', 'posting_date': '2026-05-05'}), range(30)))
    assert all(status == 201 for status, _, _ in results)
    assert {record['reference'] for _, record, _ in results} == {f'INV-2026-{number:04d}' for number in range(1, 31)}


def test_imported_names_are_kept_and_skipped(custom):
    Invoice = custom.registry.models['invoice']
    with custom.database.transaction() as tx:
        tx.create(Invoice, customer='Old', reference='INV-2026-0001', posting_date='2026-02-02')
        assert tx.create(Invoice, customer='Script', posting_date='2026-02-02').reference == 'INV-2026-0002'
    assert invoice(client(custom), posting_date='2026-02-02') == 'INV-2026-0003'


def test_a_counter_cannot_be_set_below_the_last_issued_name(custom):
    admin = client(custom)
    for _ in range(3):
        invoice(admin, posting_date='2026-04-04')
    status, payload, _ = admin('POST', COUNTERS, {'prefix': 'INV-2026-', 'value': 2, 'note': 'Oops'})
    assert status == 422 and payload['fields']['value'].startswith('Lower than INV-2026-0003, which already exists.')
    assert admin('POST', COUNTERS, {'prefix': 'INV-2026-', 'value': 500, 'note': ' '})[1]['fields']['note'].startswith('Give a reason')
    assert admin('POST', COUNTERS, {'prefix': 'XX-', 'value': 5, 'note': 'x'})[1]['fields']['prefix'] == 'No series of this model uses this prefix.'
    items = admin('POST', COUNTERS, {'prefix': 'INV-2026-', 'value': 500, 'note': 'Continues from the old system'})[1]['items']
    assert (items[0]['how'], items[0]['note'], items[0]['next']) == ('set', 'Continues from the old system', 'INV-2026-0501')
    assert admin('POST', COUNTERS, {'prefix': 'ZR-2027-', 'value': 37, 'note': 'Carried over'})[0] == 200
    assert invoice(admin, posting_date='2026-04-04') == 'INV-2026-0501'
    with custom.database._connection() as db:
        assert db.execute("SELECT detail FROM evlet_audit WHERE area='Naming'").fetchone()[0] == 'Counter 3 → 500 · Continues from the old system'
    assert client(custom, 'editor')('GET', COUNTERS)[0] == 404


def test_try_it_changes_no_counter_and_takes_draft_series(custom):
    admin = client(custom)
    invoice(admin, posting_date='2026-04-04')
    with custom.database._connection() as db:
        before = [tuple(row) for row in db.execute('SELECT * FROM evlet_sequence')]
    result = admin('POST', TRY, {'values': {'customer': 'A', 'tax_rate': '0', 'posting_date': '2026-04-04'}})[1]
    assert (result['match'], result['name']) == ('zero', 'ZR-2026-0001')
    assert admin('POST', TRY, {'values': {'posting_date': '2026-04-04'}})[1]['name'] == 'INV-2026-0002'
    draft = [{'id': 'big', 'label': 'Big', 'format': 'BIG-{####}', 'when': 'totl > 5'}, {'id': 'all', 'label': 'All', 'format': 'ALL-{####}', 'when': ''}]
    result = admin('POST', TRY, {'values': {'total': '10'}, 'series': draft})[1]
    assert result['checks'][0]['when'] == "totl isn't a field on this model. Did you mean total?" and result['name'] == 'ALL-0001'
    # A draft series without ids gets one by its place.
    result = admin('POST', TRY, {'values': {}, 'series': [{'format': 'A-{####}', 'when': ''}]})[1]
    assert (result['match'], result['name']) == ('series_1', 'A-0001')
    with custom.database._connection() as db:
        assert [tuple(row) for row in db.execute('SELECT * FROM evlet_sequence')] == before


def test_naming_declarations_are_checked():
    with pytest.raises(ValueError, match='must be a stored Text field with unique=True'):
        class Bad(Model):
            reference = Text()

            class Meta:
                naming = Naming('reference', Series('B-{####}'))
        Registry(Bad)
    with pytest.raises(ValueError, match='The last series has no condition'):
        Naming('reference', Series('B-{####}', when='total > 1'))
    with pytest.raises(ValueError, match='Use exactly one counter'):
        Series('B-{YYYY}')


def test_the_counter_table_gains_its_new_columns(tmp_path):
    from evlet.sequences import upgrade_counters
    from evlet.sqlite import SQLiteConnection
    path = tmp_path / 'old.sqlite3'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE evlet_sequence (model TEXT NOT NULL, field TEXT NOT NULL, scope_key TEXT NOT NULL, period TEXT NOT NULL, '
                   '"last" INTEGER NOT NULL, PRIMARY KEY (model, field, scope_key, period))')
    with sqlite3.connect(path, factory=SQLiteConnection) as db:
        upgrade_counters(db)
        assert {row[1] for row in db.execute('PRAGMA table_info(evlet_sequence)')} >= {'last_name', 'how', 'note', 'changed_by', 'changed_at'}


class Memo(Model):
    reference = Text(unique=True)

    class Meta:
        naming = Naming('reference', Series('M-{YYYY}{MM}{DD}-{###}'))


def test_trusted_sessions_date_names_in_the_instance_timezone(tmp_path):
    from evlet.database import today
    app = build(tmp_path, Memo, roles=())
    for zone in ('Pacific/Kiritimati', 'Pacific/Pago_Pago'):
        app.business.timezone = zone
        with app.database.transaction() as tx:
            assert tx.create(Memo).reference.startswith('M-' + today(zone).replace('-', ''))
    app.database.close()

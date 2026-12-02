"""Recompute migrations: stored calculated values follow changed formulas, in one transaction, on real SQLite."""

import pytest

from evlet import AddField, AddIndex, Child, Currency, Database, Decimal, Migration, Model, Recompute, Registry, SchemaError, Table, Text
from evlet.calc import D, F
from finite_fixtures import FiniteMeta
from support import client
from support_core import ALL, open_app, patch, start


def bill_model(factor, *, divisor=None, with_memo=False):
    class BillLine(Child):
        qty = Decimal(default=1)
        rate = Currency(default=0)
        amount = Currency(compute=F('qty') * F('rate') * D(factor))

    class Bill(Model):
        Meta = FiniteMeta
        storage_name = 'bill'
        permissions = ALL
        title = Text(default='', index=True)
        zero = Decimal(default=0)
        lines = Table(BillLine)
        total = Currency(compute=lines.sum('amount') if divisor is None else lines.sum('amount') / F(divisor))
        if with_memo:
            memo = Text(default='')
    return Bill


BASE = Migration('0000_base', AddIndex('bill', 'title'))


def test_recompute_updates_stored_results_and_rolls_back_on_failure(tmp_path):
    app = start(tmp_path, bill_model('1'), migrations=[BASE])
    bill = client(app)('POST', '/api/bill', {'children': {'lines': [{'_key': 'a', 'qty': '0.3333', 'rate': '1.00'},
                                                                    {'_key': 'b', 'qty': '2', 'rate': '1.25'}]}})[1]
    assert bill['total'] == '2.83'
    app.database.close()
    steps = [BASE, Migration('0001_recompute', Recompute('bill_lines', ('amount',)), Recompute('bill', ('total',)))]
    database = Database(tmp_path / 'db.sqlite3', Registry(bill_model('1.5')), migrations=steps)
    assert database.migrate(steps) == ['0001_recompute']
    c = client(open_app(database))
    url = f"/api/bill/{bill['id']}"
    loaded = c('GET', url)[1]
    # 0.3333 * 1.00 * 1.5 = 0.49995 rounds half up to 0.50; 2 * 1.25 * 1.5 = 3.75.
    assert [line['amount'] for line in loaded['children']['lines']] == ['0.50', '3.75'] and loaded['total'] == '4.25'
    # Every stored result was recalculated, so the document saves under the new formulas without a 409.
    assert patch(c, url, {'title': 'after'})[0] == 200

    broken = steps + [Migration('0002_fail', AddField('bill', 'memo', Text(default='')), Recompute('bill', ('total',)))]
    failing = Database(tmp_path / 'db.sqlite3', Registry(bill_model('1.5', divisor='zero', with_memo=True)), migrations=broken)
    with pytest.raises(SchemaError, match='COMPUTE_DIVISION_BY_ZERO'):
        failing.migrate(broken)
    failing.close()
    with database._connection() as connection:
        assert 'memo' not in connection.columns('bill')
        assert [row[0] for row in connection.execute('SELECT name FROM evlet_migrations ORDER BY position')] == ['0000_base', '0001_recompute']
    assert c('GET', url)[1]['total'] == '4.25'
    database.close()


def test_recompute_checks_its_fields_and_runs_string_formulas(tmp_path):
    assert Migration('m', Recompute('bill', ('total',))).checksum() != Migration('m', Recompute('bill', ('total', 'other'))).checksum()
    for fields in ((), 'total', ('a', 'a'), (1,)):
        with pytest.raises(ValueError):
            Recompute('bill', fields)

    def sale(formula):
        return type('Sale', (Model,), {'storage_name': 'sale', 'label': Text(default='', index=True), 'qty': Decimal(default=1),
                                       'rate': Currency(default=0), 'amount': Currency(compute=formula)})
    path = tmp_path / 'legacy.sqlite3'
    base = Migration('0000', AddIndex('sale', 'label'))
    database = Database(path, Registry(sale('qty * rate')), migrations=[base])
    database.initialize()
    with database.transaction() as tx:
        tx.connection.execute('INSERT INTO sale (qty, rate, amount) VALUES (30000, 2500000, 0)')  # qty 3, rate 2.50 in millionths
    database.close()
    doubled = sale('qty * rate * 2')
    steps = [base, Migration('0001', Recompute('sale', ('amount',)))]
    upgraded = Database(path, Registry(doubled), migrations=steps)
    upgraded.migrate(steps)
    assert upgraded.list(doubled)[0].to_dict()['amount'] == '15.00'
    bad = steps + [Migration('0002', Recompute('sale', ('rate',)))]
    with pytest.raises(SchemaError, match='stored calculated'):
        Database(path, Registry(doubled), migrations=bad).migrate(bad)


def test_recompute_stores_values_that_no_longer_apply_as_empty(tmp_path):
    def ticket(reason):
        return type('Ticket', (Model,), {'storage_name': 'ticket', 'label': Text(default='', index=True), 'stage': Text(default='open'),
                                         'reason': reason, 'size': Decimal(default=0), 'total': Decimal(compute=F('size') * 2)})
    path = tmp_path / 'clear.sqlite3'
    base = Migration('0000', AddIndex('ticket', 'label'))
    database = Database(path, Registry(ticket(Text())), migrations=[base])
    database.initialize()
    with database.transaction() as tx, tx.maintenance():
        created = tx.create(database.registry.models['ticket'], stage='open', reason='kept?', size='3', total='6')
    database.close()
    # reason now applies only to lost tickets.
    upgraded_model = ticket(Text(applies_when=F('stage') == 'lost'))
    steps = [base, Migration('0001', Recompute('ticket', ('total',)))]
    upgraded = Database(path, Registry(upgraded_model), migrations=steps)
    upgraded.migrate(steps)
    with upgraded.transaction() as tx:
        record = tx.get(upgraded_model, created.id)
    assert (record.reason, str(record.total)) == (None, '6.0000')

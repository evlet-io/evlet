"""The record API of Database on the Playground models: round trips, transactions, constraints and paging."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import sqlite3

import pytest

from evlet import ConflictError, Currency, Database, Link, Model, NotFoundError, Registry, Text, ValidationError
from evlet.identity import RecordId
from evlet.models import storage_name as model_key
from examples.playground.models import Customer, registry


class Buyer(Model):
    customer_name = Text(required=True)


class Bill(Model):
    buyer = Link(Buyer, required=True)
    reference = Text(required=True, unique=True)
    total = Currency(required=True)


class Receipt(Model):
    bill = Link(Bill, required=True)
    amount = Currency(required=True)


@pytest.fixture
def ledger(tmp_path):
    """Linked models of plain fields: a model with derive() saves through the application instead."""
    database = Database(tmp_path / 'ledger.sqlite3', Registry(Buyer, Bill, Receipt))
    database.initialize()
    yield database
    database.close()


def test_records_survive_reopening_with_exact_amounts(ledger):
    customer = ledger.create(Buyer, customer_name='Acme')
    bill = ledger.create(Bill, buyer=customer.id, reference='INV-1', total='100.10')
    payment = ledger.create(Receipt, bill=bill.id, amount='100.10')
    reopened = Database(ledger.path, ledger.registry)
    reopened.initialize()  # initializing again keeps the data
    assert reopened.get(Buyer, customer.id).customer_name == 'Acme'
    assert reopened.get(Bill, bill.id).total == Decimal('100.10')
    assert reopened.get(Receipt, payment.id).to_dict() == {
        'id': payment.id, 'bill': bill.id, 'amount': '100.10', 'name': None, 'title': str(payment.id)}
    reopened.close()
    with sqlite3.connect(ledger.path) as connection:
        # Currency amounts are stored as an exact count of millionths.
        assert connection.execute('SELECT total, typeof(total) FROM bill').fetchone() == (100100000, 'integer')
        assert connection.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'


def test_a_transaction_commits_or_rolls_back_as_a_unit(ledger):
    with ledger.transaction() as tx:
        committed = tx.create(Buyer, customer_name='Committed')
        tx.create(Bill, buyer=committed.id, reference='COMMITTED', total='1.00')
    with pytest.raises(RuntimeError):
        with ledger.transaction() as tx:
            customer = tx.create(Buyer, customer_name='Rolled back')
            tx.create(Bill, buyer=customer.id, reference='ROLLED-BACK', total='1.00')
            raise RuntimeError('Simulated business failure')
    # A unique reference refused rolls back the records written before it.
    with pytest.raises(ConflictError):
        with ledger.transaction() as tx:
            tx.create(Buyer, customer_name='Must roll back')
            tx.create(Bill, buyer=committed.id, reference='COMMITTED', total='2.00')
    with pytest.raises(ConflictError):
        ledger.create(Bill, buyer=999, reference='ORPHAN', total='1.00')
    assert [record.customer_name for record in ledger.list(Buyer)] == ['Committed']
    assert [record.reference for record in ledger.list(Bill)] == ['COMMITTED']


def test_values_are_parameters_and_pages_are_bounded(database):
    malicious = "Robert'); DROP TABLE customer;--"
    first = database.create(Customer, customer_name=malicious)
    second = database.create(Customer, customer_name='Second')
    assert database.get(Customer, first.id).customer_name == malicious
    assert database.list(Customer, limit=1)[0].id == second.id
    assert database.list(Customer, limit=1, offset=1)[0].id == first.id
    assert database.list(Customer, offset=2) == []
    for kwargs in ({'limit': 0}, {'limit': 101}, {'limit': True}, {'offset': -1}, {'offset': 2**63}):
        with pytest.raises(ValidationError):
            database.list(Customer, **kwargs)
    with pytest.raises(NotFoundError):
        database.get(Customer, 999)
    with pytest.raises(ValidationError):
        database.get(Customer, True)


def test_short_concurrent_transactions_keep_every_record(database):
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda index: database.create(Customer, customer_name=f'Customer {index}').id, range(12)))
    assert len(set(ids)) == 12 and len(database.list(Customer)) == 12


def test_empty_models_unregistered_models_and_memory_databases(tmp_path):
    empty = type('Empty', (Model,), {})
    database = Database(tmp_path / 'empty.sqlite3', Registry(empty))
    database.initialize()
    record = database.create(empty)
    assert record.to_dict() == {'id': record.id, 'name': None, 'title': str(record.id)} and isinstance(record.id, RecordId)
    with pytest.raises(ValueError, match='registry'):
        database.create(Customer, customer_name='No')
    with pytest.raises(ValueError, match='temporary file'):
        Database(':memory:', registry)
    database.close()


def test_a_field_named_storage_name_is_data_not_the_table_name(tmp_path):
    class Bin(Model):
        storage_name = Text()
    database = Database(tmp_path / 'bin.sqlite3', Registry(Bin))
    database.initialize()
    assert model_key(Bin) == database.registry.name_for(Bin) == 'bin'
    assert database.get(Bin, database.create(Bin, storage_name='cold').id).storage_name == 'cold'
    database.close()

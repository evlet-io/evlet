"""Customer, Invoice and Payment without derive(), for tests of the record store itself: a model that declares
derive() is written through the application, never by a bare database.create()."""

import pytest

from evlet import Boolean, Currency, Database, Decimal, Link, Model, Registry, Text


class Customer(Model):
    class Meta:
        title_field = 'customer_name'
    customer_name = Text(required=True, max_length=120)
    email = Text(max_length=254)
    active = Boolean(required=True, default=True)
    currency = Text(required=True, default='AED')


class Invoice(Model):
    customer = Link(Customer, required=True)
    reference = Text(required=True, unique=True, max_length=40)
    total = Currency(required=True, minimum='0.01')
    tax_rate = Decimal(scale=4, minimum='0', maximum='100', default='0.0000')


class Payment(Model):
    invoice = Link(Invoice, required=True)
    reference = Text(required=True, unique=True, max_length=40)
    amount = Currency(required=True, minimum='0.01')


@pytest.fixture
def database(tmp_path):
    database = Database(tmp_path / 'test.sqlite3', Registry(Customer, Invoice, Payment))
    database.initialize()
    yield database
    database.close()

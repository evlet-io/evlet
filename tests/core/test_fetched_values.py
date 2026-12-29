"""fetch= suggests a linked record's value: derive() reads it, and it never replaces what the caller set."""

import pytest

from evlet import Child, Currency, Link, Model, Outcome, Prompt, Registry, Table, Text, User, action, depends
from support_core import ALL

ADMIN = User(1, 'admin', 'admin')


class Item(Model):
    permissions = ALL
    price = Currency(currency='AED', default=0)


class Party(Model):
    permissions = ALL
    party_name = Text(default='')
    currency = Text(default='AED')

    @action('Charge')
    def charge(self):
        return ChargePrompt


class Line(Child):
    item = Link(Item)
    note = Text(default='')
    price = Currency(currency='AED', fetch='item.price')


class Charge(Model):
    permissions = ALL
    party = Link(Party)
    note = Text(default='')
    currency = Text(fetch='party.currency')
    lines = Table(Line)
    total = Currency(currency='AED', derived=True)
    seen = Text(derived=True)

    def derive(self):
        self.seen = f'in {self.currency}'
        self.total = sum(line.price or 0 for line in self.lines)

    # A query over what derive() set is worked out after it.
    @depends('seen')
    def shouted(self):
        return self.seen.upper()
    label = Text(query=shouted, stored=False)


class ChargePrompt(Prompt):
    """Opened from a Party; submit() creates a Charge without its fetched values."""
    note = Text()

    def submit(self):
        created = self.context.create(Charge, party=self.source.id, note=self.note)
        return Outcome(data={'seen': self.context.get(Charge, created.id).seen})


CHARGES = Registry(Item, Party, Charge)


@pytest.fixture
def app(make_app):
    app = make_app(CHARGES)
    with app.business.context(ADMIN) as context:
        app.ids = {'item': context.create(Item, price='36').id, 'other': context.create(Item, price='40').id,
                   'aed': context.create(Party, currency='AED').id, 'usd': context.create(Party, currency='USD').id}
    return app


def charge(app, record_id=None, **values):
    with app.business.context(ADMIN) as context:
        record = context.create(Charge, **values) if record_id is None else context.update(Charge, record_id, **values)
        return context.get(Charge, record.id if record_id is None else record_id)


def test_derive_and_queries_read_fetched_values(app):
    record = charge(app, party=app.ids['usd'])
    assert (record.currency, record.seen, record.label) == ('USD', 'in USD', 'IN USD')
    assert charge(app).seen == 'in None'
    with app.business.context(ADMIN) as context:
        outcome = context.get(Party, app.ids['usd']).charge({'note': 'from a prompt'})
    assert outcome['data'] == {'seen': 'in USD'}


def test_a_fetched_value_follows_its_link_and_keeps_what_was_typed(app):
    ids = app.ids
    record = charge(app, party=ids['aed'])
    moved = charge(app, record.id, party=ids['usd'])
    assert (moved.currency, moved.seen) == ('USD', 'in USD')
    # A value sent with the Link, or alone later, stays through saves that do not change the Link.
    typed = charge(app, record.id, party=ids['aed'], currency='GBP')
    assert (typed.currency, typed.seen) == ('GBP', 'in GBP')
    assert charge(app, record.id, note='later').currency == 'GBP'
    assert charge(app, record.id, party=ids['aed'], note='same Link sent again').currency == 'GBP'
    assert charge(app, record.id, party=ids['usd']).currency == 'USD'


def test_rows_follow_the_same_rule(app):
    ids = app.ids
    record = charge(app, children={'lines': [{'item': ids['item']}, {'item': ids['item'], 'price': '30'}]})
    assert [str(line.price) for line in record.lines] == ['36.00', '30.00'] and str(record.total) == '66.00'
    first, second = (line.id for line in record.lines)
    kept = charge(app, record.id, children={'lines': [{'id': first, 'price': '35'}, {'id': second, 'note': 'later'}]})
    assert [str(line.price) for line in kept.lines] == ['35.00', '30.00'] and str(kept.total) == '65.00'
    moved = charge(app, record.id, children={'lines': [{'id': first, 'item': ids['other']}, {'id': second}]})
    assert [str(line.price) for line in moved.lines] == ['40.00', '30.00'] and str(moved.total) == '70.00'

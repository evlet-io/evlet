"""derive() on trusted session writes: a create, update or row write settles the document; maintenance() stays a raw repair."""

from decimal import Decimal as D

import pytest

from evlet import Child, Database, Decimal, Integer, Model, Registry, Rule, Table, Text, ValidationError, action, validate
from evlet.calc import F
from support_states import ADMIN, build, template

FULL = {'admin': Rule(('read', 'create', 'update', 'delete'))}
DERIVED_WRITE = 'DERIVED_FIELD_WRITE: this value is set by the record'
# The model each derive() call named through self.model, for the document and for its rows.
SEEN = []


class Order(Model):
    """People and app code edit the lines; derive() sets each line's net, a summary per unit and the header count."""
    permissions = FULL

    class Line(Child):
        unit = Text(max_length=10, default='box')
        qty = Decimal(scale=2, default=1)
        price = Decimal(scale=2, default=0)
        net = Decimal(scale=2, derived=True)

    class Unit(Child):
        unit = Text(max_length=10)
        qty = Decimal(scale=2)

    label = Text(max_length=40, default='order')
    discount = Decimal(scale=2, default=0, minimum=0, maximum=1)
    lines = Table(Line)
    units = Table(Unit, derived=True)
    line_count = Integer(derived=True)
    # Set by derive(): a document with calculations is a finite-v1 document, which only Context writes.
    total = Decimal(scale=2, derived=True)

    def derive(self):
        SEEN.append((self.model, [line.model for line in self.lines]))
        totals = {}
        for line in self.lines:
            # A string on purpose: what derive() sets is cleaned like caller input.
            line.net = str(((line.qty or 0) * (line.price or 0) * (1 - (self.discount or 0))).quantize(D('0.01')))
            totals[line.unit] = totals.get(line.unit, 0) + (line.qty or 0)
        self.units = [{'unit': unit, 'qty': qty} for unit, qty in sorted(totals.items())]
        self.line_count = len(self.lines)
        self.total = sum((D(line.net) for line in self.lines), D(0))

    @validate
    def at_most_three(self):
        if self.line_count is not None and self.line_count > 3:
            raise ValidationError({'lines': 'Use at most three lines'})


class Batch(Model):
    """A document that needs at least one line: trusted code creates it with its rows in one call."""
    permissions = FULL

    class Line(Child):
        qty = Decimal(scale=2, default=1)
        price = Decimal(scale=2, default=0)
        net = Decimal(scale=2, derived=True)

    label = Text(max_length=40, default='batch')
    lines = Table(Line, min_rows=1)
    line_count = Integer(derived=True)

    def derive(self):
        SEEN.append((self.model, [line.model for line in self.lines]))
        for line in self.lines:
            line.net = (line.qty or 0) * (line.price or 0)
        self.line_count = len(self.lines)


class Note(Model):
    """A model without derive(): trusted session writes stay raw writes."""
    permissions = FULL
    text = Text(max_length=40, default='')
    copies = Integer(default=1)


class Desk(Model):
    """App code that writes orders through its action's transaction session."""
    permissions = FULL
    label = Text(max_length=40, default='desk')

    @action('Open order')
    def open_order(self):
        session = self.context.session
        order = session.create(Order, label='from desk', discount='0.5')
        session.create(line_model(session), evlet_owner=order.id, qty='2', price='3')
        return {'order': str(order.id)}


MODELS = (Order, Batch, Note, Desk)


def line_model(session, name='lines', parent=Order):
    return next(child.model for child in session.registry.children if child.parent is parent and child.name == name)


def rows(session, order_id, name='lines', parent=Order):
    return session.list(line_model(session, name, parent), filters={'evlet_owner': order_id}, order_by=('evlet_position', 'id'))


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, *MODELS)


@pytest.fixture
def app(built, tmp_path):
    SEEN.clear()
    with built.open(tmp_path) as app:
        yield app


def test_trusted_create_stores_derived_header_values(app):
    with app.database.transaction() as tx:
        order = tx.create(Order, label='empty')
        # The returned record is the settled one.
        assert order.line_count == 0 and order.total == D('0')
    with app.database.transaction() as tx:
        assert tx.get(Order, order.id).line_count == 0
    assert SEEN == [(Order, [])]


def test_trusted_row_writes_and_header_update_settle_the_document(app):
    with app.database.transaction() as tx:
        order = tx.create(Order)
        Line = line_model(tx)
        first = tx.create(Line, evlet_owner=order.id, qty='2', price='10', evlet_position=1)
        tx.create(Line, evlet_owner=order.id, unit='bag', qty='1', price='4', evlet_position=2)
        # Row create: the row's derived field, the derived Table and the header follow.
        assert [line.net for line in rows(tx, order.id)] == [D('20.00'), D('4.00')]
        assert [(unit.unit, unit.qty) for unit in rows(tx, order.id, 'units')] == [('bag', D('1')), ('box', D('2'))]
        saved = tx.get(Order, order.id)
        assert saved.line_count == 2 and saved.total == D('24.00')
        units = [unit.id for unit in rows(tx, order.id, 'units')]
        # Row update; derived rows that come out the same keep their ids.
        tx.update(Line, first.id, qty='3')
        assert [line.net for line in rows(tx, order.id)] == [D('30.00'), D('4.00')] and tx.get(Order, order.id).total == D('34.00')
        assert [unit.id for unit in rows(tx, order.id, 'units')][0] == units[0]
        # Header update: the rows are derived again from the new header value.
        assert tx.update(Order, order.id, discount='0.5').total == D('17.00')
        assert [line.net for line in rows(tx, order.id)] == [D('15.00'), D('2.00')]
        # Row delete.
        tx.delete(Line, first.id)
        assert tx.get(Order, order.id).line_count == 1
        assert [(unit.unit, unit.qty) for unit in rows(tx, order.id, 'units')] == [('bag', D('1'))]
    # derive() named its model, and its rows' model, through self.model.
    assert SEEN[-1] == (Order, [Line])


def test_a_failed_settlement_rolls_back_the_write_even_when_caught(app):
    with app.database.transaction() as tx:
        order = tx.create(Order)
        Line = line_model(tx)
        for _ in range(3):
            tx.create(Line, evlet_owner=order.id, qty='1', price='1')
        with pytest.raises(ValidationError) as caught:
            tx.create(Line, evlet_owner=order.id, qty='1', price='1')
        assert caught.value.errors == {'lines': 'Use at most three lines'}
        with pytest.raises(ValidationError):
            tx.update(Order, order.id, discount='2')
        # Trusted code caught both failures; the transaction commits without them.
    with app.database.transaction() as tx:
        assert len(rows(tx, order.id)) == 3
        saved = tx.get(Order, order.id)
        assert (saved.discount, saved.line_count, saved.total) == (D('0'), 3, D('3.00'))


def test_an_action_writing_through_its_session_stores_derived_values(app):
    with app.business.context(ADMIN) as context:
        desk = context.create(Desk)
        result = context.action(Desk, desk['id'], 'open_order')
    with app.database.transaction() as tx:
        order = tx.get(Order, result['_outcome']['order'])
        assert (order.label, order.line_count, order.total) == ('from desk', 1, D('3.00'))
        assert [line.net for line in rows(tx, order.id)] == [D('3.00')]


def test_documents_with_calculations_stay_context_only(tmp_path):
    class Priced(Model):
        permissions = FULL
        price = Decimal(scale=2, default=0)
        base = Decimal(scale=2, derived=True)
        doubled = Decimal(scale=2, compute=F('base') * 2)

        def derive(self):
            self.base = self.price
    app = build(Database(tmp_path / 'priced.sqlite3', Registry(Priced)))
    with app.database.transaction() as tx, pytest.raises(ValueError, match='finite-v1 document'):
        tx.create(Priced, price='2')
    app.database.close()


def test_models_without_derive_keep_the_raw_session_write(app, tmp_path):
    with app.database.transaction() as tx:
        note = tx.update(Note, tx.create(Note, text='a').id, copies=3)
        assert (note.text, note.copies) == ('a', 3)
    # A bare Database has no application: plain models still write, and a derive() model is refused.
    bare = Database(tmp_path / 'bare.sqlite3', Registry(*MODELS))
    bare.initialize()
    with bare.transaction() as tx:
        assert tx.create(Note, text='b').text == 'b'
        with pytest.raises(ValueError, match='declares derive'):
            tx.create(Order)
        # maintenance() is a raw repair: derive() does not run.
        with tx.maintenance():
            assert tx.create(Order).line_count is None
        with pytest.raises(ValueError, match='children= is for a document that declares derive'):
            tx.create(Note, children={'lines': []})
    bare.close()
    assert SEEN == []


def test_the_draft_names_its_model_and_a_field_named_model_wins():
    from evlet.documents import Draft

    class Car(Model):
        permissions = FULL
        model = Text(max_length=20, default='')
        code = Text(max_length=20, derived=True)

        def derive(self):
            self.code = self.model.upper()
    assert Draft(Order, {}).model is Order
    assert Draft(Car, {'model': 'tiny'}).model == 'tiny'


def test_a_trusted_create_takes_its_rows_and_settles_once(app):
    with app.database.transaction() as tx:
        batch = tx.create(Batch, label='two', children={'lines': [{'qty': '2', 'price': '3'}, {'qty': '1', 'price': '5'}]})
        assert batch.line_count == 2
        assert [line.net for line in rows(tx, batch.id, parent=Batch)] == [D('6.00'), D('5.00')]
    # One derive() for the document and both rows, not one per row.
    assert len(SEEN) == 1
    # Without its rows the document is refused, as on any other write.
    with app.database.transaction() as tx, pytest.raises(ValidationError) as caught:
        tx.create(Batch, label='none')
    assert 'lines' in caught.value.errors
    with app.database.transaction() as tx:
        assert tx.count(Batch) == 1


def test_a_trusted_update_replaces_or_changes_rows_in_one_call(app):
    with app.database.transaction() as tx:
        batch = tx.create(Batch, children={'lines': [{'qty': '1', 'price': '1'}, {'qty': '1', 'price': '2'}]})
        _, second = rows(tx, batch.id, parent=Batch)
        # A full list: rows with an id are kept and changed, the others are removed, new ones added.
        tx.update(Batch, batch.id, label='changed', children={'lines': [{'id': str(second.id), 'qty': '3'}, {'qty': '2', 'price': '4'}]})
        saved = rows(tx, batch.id, parent=Batch)
        assert [(line.id == second.id, line.net) for line in saved] == [(True, D('6.00')), (False, D('8.00'))]
        assert tx.get(Batch, batch.id).label == 'changed' and tx.get(Batch, batch.id).line_count == 2
        # A change set.
        tx.update(Batch, batch.id, children={'lines': {'delete': [str(saved[1].id)]}})
        assert tx.get(Batch, batch.id).line_count == 1


def test_rows_sent_with_a_trusted_write_are_checked_and_rolled_back(app):
    with app.database.transaction() as tx:
        batch = tx.create(Batch, children={'lines': [{'qty': '1', 'price': '1'}]})
        # Removing every row breaks min_rows: the header change and the rows are undone, though the error is caught.
        with pytest.raises(ValidationError):
            tx.update(Batch, batch.id, label='gone', children={'lines': []})
        with pytest.raises(ValidationError) as caught:
            tx.create(Batch, children={'lines': [{'qty': '1', 'net': '9'}]})
        assert caught.value.errors == {'lines.net': DERIVED_WRITE}
    with app.database.transaction() as tx:
        assert tx.count(Batch) == 1
        assert tx.get(Batch, batch.id).label == 'batch' and len(rows(tx, batch.id, parent=Batch)) == 1

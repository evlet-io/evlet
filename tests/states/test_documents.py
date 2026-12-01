"""Documents with child tables: saves, previews, formulas, queries, field rules and what errors disclose."""

import json
from decimal import Decimal as D
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from evlet import (Child, Currency, Database, Decimal, Integer, JobQueue, Link, Model, Policy, Query, Ref, Registry, Rule, Table,
                   Task, Text, User, ValidationError, action, depends, validate)
from evlet.business import ChildTable
from evlet.identity import RecordId
from evlet.reactivity import compile_expression, evaluate, round_field, serialized
from support import FIXTURES, PASSWORD
from support_states import Order, collect, etag, schema_model, signed, start, template

ADMIN_ONLY = {'admin': Rule(('read', 'create', 'update', 'delete'))}
STOCK_CALLS, CHECKS = [], []


@depends('qty')
def read_stock(row):
    assert row.context.readonly and row.parent.context.readonly
    with pytest.raises(AttributeError):
        row.parent.items.append(row)
    STOCK_CALLS.append(row.qty)
    return {'actual': row.qty + D(4), 'reserved': D(2)}


class Basket(Model):
    permissions = ADMIN_ONLY

    class Item(Child):
        qty = Decimal(required=True)
        stock = Query(read_stock, fields={'actual': Decimal(), 'reserved': Decimal()})
        available = Decimal(compute='stock.actual - stock.reserved', stored=False)
    items = Table(Item)


class Stock(Model):
    permissions = ADMIN_ONLY
    item = Text(required=True)
    qty = Decimal()


class Line(Model):
    permissions = ADMIN_ONLY
    item = Text()
    stock = Query(Stock, filters={'item': Ref('item')}, fields=['qty'])
    available = Decimal(compute='stock.qty', stored=False)


class Entry(Model):
    permissions = ADMIN_ONLY
    state = Text(default='Draft')
    note = Text(read_only_if='state == "Closed"')

    @validate
    def check(self):
        CHECKS.append(self.note)
        with pytest.raises(AttributeError):
            self.note = 'forged'
        if self.note == 'fail':
            raise ValidationError({'note': 'Rejected'})


class Salary(Model):
    permissions = ADMIN_ONLY
    title = Text()
    secret = Currency(hidden=True, default='1250')
    inferred = Currency(compute='secret * 2')


@depends('item')
def stock_of(doc):
    return {'qty': D(5), 'cost': D('12.34')}


class Sale(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'), read_fields=('item', 'rate', 'available'))}
    item = Text()
    rate = Currency()
    stock = Query(stock_of, fields={'qty': Decimal(), 'cost': Currency()})
    available = Decimal(compute='stock.qty', stored=False)
    margin = Currency(compute='rate - stock.cost', stored=False)


class Payslip(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'), read_fields=('title',), write_fields=('title',))}
    title = Text()
    bonus = Currency(default='0')

    @validate
    def validate(self):
        if self.title == 'bad':
            raise ValidationError({'bonus': 'Bonus exceeds the approved band', 'title': 'Check the name'})


class Quote(Model):
    permissions = ADMIN_ONLY

    class Line(Child):
        permissions = {'admin': Rule(('read', 'create', 'update', 'delete'), read_fields=('qty',), write_fields=('qty',))}
        qty = Decimal(default='1')
        cost = Currency(default='4.25')

        @validate
        def validate(self):
            if self.qty > 5:
                raise ValidationError({'cost': 'Cost 4.25 is above margin', '_form': 'Reduce the quantity'})
    lines = Table(Line)


class Ticket(Model):
    title = Text()

    @action
    def close(self, note: str = ''):
        self.title = 'closed ' + note


class Refund(Model):
    permissions = ADMIN_ONLY
    title = Text(required=True)
    qty = Decimal(scale=9)
    fx = Decimal(scale=9)
    credit = Currency(compute='-(qty * fx)')
    debit = Currency(compute='qty * fx')


class Counter(Model):
    title = Text()
    count = Integer()


class Note(Model):
    permissions = ADMIN_ONLY
    title = Text()


MODELS = (Order, Basket, Stock, Line, Entry, Salary, Sale, Payslip, Quote, Ticket, Refund, Counter, Note)


def add_owner(app):
    # The built-in Administrator is not limited by Rules for the admin role; an ordinary admin is.
    assert signed(app)('POST', '/api/auth/users', {'username': 'owner', 'password': PASSWORD, 'role': 'admin'})[0] == 201


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, *MODELS, users=(('owner', 'admin'),))


@pytest.fixture
def app(built, tmp_path):
    STOCK_CALLS.clear()
    CHECKS.clear()
    with built.open(tmp_path) as app:
        yield app


def child_model(app, parent, name):
    return next(table.model for table in app.registry.children if table.parent is parent and table.name == name)


def test_document_saves_rows_and_needs_the_revision(app):
    c = signed(app)
    status, record, _ = c('POST', '/api/order', {'title': 'Test', 'children': {'items': [{'_key': 'row-a', 'qty': '2', 'rate': '1.25'}]}})
    assert status == 201, record
    assert record['total'] == '2.50' and record['children']['items'][0]['amount'] == '2.50'
    assert record['_row_ids']['row-a'] == record['children']['items'][0]['id']
    # Rows have no route of their own.
    assert c('GET', '/api/order_items')[0] == 404
    path = f"/api/order/{record['id']}"
    assert c('PATCH', path, {'title': 'Changed'})[0] == 428
    saved = c('GET', path)[2][b'etag']
    assert c('POST', path + '/actions/confirm', {'note': 'Ready'}, headers={b'if-match': saved})[0] == 200
    assert c('PATCH', path, {'title': 'Old'}, headers={b'if-match': saved})[0] == 409
    loaded = app.database.get(Order, RecordId(record['id']))
    assert loaded.status == 'Confirmed'
    with pytest.raises(AttributeError):
        loaded.title = 'Invalid'


def test_preview_computes_unsaved_rows_without_saving(app):
    c = signed(app)
    status, result, _ = c('POST', '/api/_draft/order', {'revision': 7, 'values': {'children': {'items': [
        {'_key': 'draft-a', 'qty': '3', 'rate': '2.50'}]}}})
    assert status == 200, result
    assert result['revision'] == 7 and result['values']['total'] == '7.50'
    assert result['values']['children']['items'][0]['stock'] == '5.0000'
    assert app.database.count(Order) == 0
    # A read-only field cannot be previewed into a value either.
    assert c('POST', '/api/_draft/order', {'values': {'status': 'Confirmed'}})[0] == 403


def test_a_failing_row_rolls_back_the_whole_document(app):
    status, result, _ = signed(app)('POST', '/api/order', {'title': 'Invalid', 'children': {'items': [{'qty': '1', 'rate': '4'}, {'qty': '0'}]}})
    assert status == 422, result
    assert app.database.count(Order) == 0 and app.database.count(child_model(app, Order, 'items')) == 0


def test_document_contract_fixture(tmp_path):
    from evlet.audit import fixed_times
    from evlet.identity import sequential_ids
    app = start(tmp_path / 'contract.sqlite3', Order)
    with sequential_ids(), fixed_times():
        assert collect(app) == json.loads((FIXTURES / 'document-contract.json').read_text())


def test_browser_and_server_share_the_expression_vectors():
    def convert(value):
        if isinstance(value, list):
            return [convert(item) for item in value]
        return None if value is None else D(value)
    for vector in json.loads((FIXTURES / 'document-vectors.json').read_text()):
        expression = compile_expression(vector['source'])
        assert serialized(expression) == vector['expression']
        field = Decimal(scale=vector['scale'])

        def run():
            return field.serialize(field.clean(round_field(field, evaluate(expression, lambda path: convert(vector['inputs'][path])))))
        if vector.get('error'):
            with pytest.raises((ValueError, ArithmeticError)):
                run()
        else:
            assert run() == vector['expected'], vector['source']


def test_expressions_are_exact_lazy_and_closed():
    assert evaluate(compile_expression('qty * rate'), {'qty': D('3'), 'rate': D('0.10')}.__getitem__) == D('0.30')
    assert evaluate(compile_expression('1 / 0 if False else 7'), lambda path: None) == 7
    assert evaluate(compile_expression('False and 1 / 0'), lambda path: None) is False
    for expression in ('__import__("os")', 'x.__class__', '[x for x in rows]', '1.2 + 3'):
        with pytest.raises(ValueError):
            compile_expression(expression)
    with pytest.raises(ValueError, match='Division by zero'):
        evaluate(compile_expression('1 / 0'), lambda path: None)


@pytest.mark.parametrize('fields, message', [
    ({'title': Text(), 'amount': Currency(compute='title * 2')}, 'Arithmetic requires numbers, but title is a text field'),
    ({'storage_name': 'SalesOrders', 'title': Text()}, 'lowercase'),
])
def test_bad_document_declarations_fail_before_any_schema(fields, message):
    with pytest.raises(ValueError, match=message):
        Registry(type('Invalid', (Model,), fields))


def test_a_cycle_through_the_parent_is_refused():
    class Cyclic(Model):
        class Item(Child):
            amount = Currency(compute='parent.total')
        items = Table(Item)
        total = Currency(compute='sum(items.amount)')
    with pytest.raises(ValueError, match='circular'):
        Registry(Cyclic)


def test_negation_keeps_full_precision_before_currency_rounding(app):
    status, body, _ = signed(app)('POST', '/api/refund', {'title': 'x', 'qty': '1016111116.666666665', 'fx': '10.000000003'})
    assert status == 201 and (body['credit'], body['debit']) == ('-10161111169.71', '10161111169.71')


def test_a_named_query_runs_once_per_input_read_only_and_saves_nothing(app):
    status, result, _ = signed(app)('POST', '/api/_draft/basket', {'revision': 9, 'values': {'children': {'items': [
        {'_key': 'a', 'qty': '3'}, {'_key': 'b', 'qty': '3'}]}}})
    assert status == 200, result
    assert STOCK_CALLS == [D(3)]
    rows = result['values']['children']['items']
    assert [row['available'] for row in rows] == ['5.0000', '5.0000'] and rows[0]['_sources']['stock']['actual'] == '7.0000'
    assert app.database.count(Basket) == 0


def test_a_model_query_gives_zero_none_for_missing_and_none_for_ambiguous(app):
    c = signed(app)

    def available(item):
        return c('POST', '/api/_draft/line', {'values': {'item': item}})[1]['values']['available']
    c('POST', '/api/stock', {'item': 'one', 'qty': '0'})
    assert (available('one'), available('missing')) == ('0.0000', None)
    c('POST', '/api/stock', {'item': 'one', 'qty': '2'})
    assert available('one') is None


def test_read_only_conditions_validation_rollback_and_delete_revision(app):
    c = signed(app)
    assert c('POST', '/api/entry', {'note': 'fail'})[0] == 422
    assert app.database.count(Entry) == 0
    url = f"/api/entry/{c('POST', '/api/entry', {'note': 'ok'})[1]['id']}"
    headers = etag(c, url)
    assert c('PATCH', url, {'note': 'ok'}, headers=headers)[0] == 200
    # A no-op save keeps the revision; the read-only condition refuses the forged note.
    assert c('PATCH', url, {'state': 'Closed', 'note': 'forged'}, headers=headers)[0] == 422
    assert c('DELETE', url)[0] == 428
    assert c('DELETE', url, headers=headers)[0] == 204
    assert CHECKS and 'forged' not in CHECKS[:-1]


def test_hidden_fields_and_what_they_feed_are_not_disclosed(app):
    c = signed(app)
    values = c('POST', '/api/_draft/salary', {'values': {'title': 'Example'}})[1]['values']
    assert 'secret' not in values and 'inferred' not in values
    metadata = schema_model(c, 'salary')
    assert {field['name'] for field in metadata['fields']} == {'name', 'title'}
    assert 'secret' not in str(metadata['behavior'])


def test_previews_return_only_source_outputs_readable_fields_use(app):
    c = signed(app, 'owner')
    status, result, _ = c('POST', '/api/_draft/sale', {'values': {'item': 'A', 'rate': '20'}})
    assert status == 200, result
    assert result['values']['_sources'] == {'stock': {'qty': '5.0000'}}
    assert 'margin' not in result['values'] and '12.34' not in str(result)
    assert set(schema_model(c, 'sale')['sources']['stock']) == {'qty'}


def test_source_outputs_follow_the_behaviours_each_route_exposes():
    from evlet.documents import Draft, source_values

    class Order(Model):
        permissions = ADMIN_ONLY
        item = Text()
        stock = Query(stock_of, fields={'qty': Decimal(), 'cost': Currency()})
        note = Text(visible_if='stock.qty > 0')
    Registry(Order)
    draft = Draft(Order, {'item': 'A'})
    draft._sources['stock'] = SimpleNamespace(qty=D(5), cost=D('12.34'))
    assert source_values(draft, {'item', 'note'}) == {}
    dialog = ('compute', 'visible_if', 'required_if', 'read_only_if', 'default_ref', 'filters')
    assert source_values(draft, {'item', 'note'}, dialog) == {'stock': {'qty': '5.0000'}}


def test_validation_errors_do_not_name_hidden_fields(app):
    status, result, _ = signed(app, 'owner')('POST', '/api/payslip', {'title': 'bad'})
    assert status == 422
    assert result['fields'] == {'title': 'Check the name', '_form': 'One or more values are invalid'}
    assert 'bonus' not in str(result) and 'band' not in str(result)


@pytest.mark.parametrize('key', ['row-1', 'a.b', '²', '9' * 20])
def test_row_errors_hide_restricted_fields_but_keep_row_messages(app, key):
    status, result, _ = signed(app, 'owner')('POST', '/api/quote', {'children': {'lines': [{'_key': key, 'qty': '9'}]}})
    assert status == 422 and 'margin' not in str(result) and 'cost' not in str(result)
    if key == 'row-1':
        assert result['fields'] == {'lines.row-1._form': 'Reduce the quantity', '_form': 'One or more values are invalid'}


def test_actions_run_on_models_without_permissions_and_unknown_ones_are_unavailable(app):
    import evlet
    assert not hasattr(evlet, 'Action')
    c = signed(app)
    ticket = c('POST', '/api/ticket', {'title': 'open'})[1]
    url = f"/api/ticket/{ticket['id']}"
    assert c('POST', url + '/actions/reopen', headers=etag(c, url))[:2] == (403, {'error': 'Action is unavailable'})
    status, result, _ = c('POST', url + '/actions/close', {'note': 'now'}, headers=etag(c, url))
    assert status == 200 and result['title'] == 'closed now'


def test_application_takes_no_actions_argument(app):
    from evlet import Application
    with pytest.raises(TypeError):
        Application(app.database, actions=())


def test_float_action_arguments_accept_whole_json_numbers():
    from evlet.documents import typed_arguments

    def apply(self, rate: float = 1.0, count: int = 0):
        pass
    assert typed_arguments(apply, {'rate': 1}, skip=1) == {'rate': 1.0, 'count': 0}
    assert type(typed_arguments(apply, {'rate': 2}, skip=1)['rate']) is float
    for bad in ({'count': 1.5}, {'rate': True}):
        with pytest.raises(ValidationError):
            typed_arguments(apply, bad, skip=1)


def test_tampered_storage_types_return_a_json_error(app):
    c = signed(app)
    item = c('POST', '/api/counter', {'title': 'a', 'count': 1})[1]
    with app.database._connection() as connection:
        connection.execute('UPDATE counter SET count=? WHERE id=?', (b'\x00raw', RecordId(item['id'])))
        connection.commit()
    for path in ('/api/counter', f"/api/counter/{item['id']}"):
        status, result, headers = c('GET', path)
        assert (status, result) == (500, {'error': 'Internal server error'})
        assert headers[b'content-type'] == b'application/json; charset=utf-8'


@pytest.mark.parametrize('query', ['title__contains=' + quote('a\x00'), 'title__startswith=' + quote('\x00'), 'q=' + quote('a\x00b')])
def test_text_matching_rejects_nul_characters(app, query):
    assert signed(app)('GET', '/api/note?' + query)[0] == 422


def test_scheduled_context_keeps_its_limited_identity_for_effects(app):
    from evlet.documents import Context
    identities = []
    queue = JobQueue(app.database, [Task('send', lambda context, payload: identities.append(context.user), external=True)],
                     policy=app.business.policy)
    queue.initialize()
    app.business.jobs = queue
    with app.database.transaction() as tx:
        Context(app.business, tx, User(0, 'schedule', 'editor')).enqueue('send', {}, key='scheduled-intent')
    assert queue.run_one()
    assert identities == [User(0, 'schedule', 'editor')]


def test_an_external_task_runs_outside_the_write_lock(tmp_path):
    class Note(Model):
        title = Text()
    db = Database(tmp_path / 'jobs.sqlite3', Registry(Note))
    db.initialize()
    keys = []

    def send(context, payload):
        keys.append(context.idempotency_key)
        # A separate transaction commits while the external handler runs.
        db.create(Note, title=payload['title'])
    queue = JobQueue(db, [Task('send', send, external=True)])
    queue.initialize()
    with db.transaction() as tx:
        queue.enqueue(tx, 'send', {'title': 'effect'}, key='effect-once')
    assert queue.run_one()
    assert db.count(Note) == 1 and len(keys) == 1 and queue.recent()[0]['state'] == 'succeeded'
    db.close()


# Permissions of documents and their rows

def test_permission_defaults_and_inheritance():
    admin, editor, viewer = User(1, 'a', 'admin'), User(2, 'e', 'editor'), User(3, 'v', 'viewer')
    every = ('read', 'create', 'update', 'delete')

    class Invoice(Model):
        qty = Decimal(default='1')
        rate = Currency(default='0')
        note = Text(hidden=True)
        total = Currency(compute='qty * rate')

    class Order(Model):
        permissions = {'admin': Rule(every), 'editor': Rule(('read', 'create', 'update'))}

        class Item(Child):
            qty = Decimal(default='1')
        class Secret(Child):
            permissions = {'admin': Rule(every)}
            note = Text()
        items = Table(Item)
        secrets = Table(Secret)

    class Restricted:
        permissions = {'admin': Rule(every), 'editor': Rule(('read',))}

    class Base(Model):
        permissions = Restricted.permissions

    class Sheet(Restricted, Model):
        y = Text(hidden=True)

    class Bill(Base):
        y = Text(hidden=True)

    class Bare(Model):
        class Line(Child):
            qty = Decimal()
        lines = Table(Line)
    registry = Registry(Invoice, Order, Sheet, Bill, Bare)
    policy = Policy(registry, rules={('viewer', Invoice): Rule(('read',))})
    rows = {table.name: table.model for table in registry.children}
    # A model without permissions keeps the legacy defaults; hidden fields stay readable there.
    assert policy.rule(admin, Invoice).operations == every and policy.rule(editor, Invoice).operations == every
    assert 'note' in policy.fields(viewer, Invoice)
    # Rows follow their document unless they declare their own.
    assert policy.rule(editor, rows['items']).operations == every and policy.rule(viewer, rows['items']).operations == ()
    assert policy.rule(editor, Order).operations == ('read', 'create', 'update')
    assert policy.rule(editor, rows['secrets']).operations == () and policy.rule(admin, rows['secrets']).operations == every
    # Inherited and mixin permissions are kept, with hidden fields left out.
    for model in (Sheet, Bill):
        assert policy.rule(editor, model).operations == ('read',) and policy.rule(viewer, model).operations == ()
        assert 'y' not in policy.fields(editor, model)
    # Declaring rows gives nothing by default.
    assert policy.rule(admin, Bare).operations == () and policy.rule(admin, rows['lines']).operations == ()


def test_new_resources_get_no_default_permissions(app):
    assert not app.business.policy.allows(User(1, 'viewer', 'viewer'), Order, 'read')


# The nested-layout ChildTable over ordinary models

class Parent(Model):
    permissions = ADMIN_ONLY
    title = Text()


class ParentLine(Model):
    permissions = ADMIN_ONLY
    owner = Link(Parent, required=True)
    qty = Integer()


class Shell(Model):
    title = Text()


class ShellLine(Model):
    owner = Link(Shell, required=True)
    qty = Decimal(default='1')
    cost = Currency(default='4.25')

    @validate
    def validate(self):
        raise ValidationError({'cost': 'Cost 4.25 is above margin'})


@pytest.fixture
def legacy(tmp_path):
    app = start(tmp_path / 'legacy.sqlite3', Parent, ParentLine, Shell, ShellLine,
                children=(ChildTable(Parent, 'lines', ParentLine, 'owner', 'Lines'), ChildTable(Shell, 'lines', ShellLine, 'owner', 'Lines')))
    add_owner(app)
    yield app
    app.database.close()


def test_a_child_table_of_ordinary_models_saves_with_its_document(legacy):
    c = signed(legacy)
    status, created, _ = c('POST', '/api/parent', {'title': 'p', 'children': {'lines': [{'qty': 1}, {'qty': 2}]}})
    assert status == 201 and [row['qty'] for row in created['children']['lines']] == [1, 2], created
    url = f"/api/parent/{created['id']}"
    status, updated, _ = c('PATCH', url, {'title': 'q', 'children': {'lines': [created['children']['lines'][1]]}}, headers=etag(c, url))
    assert status == 200 and updated['title'] == 'q' and [row['qty'] for row in updated['children']['lines']] == [2], updated
    with legacy.database.transaction() as tx:
        assert [line.owner for line in tx.list(ParentLine)] == [RecordId(created['id'])]


def test_child_table_errors_do_not_name_hidden_row_fields(legacy):
    legacy.business.policy = Policy(legacy.database.registry, rules={
        ('admin', ShellLine): Rule(('read', 'create', 'update', 'delete'), read_fields=('owner', 'qty'))})
    status, result, _ = signed(legacy, 'owner')('POST', '/api/shell', {'title': 'p', 'children': {'lines': [{'qty': '1'}]}})
    assert status == 422 and 'cost' not in str(result) and 'margin' not in str(result)


def test_converting_rows_to_a_child_table_keeps_ids_links_and_history(tmp_path):
    from evlet import AddField, CreateModel, Migration
    Invoice = type('Invoice', (Model,), {'title': Text()})
    Item = type('Item', (Model,), {'storage_name': 'line', 'invoice': Link(Invoice, required=True, index=True), 'qty': Decimal()})
    history = [Migration('initial', CreateModel(Invoice), CreateModel(Item))]
    db = Database(tmp_path / 'legacy.sqlite3', Registry(Invoice, Item), migrations=history)
    db.initialize()
    parent = db.create(Invoice, title='Preserved')
    row = db.create(Item, invoice=parent.id, qty='2')
    query = 'SELECT checksum FROM evlet_migrations ORDER BY position'
    with db.transaction() as tx:
        checksum = tx.connection.execute(query).fetchone()[0]
    db.close()
    Row = type('Item', (Child,), {'qty': Decimal()})
    Updated = type('Invoice', (Model,), {'permissions': ADMIN_ONLY, 'title': Text(),
                                         'items': Table(Row, storage_name='line', owner_field='invoice')})
    updated = Database(tmp_path / 'legacy.sqlite3', Registry(Updated),
                       migrations=[*history, Migration('row_order', AddField('line', 'evlet_position', Integer(required=True, default=0)))])
    updated.migrate(updated.migrations)
    stored = updated.get(updated.registry.models['line'], row.id)
    assert stored.invoice == parent.id and stored.qty == D(2)
    with updated.transaction() as tx:
        assert tx.connection.execute(query).fetchone()[0] == checksum
    updated.close()

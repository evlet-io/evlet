"""Display and form options on fields: display_scale, tooltip, help text references, copy and duplicate, remember, CurrentUser."""

import pytest

from evlet import (AddField, Child, CreateModel, Currency, CurrentUser, Database, Date, Decimal, Email, Integer, Link, Migration,
                   Model, Registry, Rule, Select, Sequence, State, Table, Text, User)
from evlet.calc import F
from evlet.controls_export import field_line
from evlet.fields import help_references
from evlet.migrations import field_code, suggest
from evlet.ui.metadata import field_schema, ui_schema
from finite_fixtures import FiniteMeta
from support import client
from support_core import ALL, field_of, fields_of, patch, save, schema_of

FULL = {**ALL, 'editor': Rule(('read', 'create', 'update', 'delete'))}


def ui_fields(*models, index=0):
    return {field['name']: field for field in Registry(*models).ui_schema()['models'][index]['fields']}


# display_scale

def test_display_scale_reaches_the_screen_schema_and_not_the_stored_definition():
    class Line(Model):
        credited_qty = Decimal(scale=6, display_scale=2)
        plain = Decimal(scale=6)
    fields = ui_fields(Line)
    assert fields['credited_qty']['display_scale'] == 2 and fields['credited_qty']['scale'] == 6
    assert 'display_scale' not in fields['plain']
    # Migrations compare stored definitions: a display option needs none.
    assert Line.__fields__['credited_qty'].metadata() == Line.__fields__['plain'].metadata() | {'name': 'credited_qty'}


@pytest.mark.parametrize('declare', [lambda: Decimal(scale=2, display_scale=3), lambda: Decimal(display_scale='2'),
                                     lambda: Currency(display_scale=2)])
def test_display_scale_is_a_whole_number_within_the_scale(declare):
    with pytest.raises(ValueError, match='display_scale is a whole number'):
        declare()


# tooltip and help text

class Product(Model):
    code = Text(required=True)


class Line(Child):
    product = Link(Product)
    uom = Select(['box', 'piece'])
    qty = Decimal(scale=2, help_text='How many units')
    rate = Currency(currency='AED', help_text='per {uom} in {parent.currency}')


class Order(Model):
    currency = Text(help_text='Shown on {reference}')
    reference = Text(help_text='The number on the purchase order', tooltip='Ask the customer if it is missing')
    total = Currency()
    number = Sequence('ORD-{n:04}', tooltip='Assigned when the order is created')
    lines = Table(Line)


def test_tooltip_and_help_text_reach_the_schema_only_when_set():
    schema = Registry(Order, Product).ui_schema()
    order = {field['name']: field for field in next(m for m in schema['models'] if m['name'] == 'order')['fields']}
    line = {field['name']: field for field in next(m for m in schema['models'] if m['name'] == 'order_lines')['fields']}
    assert order['reference']['tooltip'] == 'Ask the customer if it is missing'
    assert order['reference']['help_text'] == 'The number on the purchase order' and 'help_fields' not in order['reference']
    assert order['number']['tooltip'] == 'Assigned when the order is created' and 'tooltip' not in order['total']
    # Help text that names fields lists them, so the browser fills them in from the record as it changes.
    assert line['rate']['help_text'] == 'per {uom} in {parent.currency}' and line['rate']['help_fields'] == ['uom', 'parent.currency']
    assert order['currency']['help_fields'] == ['reference']
    assert line['qty']['help_text'] == 'How many units' and 'help_fields' not in line['qty']
    with pytest.raises(ValueError, match='tooltip'):
        Text(tooltip=3)


def test_help_text_references_are_field_names_and_double_braces_are_literal():
    assert help_references('per {uom} in {parent.currency}') == ('uom', 'parent.currency')
    assert help_references('JSON {{"a": 1}} for {item} and {item}') == ('item',)
    assert help_references('Plain help.') == ()
    for text, message in (('a { b', "stray '{'"), ('a } b', "stray '}'"), ('{b c}', 'must name a field'),
                          ('{parent.a.b}', 'must name a field'), ('{}', 'must name a field')):
        with pytest.raises(ValueError, match=message):
            Text(help_text=text)


def test_help_text_naming_an_unknown_field_fails_when_the_class_is_defined():
    with pytest.raises(ValueError, match=r"Bad\.a: help_text names \{uom\}, but Bad has no field 'uom'"):
        type('Bad', (Model,), {'a': Text(help_text='per {uom}')})
    with pytest.raises(ValueError, match=r'Top\.a: help_text names a parent\. field, but Top is not a Table row'):
        type('Top', (Model,), {'a': Text(help_text='{parent.currency}')})
    row = type('Row', (Child,), {'a': Text(help_text='in {parent.nope}')})
    with pytest.raises(ValueError, match=r"Row\.a: help_text names \{parent\.nope\}, but Owner has no field 'nope'"):
        type('Owner', (Model,), {'currency': Text(), 'rows': Table(row)})


def test_the_playground_shows_help_text_a_tooltip_and_reactive_help(secured):
    from examples.playground.prompts import QuickInvoice
    invoice = fields_of(client(secured, 'editor'), 'invoice')
    assert invoice['reference']['help_text'] and invoice['reference']['tooltip']
    rate = QuickInvoice.Line.__app_fields__['rate']
    assert rate.help_text == 'per {uom}' and help_references(rate.help_text) == ('uom',)
    assert help_references(QuickInvoice.__app_fields__['total'].help_text) == ('customer',)


class Lead(Model):
    permissions = FULL
    title = Text(required=True)


# copy=False and Meta.duplicate: what the browser's Duplicate copies

def tickets(*, copy_options=True, meta=True):
    extra = {'copy': False} if copy_options else {}

    class TicketLine(Child):
        item = Text(required=True)
        note = Text(**extra)

    class Ticket(Model):
        permissions = ALL
        subject = Text(required=True)
        reference = Text(max_length=40, **extra)
        lines = Table(TicketLine, **extra)
        if meta:
            class Meta:
                duplicate = False
    return Ticket


@pytest.mark.parametrize('make', [lambda: Text(copy='no'), lambda: Text(copy=0), lambda: Text(copy=None),
                                  lambda: State(State.Step('draft'), State.Step('done'), copy=1),
                                  lambda: Sequence('T-{n:04}', copy='false')])
def test_field_copy_must_be_a_boolean(make):
    with pytest.raises(ValueError, match='copy must be True or False'):
        make()


def test_every_field_kind_and_table_accepts_copy():
    assert Text(copy=False).copy is False and Text().copy is True
    assert State(State.Step('draft'), State.Step('done'), copy=False).copy is False
    assert Sequence('T-{n:04}', copy=False).copy is False
    row = type('Row', (Child,), {'item': Text()})
    assert Table(row, copy=False).copy is False and Table(row).copy is True
    for value in ('no', 0, None):
        with pytest.raises(ValueError, match='Table copy must be True or False'):
            Table(row, copy=value)


def test_the_schema_carries_copy_and_duplicate_only_when_they_are_off():
    entry = next(item for item in ui_schema(Registry(tickets()))['models'] if item['name'] == 'ticket')
    assert entry['duplicate'] is False and field_of(entry, 'reference')['copy'] is False and 'copy' not in field_of(entry, 'subject')
    plain = next(item for item in ui_schema(Registry(tickets(copy_options=False, meta=False)))['models'] if item['name'] == 'ticket')
    assert 'duplicate' not in plain and all('copy' not in field for field in plain['fields'])
    explicit = type('Explicit', (Model,), {'subject': Text(copy=True), 'Meta': type('Meta', (), {'duplicate': True})})
    entry = ui_schema(Registry(explicit))['models'][0]
    assert 'duplicate' not in entry and 'copy' not in field_of(entry, 'subject')


def test_copy_options_never_reach_storage_or_migrations(tmp_path):
    plain, flagged = Registry(tickets(copy_options=False, meta=False)), Registry(tickets())
    assert plain.schema() == flagged.schema()
    # A database saved without the options opens with them: nothing to migrate.
    path = tmp_path / 'tickets.sqlite3'
    Database(path, plain, migrations=[]).initialize()
    Database(path, flagged, migrations=[]).initialize()
    plan = Database(path, flagged).plan([])
    assert plan.state == 'baseline' and not plan.differences and not plan.suggestion
    added = [Migration('0002_reference', AddField('ticket', 'code', Text(**options))) for options in ({}, {'copy': False})]
    assert added[0].checksum() == added[1].checksum()
    created = [Migration('0001_ticket', CreateModel(tickets(copy_options=flag, meta=flag))) for flag in (False, True)]
    assert created[0].checksum() == created[1].checksum()
    # Frozen migration copies leave copy out; a Controls export keeps it as written.
    assert field_code(Text(max_length=40, copy=False))[0] == 'Text(max_length=40)'
    written = suggest(flagged, {'version': 1, 'models': []})
    assert 'copy' not in written and 'duplicate' not in written
    field = Text(max_length=40, copy=False)
    assert field_line('reference', 'Text', *field.arguments, {'label': 'Ref'}) == "    reference = Text(max_length=40, copy=False, label='Ref')"


# remember=True: a new record's form suggests the value this person last saved

class Supplier(Model):
    permissions = FULL
    code = Text(default='')


class Expense(Model):
    permissions = {**FULL, 'viewer': Rule(('read',))}
    supplier = Link(Supplier, remember=True)
    category = Select(['travel', 'meals', 'office'], remember=True)
    memo = Text(default='', remember=True)
    amount = Currency(default=0)


class Bill(Model):
    """A finite-v1 document: its initial= suggestion applies until the person has saved a value of their own."""
    Meta = FiniteMeta
    permissions = {**FULL, 'editor': Rule(('read', 'create', 'update', 'delete'), write_fields=('due', 'terms', 'amount'))}
    supplier = Link(Supplier, remember=True)
    terms = Integer(initial=F('amount') * 0 + 30, remember=True)
    due = Date()
    amount = Currency(default=0)


class Note(Model):
    permissions = {**ALL, 'editor': Rule(('read', 'create', 'update'), scope=lambda user: {'owner': user.username})}
    title = Text(default='')
    owner = Text(required=True, default=CurrentUser)
    author_id = Integer(default=CurrentUser)


class Locked(Model):
    permissions = ALL
    title = Text(default='')
    owner = Text(read_only=True, default=CurrentUser)


REGISTRY = Registry(Lead, tickets(), Supplier, Expense, Bill, Note, Locked)


@pytest.fixture
def office(make_app):
    app = make_app(REGISTRY, users=('editor', 'viewer'))
    with app.database.transaction() as tx:
        acme, globex = tx.create(Supplier, code='acme').id, tx.create(Supplier, code='globex').id
    return app, client(app), str(acme), str(globex)


def test_controls_change_a_tooltip_and_check_help_text_references(office):
    app, admin, _, _ = office
    assert save(admin, ('field', 'Lead.title', {'tooltip': 'Name the deal after the customer'}))[0] == 200
    assert fields_of(admin, 'lead')['title']['tooltip'] == 'Name the deal after the customer'
    assert save(admin, ('field', 'Lead.title', {'tooltip': 'x' * 201}))[0] == 422
    status, payload, _ = save(admin, ('field', 'Lead.title', {'help_text': 'For {nope}'}))
    assert status == 422 and 'nope' in str(payload)
    assert save(admin, ('field', 'Lead.title', {'help_text': 'For {title}'}))[0] == 200
    title = fields_of(admin, 'lead')['title']
    assert title['help_text'] == 'For {title}' and title['help_fields'] == ['title']


def test_the_api_schema_shows_copy_options_and_who_may_duplicate(office):
    app, _, _, _ = office
    editor, viewer = client(app, 'editor'), client(app, 'viewer')
    entry = schema_of(editor, 'ticket')
    assert entry['duplicate'] is False and field_of(entry, 'reference')['copy'] is False and 'copy' not in field_of(entry, 'subject')
    lines = next(child for child in entry['children'] if child['name'] == 'lines')
    assert lines['copy'] is False
    line = schema_of(editor, lines['model'])
    assert field_of(line, 'note')['copy'] is False and 'copy' not in field_of(line, 'item')
    # The browser shows Duplicate only to roles that may create.
    assert entry['permissions']['create'] is True and schema_of(viewer, 'ticket')['permissions']['create'] is False
    # A duplicate is an ordinary create: the server copies nothing and checks it as any other.
    status, record, _ = editor('POST', '/api/ticket', {'subject': 'Copied', 'reference': 'R-1'})
    assert status == 201 and record['reference'] == 'R-1'
    assert viewer('POST', '/api/ticket', {'subject': 'No'})[0] == 403
    assert all('copy' not in field for field in schema_of(editor, 'lead')['fields'])


def test_a_new_form_suggests_what_this_person_last_saved(office):
    app, admin, acme, globex = office
    editor = client(app, 'editor')
    assert editor('GET', '/api/expense/remembered')[:2] == (200, {'values': {}})
    status, saved, _ = editor('POST', '/api/expense', {'supplier': acme, 'category': 'travel', 'memo': 'Taxi', 'amount': '12.00'})
    assert status == 201, saved
    assert editor('GET', '/api/expense/remembered')[1] == {'values': {'supplier': acme, 'category': 'travel', 'memo': 'Taxi'}}
    # The last save wins, an update included; a cleared value is forgotten.
    assert patch(editor, f"/api/expense/{saved['id']}", {'category': 'meals', 'memo': ''})[0] == 200
    assert editor('GET', '/api/expense/remembered')[1] == {'values': {'supplier': acme, 'category': 'meals'}}
    # Each person has their own; a role that cannot create gets nothing.
    assert admin('GET', '/api/expense/remembered')[1] == {'values': {}}
    admin('POST', '/api/expense', {'supplier': globex, 'category': 'office'})
    assert admin('GET', '/api/expense/remembered')[1]['values'] == {'supplier': globex, 'category': 'office'}
    assert editor('GET', '/api/expense/remembered')[1]['values']['supplier'] == acme
    assert client(app, 'viewer')('GET', '/api/expense/remembered')[1] == {'values': {}}
    assert editor('POST', '/api/expense/remembered', {})[0] in (404, 405)
    schema = fields_of(admin, 'expense')
    assert schema['supplier']['remember'] is True and 'remember' not in schema['amount']


def test_documents_remember_only_what_the_person_may_still_write_and_read(office):
    from evlet import qb
    app, admin, acme, _ = office
    editor = client(app, 'editor')
    assert admin('POST', '/api/bill', {'supplier': acme, 'terms': 45, 'amount': '10.00'})[0] == 201
    assert admin('GET', '/api/bill/remembered')[1] == {'values': {'supplier': acme, 'terms': 45}}
    assert editor('POST', '/api/bill', {'terms': 60, 'amount': '5.00'})[0] == 201
    # The editor may not write supplier, so it is never suggested to them.
    assert editor('GET', '/api/bill/remembered')[1] == {'values': {'terms': 60}}
    # A remembered Link to a record that is gone is dropped.
    with app.database.transaction() as tx:
        tx.connection.run(qb.delete('bill'))
        tx.delete(Supplier, acme)
    assert admin('GET', '/api/bill/remembered')[1] == {'values': {'terms': 45}}


def test_remember_is_checked_on_the_field():
    with pytest.raises(ValueError, match='remember must be True or False'):
        Text(remember='yes')
    for field in (lambda: Text(remember=True, read_only=True), lambda: Currency(remember=True, stored=False),
                  lambda: Text(remember=True, fetch='supplier.code')):
        with pytest.raises(ValueError, match='remember=True suggests'):
            field()
    assert field_schema(Select(['a'], remember=True))['remember'] is True



def test_standard_filter_is_checked_on_the_field_and_reaches_the_screen_schema():
    with pytest.raises(ValueError, match='standard_filter must be True or False'):
        Text(standard_filter='yes')
    for field in (lambda: Text(standard_filter=True, hidden=True), lambda: Currency(standard_filter=True, stored=False)):
        with pytest.raises(ValueError, match='standard_filter=True needs'):
            field()
    assert field_schema(Select(['a'], standard_filter=True))['standard_filter'] is True
    assert 'standard_filter' not in field_schema(Text())

# default=CurrentUser

def test_current_user_fills_the_field_on_create_and_fits_a_row_scope(office):
    app, admin, _, _ = office
    editor = client(app, 'editor')
    me = editor('GET', '/api/auth/session')[1]['user']
    status, note, _ = editor('POST', '/api/note', {'title': 'Mine'})
    assert status == 201 and (note['owner'], note['author_id']) == ('editor', me['id'])
    # A value sent by the caller wins, and the row scope still applies to it.
    assert admin('POST', '/api/note', {'title': 'For editor', 'owner': 'editor'})[1]['owner'] == 'editor'
    assert editor('POST', '/api/note', {'title': 'Not mine', 'owner': 'someone'})[0] in (403, 404)
    # Only on create: an update keeps the saved owner.
    assert patch(admin, f"/api/note/{note['id']}", {'title': 'Renamed'})[1]['owner'] == 'editor'
    owner = fields_of(admin, 'note')['owner']
    assert owner['default_kind'] == 'user' and 'default' not in owner
    with app.business.context(User(1, 'admin', 'admin')) as context:
        assert context.create(Note, title='From Python')['owner'] == 'admin'
    # A read-only owner is filled but not rewritten.
    status, locked, _ = editor('POST', '/api/locked', {'title': 'Mine'})
    assert status == 201 and locked['owner'] == 'editor'
    assert patch(editor, f"/api/locked/{locked['id']}", {'owner': 'admin'})[0] in (403, 422)
    assert editor('GET', f"/api/locked/{locked['id']}")[1]['owner'] == 'editor'


def test_current_user_is_for_text_and_whole_number_fields():
    with pytest.raises(ValueError, match='CurrentUser'):
        Email(default=CurrentUser)
    with pytest.raises(ValueError, match='CurrentUser'):
        Link(Note, default=CurrentUser)


def test_a_context_without_a_user_refuses_with_a_plain_message(office):
    app, _, _, _ = office
    with app.business.context(None) as context:
        for call in (lambda: context.create(Note, title='x'), lambda: context.get(Note, 1), lambda: context.list(Note)):
            with pytest.raises(ValueError, match='needs a User'):
                call()

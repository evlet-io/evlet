"""Record meaning: key fields, discovered and declared relations, related-record routes and attachment limits."""

import json
from urllib.parse import quote

import pytest

from evlet import (Application, Attachments, Child, ChildTable, Currency, Database, Date, Integer, Link, LocalAuth, LongText,
                   Model, Registry, Related, Rule, Table, Text)
from evlet.ui.metadata import view_for
from support import client
from support_records import ALL, ORIGINS, schema_entry


class Customer(Model):
    permissions = ALL
    customer_name = Text(required=True)
    notes = LongText(default='')

    class Meta:
        key_fields = ('customer_name',)


class Invoice(Model):
    permissions = {**ALL, 'viewer': Rule(('read',), read_fields=('number', 'customer'))}
    number = Text(required=True)
    customer = Link(Customer)
    total = Currency(default=0)
    secret = Text(default='')
    original = Link('invoice')
    internal = Link(Customer, hidden=True)

    class Line(Child):
        description = Text(default='')
        customer = Link(Customer)

    lines = Table(Line)

    class Meta:
        key_fields = ('customer', 'total', 'secret')
        relations = (Related('payment', 'invoice', label='Payments received', limit=2, order=('-amount', 'id')),)
        attachments = Attachments(max_files=2, max_size=4)


class Payment(Model):
    # Editors see only their own payments; viewers cannot read amounts or order by them.
    permissions = {**ALL, 'editor': Rule(('read', 'create', 'update'), scope=lambda user: {'owner': user.id}),
                   'viewer': Rule(('read',), read_fields=('invoice', 'paid_on', 'owner'))}
    invoice = Link(Invoice, required=True)
    refund_of = Link(Invoice)
    amount = Currency(default=0)
    paid_on = Date()
    owner = Integer(default=0)


class Audit(Model):
    # Only administrators read audits.
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    invoice = Link(Invoice)


MODELS = (Customer, Invoice, Payment, Audit)


def application(database, **options):
    return Application(database, auth=LocalAuth(database, origins=ORIGINS, secure_cookies=False, allow_setup=True), **options)


# Declarations

def test_reverse_links_are_discovered_named_ordered_and_limited():
    meaning = Registry(*MODELS).meaning
    # The declared relation comes first, then the rest by name; a self Link is included, the hidden
    # Link and the Table row's Link are not.
    assert [(item.name, item.label, item.limit, item.order) for item in meaning[Invoice].relations] == [
        ('payment.invoice', 'Payments received', 2, ('-amount', 'id')),
        ('audit.invoice', 'Audits', 10, ('-id',)),
        ('invoice.original', 'Invoices', 10, ('-id',)),
        ('payment.refund_of', 'Payments (Refund of)', 10, ('-id',)),
    ]
    assert [item.name for item in meaning[Customer].relations] == ['invoice.customer']
    assert meaning[Invoice].key_fields == ('customer', 'total', 'secret')
    assert meaning[Payment].relations == () and meaning[Payment].key_fields == ()


def test_related_can_hide_a_discovered_relation():
    class Hidden(Model):
        title = Text(default='')

        class Meta:
            relations = (Related('ticket', 'hidden', hidden=True),)

    class Ticket(Model):
        hidden = Link(Hidden)
        other = Link(Hidden)

    assert [item.name for item in Registry(Hidden, Ticket).meaning[Hidden].relations] == ['ticket.other']


@pytest.mark.parametrize('meta, message', [
    ({'key_fields': ('missing',)}, 'key_fields'),
    ({'key_fields': ('lines',)}, 'key_fields'),
    ({'key_fields': ('hidden_note',)}, 'key_fields'),
    ({'key_fields': ('title', 'title')}, 'key_fields'),
    ({'key_fields': 'title'}, 'key_fields'),
    ({'key_fields': tuple(f'f{i}' for i in range(9))}, 'key_fields'),
    ({'key_fields': (['title'],)}, 'key_fields'),
    ({'key_fields': ({'a': 1},)}, 'key_fields'),
    ({'key_fields': (None,)}, 'key_fields'),
    ({'key_fields': ['title', ['x']]}, 'key_fields'),
    ({'relations': Related('note', 'owner')}, 'tuple of Related'),
    ({'relations': (Related('note', 'missing'),)}, 'must be a Link'),
    ({'relations': (Related('note', 'text'),)}, 'must be a Link'),
    ({'relations': (Related('note', 'secret_owner'),)}, 'hidden Link'),
    ({'relations': (Related('note', 'owner'), Related('note', 'owner', label='Again'))}, 'declared twice'),
    ({'relations': (Related('note', 'owner', order='missing'),)}, 'stored fields'),
    ({'attachments': (1, 2)}, 'Attachments'),
    ({'unknown': 1}, 'Owner.Meta.unknown is not a Meta option'),
    ({'open_ins': 'page'}, 'did you mean open_in?'),
    ({'open_in': 'drawer'}, 'Owner.Meta.open_in must be "page" or "panel", not'),
])
def test_meaning_metadata_is_validated_at_registration(meta, message):
    row = type('Row', (Child,), {'text': Text(default='')})
    fields = {f'f{i}': Text(default='') for i in range(9)}
    owner = type('Owner', (Model,), {'title': Text(default=''), 'hidden_note': Text(default='', hidden=True),
                                     'lines': Table(row), **fields, 'Meta': type('Meta', (), meta)})
    note = type('Note', (Model,), {'owner': Link(owner), 'secret_owner': Link(owner, hidden=True), 'text': Text(default='')})
    with pytest.raises(ValueError, match=message):
        Registry(owner, note)


@pytest.mark.parametrize('arguments', [
    {'limit': 0}, {'limit': 101}, {'limit': True}, {'order': ()}, {'order': ('a', 'b', 'c', 'd')}, {'order': 'Bad'},
    {'label': ''}, {'hidden': 1},
])
def test_related_arguments_are_checked(arguments):
    with pytest.raises(ValueError):
        Related('payment', 'invoice', **arguments)


@pytest.mark.parametrize('arguments', [{'max_files': 0}, {'max_files': 11}, {'max_size': 0}, {'max_size': 1024 * 1024 + 1},
                                       {'max_files': 2.0}, {'max_size': True}])
def test_attachment_limits_stay_within_the_framework_maximums(arguments):
    with pytest.raises(ValueError):
        Attachments(**arguments)


def test_open_in_says_how_a_list_opens_records():
    ticket = type('Ticket', (Model,), {'title': Text(default=''), 'Meta': type('Meta', (), {'open_in': 'panel'})})
    assert view_for(ticket)['open_in'] == 'panel'
    assert view_for(type('Plain', (Model,), {'title': Text(default='')}))['open_in'] == 'page'


def test_table_rows_cannot_declare_meaning():
    row = type('Row', (Child,), {'text': Text(default=''), 'Meta': type('Meta', (), {'key_fields': ('text',)})})
    with pytest.raises(ValueError, match='root models'):
        Registry(type('Owner', (Model,), {'lines': Table(row)}))


def test_subclasses_apply_inherited_relations_that_point_to_them():
    class Base(Model):
        title = Text(default='')

        class Meta:
            key_fields = ('title',)
            relations = (Related('entry', 'base', label='Entries'),)

    class Special(Base):
        pass

    class Entry(Model):
        base = Link(Base)
        special = Link(Special)

    meaning = Registry(Base, Special, Entry).meaning
    assert [(item.name, item.label) for item in meaning[Base].relations] == [('entry.base', 'Entries')]
    # The inherited Related names Entry.base, which points to Base, so Special keeps the defaults.
    assert [(item.name, item.label) for item in meaning[Special].relations] == [('entry.special', 'Entries')]
    assert meaning[Special].key_fields == ('title',)


def test_a_subclass_redeclaring_meta_is_checked_strictly():
    class Base(Model):
        title = Text(default='')

    class Special(Base):
        class Meta:
            relations = (Related('entry', 'base'),)

    class Entry(Model):
        base = Link(Base)

    with pytest.raises(ValueError, match='must be a Link to Special'):
        Registry(Base, Special, Entry)


def test_child_table_models_are_not_relations_and_cannot_declare_meaning(tmp_path):
    class Folder(Model):
        title = Text(default='')

    class Page(Model):
        folder = Link(Folder, required=True)
        title = Text(default='')

    class Shelf(Model):
        folder = Link(Folder)

    app = application(Database(tmp_path / 'child.sqlite3', Registry(Folder, Page, Shelf)),
                      children=(ChildTable(Folder, 'pages', Page, 'folder', 'Pages'),))
    assert [item.name for item in app.business.relations[Folder]] == ['shelf.folder']
    # Application attachments on a child table model are accepted, though child rows have no route of their own.
    app = application(Database(tmp_path / 'child.sqlite3', Registry(Folder, Page)), attachments=(Page,),
                      children=(ChildTable(Folder, 'pages', Page, 'folder', 'Pages'),))
    assert Page in app.business.attachments
    for meta in ({'attachments': Attachments()}, {'key_fields': ('title',)}, {'relations': (Related('leaf', 'page'),)}):
        page = type('Page', (Model,), {'folder': Link(Folder, required=True), 'title': Text(default=''), 'Meta': type('Meta', (), meta)})
        leaf = type('Leaf', (Model,), {'page': Link(page)})
        with pytest.raises(ValueError, match='child table'):
            application(Database(tmp_path / 'child.sqlite3', Registry(Folder, page, leaf)),
                        children=(ChildTable(Folder, 'pages', page, 'folder', 'Pages'),))

    class Binder(Model):
        title = Text(default='')

        class Meta:
            relations = (Related('sheet', 'binder'),)

    class Sheet(Model):
        binder = Link(Binder, required=True)

    with pytest.raises(ValueError, match='child table'):
        application(Database(tmp_path / 'child.sqlite3', Registry(Binder, Sheet)),
                    children=(ChildTable(Binder, 'sheets', Sheet, 'binder', 'Sheets'),))


# Over HTTP

@pytest.fixture(scope='module')
def related(serve_shared):
    """Invoices with payments by the editor (2) and others; tests only read them."""
    app = serve_shared(*MODELS)
    admin = client(app)
    customer = admin('POST', '/api/customer', {'customer_name': 'Acme'})[1]['id']
    invoice = admin('POST', '/api/invoice', {'number': 'INV-1', 'customer': customer})[1]['id']
    other = admin('POST', '/api/invoice', {'number': 'INV-2', 'customer': customer})[1]['id']
    for amount, owner, target in (('5', 2, invoice), ('9', 0, invoice), ('7', 2, invoice), ('1', 2, other)):
        assert admin('POST', '/api/payment', {'invoice': target, 'amount': amount, 'owner': owner})[0] == 201
    return app, invoice, admin, client(app, 'editor'), client(app, 'viewer')


def test_the_schema_exposes_meaning_filtered_by_permissions(related):
    app, invoice, admin, editor, viewer = related
    entry = schema_entry(admin, 'invoice')
    assert entry['key_fields'] == ['customer', 'total', 'secret']
    assert [item['name'] for item in entry['relations']] == ['payment.invoice', 'audit.invoice', 'invoice.original', 'payment.refund_of']
    assert entry['relations'][0] == {'name': 'payment.invoice', 'label': 'Payments received', 'model': 'payment',
                                     'link': 'invoice', 'limit': 2, 'order': ['-amount', 'id']}
    assert entry['attachments'] is True and entry['attachment_limits'] == {'max_files': 2, 'max_size': 4}
    assert schema_entry(admin, 'customer')['key_fields'] == ['customer_name']
    assert 'attachment_limits' not in schema_entry(admin, 'customer') and 'key_fields' not in schema_entry(admin, 'payment')
    # The viewer reads only number and customer of an invoice, cannot read audits, and cannot see
    # the parent or refund Links (an unreadable field hides its relation).
    entry = schema_entry(viewer, 'invoice')
    assert entry['key_fields'] == ['customer'] and [item['name'] for item in entry['relations']] == ['payment.invoice']


def test_related_records_respect_row_scope_order_and_limits(related):
    app, invoice, admin, editor, viewer = related
    base = f'/api/invoice/{invoice}/related/payment.invoice'
    status, page, _ = admin('GET', base)
    assert status == 200 and page['total'] == 3 and page['limit'] == 2
    assert [item['amount'] for item in page['items']] == ['9.00', '7.00']
    assert [item['amount'] for item in admin('GET', base + '?limit=5&offset=1')[1]['items']] == ['7.00', '5.00']
    # The editor's row scope applies: only their own payments are listed and counted.
    page = editor('GET', base)[1]
    assert page['total'] == 2 and [item['amount'] for item in page['items']] == ['7.00', '5.00']
    # The viewer cannot read amounts, so only the readable part of the order (id) applies.
    page = viewer('GET', base + '?limit=5')[1]
    assert page['total'] == 3 and all('amount' not in item for item in page['items'])
    assert [item['id'] for item in page['items']] == sorted(item['id'] for item in page['items'])
    assert viewer('GET', f'/api/invoice/{invoice}/related/audit.invoice')[0] == 404
    assert admin('GET', f'/api/invoice/{invoice}/related/audit.invoice')[0] == 200
    # The list filter gives the same rows when the owning model has no row scope.
    assert editor('GET', '/api/payment?filters=' + quote(json.dumps({'invoice': invoice})))[1]['total'] == 2


def test_one_read_counts_every_relation_the_role_can_see(related):
    app, invoice, admin, editor, viewer = related
    counts = f'/api/invoice/{invoice}/related'
    status, body, _ = admin('GET', counts)
    assert status == 200 and body['counts']['payment.invoice'] == 3 and body['counts']['audit.invoice'] == 0
    assert editor('GET', counts)[1]['counts']['payment.invoice'] == 2
    assert viewer('GET', counts)[1]['counts'] == {'payment.invoice': 3}


@pytest.mark.parametrize('method, path, status', [
    ('GET', '/related/nothing', 404), ('GET', '/related?limit=5', 422), ('POST', '/related', 405),
    ('GET', '/related/payment.invoice?limit=0', 422), ('GET', '/related/payment.invoice?sort=amount', 422),
    ('POST', '/related/payment.invoice', 405),
])
def test_the_related_routes_refuse_bad_requests(related, method, path, status):
    app, invoice, admin, editor, viewer = related
    assert admin(method, f'/api/invoice/{invoice}{path}', {} if method == 'POST' else None)[0] == status


def test_the_related_routes_need_an_existing_owning_record(related):
    admin = related[2]
    assert admin('GET', '/api/invoice/999/related')[0] == 404
    assert admin('GET', '/api/invoice/999/related/payment.invoice')[0] == 404


def test_related_records_need_a_readable_owning_record(serve):
    class Account(Model):
        permissions = {**ALL, 'editor': Rule(('read', 'create', 'update'), scope=lambda user: {'owner': user.id})}
        title = Text(default='')
        owner = Integer(default=0)

    class Entry(Model):
        permissions = ALL
        account = Link(Account)
        memo = Text(default='')

    app = serve(Account, Entry)
    admin, editor = client(app), client(app, 'editor')
    hidden = admin('POST', '/api/account', {'title': 'Hidden', 'owner': 0})[1]['id']
    admin('POST', '/api/entry', {'account': hidden, 'memo': 'x'})
    # The account is outside the editor's scope, so its related entries are not listed.
    assert editor('GET', f'/api/account/{hidden}/related/entry.account')[0] == 404
    assert editor('GET', f'/api/account/{hidden}/related')[0] == 404
    # Filtering entries by a scoped Link stays refused.
    assert editor('GET', '/api/entry?filters=' + quote(json.dumps({'account': hidden})))[0] == 403
    mine = editor('POST', '/api/account', {'title': 'Mine', 'owner': 2})[1]['id']
    admin('POST', '/api/entry', {'account': mine, 'memo': 'y'})
    page = editor('GET', f'/api/account/{mine}/related/entry.account')[1]
    assert page['total'] == 1 and page['items'][0]['memo'] == 'y'


def test_related_order_skips_what_a_role_cannot_order_by(serve):
    class Owner(Model):
        permissions = ALL
        title = Text(default='')

        class Meta:
            relations = (Related('item', 'owner', order=('-secret', '-amount')),)

    class Secret(Model):
        # Editors see no secrets, so ordering by the Link would reveal which items point to one.
        permissions = {**ALL, 'editor': Rule(('read',), scope=lambda user: {'owner': -1})}
        owner = Integer(default=0)

    class Item(Model):
        permissions = {**ALL, 'viewer': Rule(('read',), read_fields=('owner', 'secret'))}
        owner = Link(Owner)
        secret = Link(Secret)
        amount = Currency(default=0)

    class Folder(Model):
        permissions = ALL
        title = Text(default='')

        class Meta:
            relations = (Related('sheet', 'folder', order=('-amount',)),)

    class Sheet(Model):
        permissions = {**ALL, 'viewer': Rule(('read',), read_fields=('folder',))}
        folder = Link(Folder)
        amount = Currency(default=0)

    app = serve(Owner, Secret, Item, Folder, Sheet)
    admin, editor, viewer = client(app), client(app, 'editor'), client(app, 'viewer')
    owner = admin('POST', '/api/owner', {'title': 'a'})[1]['id']
    secret = admin('POST', '/api/secret', {})[1]['id']
    ids = [admin('POST', '/api/item', {'owner': owner, 'secret': value, 'amount': amount})[1]['id']
           for value, amount in ((None, '1'), (secret, '2'), (None, '3'))]
    assert editor('GET', '/api/item?order_by=-secret')[0] == 403
    url = f'/api/owner/{owner}/related/item.owner'
    # The editor may not order by the scoped Link, so only the amount applies.
    assert [item['id'] for item in editor('GET', url)[1]['items']] == ids[::-1]
    # The viewer cannot read amounts and may order by the Link (Secret has no scope for viewers).
    assert [item['id'] for item in viewer('GET', url)[1]['items']][0] == ids[1]
    orders = {name: schema_entry(who, 'owner')['relations'][0]['order'] for name, who in (('admin', admin), ('editor', editor), ('viewer', viewer))}
    assert orders == {'admin': ['-secret', '-amount'], 'editor': ['-amount'], 'viewer': ['-secret']}
    # With nothing readable left to order by, the schema falls back to the id.
    assert schema_entry(viewer, 'folder')['relations'][0]['order'] == ['-id']
    assert schema_entry(admin, 'folder')['relations'][0]['order'] == ['-amount']


def test_attachment_limits_from_meta_are_enforced(serve):
    class Note(Model):
        title = Text(default='')

        class Meta:
            attachments = Attachments(max_files=1, max_size=1)

    admin = client(serve(*MODELS, Note))
    invoice = admin('POST', '/api/invoice', {'number': 'INV-1'})[1]['id']
    path = f'/api/invoice/{invoice}/attachments'
    status, body, _ = admin('POST', path, {'name': 'big.txt', 'content': 'YWJjZGU='})
    assert status == 422 and body['fields']['attachment'] == 'Use a nonempty file up to 4 bytes'
    assert admin('POST', path, {'name': 'a.txt', 'content': 'YWJjZA=='})[0] == 201
    assert admin('POST', path, {'name': 'b.txt', 'content': 'YQ=='})[0] == 201
    status, body, _ = admin('POST', path, {'name': 'c.txt', 'content': 'YQ=='})
    assert status == 422 and body['fields']['attachment'] == 'Use at most 2 attachments per record'
    # Customers have no attachments.
    customer = admin('POST', '/api/customer', {'customer_name': 'Acme'})[1]['id']
    assert admin('GET', f'/api/customer/{customer}/attachments')[0] == 404
    # The messages use the singular for one.
    note = admin('POST', '/api/note', {'title': 'x'})[1]['id']
    status, body, _ = admin('POST', f'/api/note/{note}/attachments', {'name': 'a.txt', 'content': 'YWI='})
    assert status == 422 and body['fields']['attachment'] == 'Use a nonempty file up to 1 byte'
    assert admin('POST', f'/api/note/{note}/attachments', {'name': 'a.txt', 'content': 'YQ=='})[0] == 201
    status, body, _ = admin('POST', f'/api/note/{note}/attachments', {'name': 'b.txt', 'content': 'YQ=='})
    assert body['fields']['attachment'] == 'Use at most 1 attachment per record'


def test_application_attachments_keep_defaults_and_meta_wins(serve):
    admin = client(serve(*MODELS, attachments=(Customer, Invoice)))
    assert schema_entry(admin, 'customer')['attachment_limits'] == {'max_files': 10, 'max_size': 1024 * 1024}
    assert schema_entry(admin, 'invoice')['attachment_limits'] == {'max_files': 2, 'max_size': 4}
    customer = admin('POST', '/api/customer', {'customer_name': 'Acme'})[1]['id']
    path = f'/api/customer/{customer}/attachments'
    for index in range(10):
        assert admin('POST', path, {'name': f'{index}.txt', 'content': 'YQ=='})[0] == 201
    status, body, _ = admin('POST', path, {'name': 'x.txt', 'content': 'YQ=='})
    assert status == 422 and body['fields']['attachment'] == 'Use at most 10 attachments per record'

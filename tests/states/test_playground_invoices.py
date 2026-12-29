"""Playground invoice names from the naming series, upgrades that keep old numbers, and idempotent creates."""

import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor

from evlet import (Boolean, Child, Currency, Database, Date, DateTime, Decimal, Integer, Link, LongText, Model, Naming, Policy,
                   Registry, Rule, Select, Series, Table, Text, depends, framework, qb)
from examples.playground.items import core_fields, item_fields
from examples.playground.models import Customer, Invoice, Project, ProjectTask, registry
from support import client
from support_states import ALL, signed, start

KEY = {b'idempotency-key': b'create-test-001'}
# The currencies of the Playground at 0006, before 0019 added KWD and XCR.
CURRENCIES = ['AED', 'SAR', 'USD', 'EUR', 'INR']


def settle_free(database, model, **values):
    """Create in a database without its application, where derive() does not run."""
    with database.transaction() as tx, tx.maintenance():
        return tx.create(model, **values)


def customer(api):
    status, body, _ = api('POST', '/api/customer', {'customer_name': 'Al Sahra Trading'})
    assert status == 201, body
    return body['id']


def invoice(api, owner, reference, **values):
    status, body, _ = api('POST', '/api/invoice', {'customer': owner, 'reference': reference, 'total': '100.00', **values})
    assert status == 201, body
    return body


def test_new_invoices_are_numbered_from_the_posting_date_year(secured):
    editor = client(secured, 'editor')
    owner = customer(editor)
    first = invoice(editor, owner, 'PO-1', posting_date='2026-03-01')
    second = invoice(editor, owner, 'PO-2', posting_date='2026-12-31')
    # A new year starts a new counter.
    january = invoice(editor, owner, 'PO-3', posting_date='2027-01-01')
    assert (first['name'], second['name'], january['name']) == ('INV-2026-00001', 'INV-2026-00002', 'INV-2027-00001')
    # Without a title source the invoice's title is its name, and the old number field is gone.
    assert first['title'] == 'INV-2026-00001' and 'number' not in first
    # Without a posting date the year is the creation day's, in the instance timezone.
    assert re.fullmatch(r'INV-\d{4}-\d{5}', invoice(editor, owner, 'PO-4')['name'])
    listed = editor('GET', '/api/invoice?limit=10&offset=0&q=INV-2026-00002')[1]['items']
    assert [item['reference'] for item in listed] == ['PO-2']


def test_the_name_cannot_be_sent_on_create_and_edits_keep_it(secured):
    editor = client(secured, 'editor')
    owner = customer(editor)
    status, body, _ = editor('POST', '/api/invoice', {'customer': owner, 'reference': 'PO-1', 'total': '10.00', 'name': 'MINE'})
    assert status == 422 and body['fields']['name'] == 'Assigned on save'
    created = invoice(editor, owner, 'PO-1', posting_date='2026-03-01')
    url = f"/api/invoice/{created['id']}"

    def edit(path, values):
        return editor('PATCH', path, values, headers={b'if-match': editor('GET', path)[2][b'etag']})
    # Editing the invoice, even into another year, keeps its name.
    status, edited, _ = edit(url, {'total': '250.00', 'posting_date': '2027-02-01'})
    assert status == 200 and (edited['total'], edited['name'], edited['title']) == ('250.00', 'INV-2026-00001', 'INV-2026-00001'), edited
    # Once assigned, a name changes through the normal edit; a taken name is refused.
    status, renamed, _ = edit(url, {'name': 'INV-2026-09999'})
    assert status == 200 and (renamed['id'], renamed['name'], renamed['title']) == (created['id'], 'INV-2026-09999', 'INV-2026-09999')
    other = invoice(editor, owner, 'PO-2', posting_date='2026-03-02')
    assert other['name'] == 'INV-2026-00002'
    assert edit(f"/api/invoice/{other['id']}", {'name': 'INV-2026-09999'})[0] in (409, 422)
    assert client(secured, 'viewer')('PATCH', url, {'name': 'INV-2026-00007'})[0] == 403


def test_invoice_permissions_and_schema(secured):
    owner = customer(client(secured, 'editor'))
    assert client(secured, 'viewer')('POST', '/api/invoice', {'customer': owner, 'reference': 'PO-1', 'total': '10.00'})[0] == 403
    for role in ('admin', 'editor', 'viewer'):
        model = next(item for item in client(secured, role)('GET', '/api/schema')[1]['models'] if item['name'] == 'invoice')
        fields = {item['name']: item for item in model['fields']}
        assert 'number' not in fields
        assert model['naming']['field'] == 'name' and model['naming']['assign_on'] == 'create' and model['title_field'] == 'title'
        assert {'name', 'title'} <= set(model['search_fields'])
        assert (fields['name']['required'], fields['name']['placeholder'], fields['name']['hidden']) == (False, 'Assigned on save', False)
        assert fields['title']['read_only'] and fields['title']['hidden']


def test_concurrent_creates_get_distinct_numbers(secured, http_capacity):
    http_capacity(write=8)
    editor = client(secured, 'editor')
    owner = customer(editor)
    with ThreadPoolExecutor(max_workers=8) as pool:
        names = list(pool.map(lambda index: invoice(editor, owner, f'PO-{index}', posting_date='2026-05-01')['name'], range(16)))
    assert sorted(names) == [f'INV-2026-{index:05}' for index in range(1, 17)]


# Upgrades from older Playground databases

def registry_0006():
    """The Playground models as migration 0006_invoice_number left them: invoices numbered into `number`."""
    class Customer(Model):
        name = Text(required=True, max_length=120)
        email = Text(max_length=254)
        active = Boolean(required=True, default=True)
        currency = Select(CURRENCIES, required=True, default='AED')
        notes = LongText()

    class Invoice(Model):
        class Meta:
            naming = Naming('number', Series('INV-{YYYY}-{#####}'), date_field='posting_date')
        customer = Link(Customer, required=True)
        reference = Text(required=True, unique=True, max_length=40)
        total = Currency(required=True, minimum='0.01')
        posting_date = Date()
        status = Select(['draft', 'sent'], required=True, default='draft')
        tax_rate = Decimal(scale=4, minimum='0', maximum='100', default='0.0000')
        number = Text(unique=True, max_length=40)

    class Payment(Model):
        invoice = Link(Invoice, required=True)
        reference = Text(required=True, unique=True, max_length=40)
        amount = Currency(required=True, minimum='0.01')
        received_at = DateTime()
        currency = Select(CURRENCIES, required=True, default='AED')

    class Project(Model):
        name = Text(required=True, max_length=120)
        customer = Link(Customer)
        status = Select(['planned', 'active', 'done'], required=True, default='planned')
        budget = Currency(minimum='0', default='0.00')
        progress = Integer(minimum=0, maximum=100, default=0)
        starts_on = Date()
        notes = LongText()

    class ProjectTask(Model):
        project = Link(Project, required=True, index=True)
        title = Text(required=True, max_length=160)
        done = Boolean(required=True, default=False)

    class Price(Child):
        price_list = Select(['standard selling', 'wholesale', 'export', 'standard buying'], required=True, default='standard selling')
        customer = Link(Customer)
        currency = Select(CURRENCIES, required=True, default='AED')
        rate = Currency(minimum='0', default='0.00', currency='currency')
        min_qty = Integer(minimum=0, default=0)
        valid_from = Date()

    class Barcode(Child):
        barcode = Text(required=True, max_length=40)
        barcode_type = Select(['EAN', 'UPC', 'Code 128'], default='EAN')

    Item = type('Item', (Model,), {'__module__': __name__, **core_fields(), **item_fields(), 'prices': Table(Price), 'barcodes': Table(Barcode)})
    return Registry(Customer, Invoice, Payment, Project, ProjectTask, Item)


def columns(path, table):
    with sqlite3.connect(path) as connection:
        found = [row[1] for row in connection.execute(f'PRAGMA table_info({table})')]
    connection.close()
    return found


def milestone_one(path):
    """A Milestone 1 database with an invoice from before numbering."""
    from examples.playground.migrate import legacy_registry
    old = Database(path, legacy_registry())
    old.initialize()
    owner = old.create(old.registry.models['customer'], name='Preserved')
    unnumbered = old.create(old.registry.models['invoice'], customer=owner.id, reference='OLD-1', total='10.00')
    old.close()
    return owner, unnumbered


def test_an_upgraded_playground_keeps_invoice_numbers_as_names_and_continues_the_series(tmp_path):
    from examples.playground.migrate import migrations
    path = tmp_path / 'playground.sqlite3'
    owner, unnumbered = milestone_one(path)
    # Upgraded to 0006, where the naming series numbered invoices into `number`.
    numbered = registry_0006()
    v6 = Database(path, numbered)
    assert v6.migrate(migrations[:6])[-1] == '0006_invoice_number'
    first = v6.create(numbered.models['invoice'], customer=owner.id, reference='N-1', total='5.00', posting_date='2026-03-01')
    second = v6.create(numbered.models['invoice'], customer=owner.id, reference='N-2', total='6.00', posting_date='2026-04-01')
    assert (first.number, second.number) == ('INV-2026-00001', 'INV-2026-00002')
    v6.close()
    # Evlet before record names made no standard columns: drop the ones today's initialize() added, so the
    # file is what an older Playground left behind. Its project was saved with the old `name` field.
    with sqlite3.connect(path) as connection:
        for table in ('customer', 'invoice', 'payment'):
            present = {row[1] for row in connection.execute(f'PRAGMA table_info({table})')}
            if 'name' in present and table != 'customer':
                connection.execute(f'DROP INDEX IF EXISTS evlet_{table}_name_unique')
                connection.execute(f'ALTER TABLE {table} DROP COLUMN name')
            if 'title' in present:
                connection.execute(f'ALTER TABLE {table} DROP COLUMN title')
        connection.execute("INSERT INTO project (name, customer, status, budget, progress) VALUES ('Fit-out', ?, 'planned', '0.00', 0)",
                           (owner.id,))
    connection.close()
    assert 'title' not in columns(path, 'invoice') and 'number' in columns(path, 'invoice')
    # evlet migrate: app migrations first, then the framework step.
    current = Database(path, registry)
    assert current.migrate(migrations) == [migration.name for migration in migrations[6:]]
    assert '0003_record_names' in framework.upgrade(current)
    assert not framework.pending(current)
    assert {'name', 'title', 'customer_name'} <= set(columns(path, 'customer')) and 'number' not in Invoice.__fields__
    # Numbers became names, the unnumbered invoice stays unnamed, and every title is filled.
    assert [current.get(Invoice, record.id).name for record in (unnumbered, first, second)] == [None, 'INV-2026-00001', 'INV-2026-00002']
    assert current.get(Invoice, first.id).title == 'INV-2026-00001' and current.get(Invoice, unnumbered.id).title == str(unnumbered.id)
    assert (current.get(Customer, owner.id).customer_name, current.get(Customer, owner.id).title) == ('Preserved', 'Preserved')
    project = current.list(Project)[0]
    assert (project.title, project.name, project.docstate) == ('Fit-out', None, 'planned')
    # The series continues in the same counter: no name is issued twice.
    created = settle_free(current, Invoice, customer=owner.id, reference='NEW-1', total='20.00', posting_date='2026-06-01')
    assert (created.name, created.title) == ('INV-2026-00003', 'INV-2026-00003')
    assert settle_free(current, Invoice, customer=owner.id, reference='NEW-2', total='20.00', posting_date='2027-01-05').name == 'INV-2027-00001'
    current.close()


def test_a_database_initialized_from_milestone_models_upgrades(tmp_path):
    """The path `examples/playground/migrate.py upgrade` takes: never numbered (no counter table), migrated straight to today."""
    from examples.playground.migrate import migrations
    path = tmp_path / 'playground.sqlite3'
    owner, _ = milestone_one(path)
    current = Database(path, registry)
    assert '0008_record_names' in current.migrate(migrations)
    framework.upgrade(current)
    assert current.get(Customer, owner.id).title == 'Preserved'
    assert settle_free(current, Invoice, customer=owner.id, reference='NEW-1', total='20.00', posting_date='2026-06-01').name == 'INV-2026-00001'
    current.close()


# Idempotent creates (Idempotency-Key)

def test_a_retry_after_a_lost_answer_returns_the_same_record_and_rows(secured):
    person = client(secured, 'editor')
    values = {'title': 'One project', 'children': {'tasks': [{'title': 'Only task'}]}}
    original = person('POST', '/api/project', values, headers=KEY)
    assert original[0] == 201
    retry = person('POST', '/api/project', values, headers=KEY)
    assert retry[0] == 201 and retry[1]['id'] == original[1]['id']
    assert retry[1]['children']['tasks'][0]['id'] == original[1]['children']['tasks'][0]['id']
    assert retry[2][b'idempotency-replayed'] == b'true'
    assert secured.database.count(Project) == secured.database.count(ProjectTask) == 1


def test_a_plain_replay_answers_exactly_as_the_first_create(secured):
    person = client(secured, 'editor')
    values = {'customer_name': 'Same answer'}
    first = person('POST', '/api/customer', values, headers=KEY)
    replay = person('POST', '/api/customer', values, headers=KEY)
    assert first[0] == replay[0] == 201 and replay[1] == first[1]
    # The first create carries the ETag a replay carries, so a client can save without reloading.
    assert first[2][b'etag'] == replay[2][b'etag'] and b'idempotency-replayed' not in first[2]
    assert person('PATCH', '/api/customer/' + first[1]['id'], {'customer_name': 'Renamed'}, headers={b'if-match': first[2][b'etag']})[0] == 200


def test_concurrent_creates_with_one_key_commit_once(secured):
    person = client(secured, 'editor')
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(person, 'POST', '/api/customer', {'customer_name': 'Once'}, headers=KEY) for _ in range(2)]
        results = [request.result(timeout=10) for request in requests]
    assert [item[0] for item in results] == [201, 201]
    assert results[0][1]['id'] == results[1][1]['id'] and secured.database.count(Customer) == 1


def test_different_values_conflict_and_failed_validation_does_not_reserve_the_key(secured):
    person = client(secured, 'editor')
    assert person('POST', '/api/customer', {}, headers=KEY)[0] == 422
    assert person('POST', '/api/customer', {'customer_name': 'First'}, headers=KEY)[0] == 201
    assert person('POST', '/api/customer', {'customer_name': 'Different'}, headers=KEY)[0] == 409
    assert secured.database.count(Customer) == 1


def test_a_replay_applies_the_current_field_and_row_permissions(secured):
    person = client(secured, 'editor')
    values = {'customer_name': 'Customer', 'notes': 'Confidential'}
    first = person('POST', '/api/customer', values, headers=KEY)
    assert first[0] == 201 and first[1]['notes'] == 'Confidential'
    secured.business.policy = Policy(registry, rules={('editor', Customer): Rule(('read', 'create'), read_fields=('customer_name',))})
    replay = person('POST', '/api/customer', values, headers=KEY)
    assert replay[0] == 201 and 'notes' not in replay[1]
    secured.business.policy = Policy(registry, rules={('editor', Customer): Rule(('read', 'create'), scope=lambda user: {'active': False})})
    assert person('POST', '/api/customer', values, headers=KEY)[0] == 404
    assert secured.database.count(Customer) == 1


def test_a_key_is_scoped_to_its_account_and_expiry_allows_a_new_create(secured):
    editor, admin = client(secured, 'editor'), client(secured)
    values = {'customer_name': 'Shared values'}
    first = editor('POST', '/api/customer', values, headers=KEY)
    second = admin('POST', '/api/customer', values, headers=KEY)
    assert first[0] == second[0] == 201 and first[1]['id'] != second[1]['id']
    with secured.database.transaction() as tx:
        tx.connection.run(qb.update('evlet_create_requests', expires=0))
    third = editor('POST', '/api/customer', values, headers=KEY)
    assert third[0] == 201 and third[1]['id'] not in (first[1]['id'], second[1]['id'])


def test_an_invalid_key_is_refused_and_a_deleted_record_is_not_recreated(secured):
    person = client(secured, 'editor')
    values = {'customer_name': 'Once'}
    for key in (b'', b'x' * 129, b'has spaces', b'\xff'):
        assert person('POST', '/api/customer', values, headers={b'idempotency-key': key})[0] == 422
    first = person('POST', '/api/customer', values, headers=KEY)[1]
    etag = person('GET', '/api/customer/' + first['id'])[2][b'etag']
    assert person('DELETE', '/api/customer/' + first['id'], headers={b'if-match': etag})[0] == 204
    assert person('POST', '/api/customer', values, headers=KEY)[0] == 404
    assert secured.database.count(Customer) == 0


class Task(Child):
    hours = Decimal(default=0, minimum='0')
    amount = Currency(derived=True)


class Stage(Child):
    name = Text(default='')

    @depends('name')
    def spelled(self):
        return len(self.name)
    letters = Integer(query=spelled, stored=False)
    tasks = Table(Task)
    total = Currency(derived=True)


class Plan(Model):
    permissions = ALL
    hourly_rate = Currency(default=100)
    stages = Table(Stage)
    total = Currency(derived=True)

    def derive(self):
        for stage in self.stages:
            for task in stage.tasks:
                task.amount = task.hours * self.hourly_rate
            stage.total = sum(task.amount for task in stage.tasks)
        self.total = sum(stage.total for stage in self.stages)


def test_a_document_replay_answers_as_the_first_create_without_write_reports(tmp_path):
    app = start(tmp_path / 'plans.sqlite3', Plan)
    person = signed(app)
    values = {'children': {'stages': [{'_key': 'A', 'name': 'Design', 'children': {'tasks': [{'_key': 'a1', 'hours': '2'}, {'_key': 'a2', 'hours': '3'}]}},
                                      {'_key': 'B', 'name': 'Build', 'children': {'tasks': [{'_key': 'b1', 'hours': '4'}]}}]}}
    first = person('POST', '/api/plan', values, headers=KEY)
    replay = person('POST', '/api/plan', values, headers=KEY)
    assert first[0] == replay[0] == 201
    # Only the write itself reports the keys of new rows; the ETag never covers them.
    assert set(first[1]['_row_ids']) == {'A', 'B', 'a1', 'a2', 'b1'} and '_row_ids' not in replay[1]
    assert {key: value for key, value in first[1].items() if key != '_row_ids'} == replay[1]
    assert first[2][b'etag'] == replay[2][b'etag'] and replay[2][b'idempotency-replayed'] == b'true'
    assert replay[1]['total'] == '900.00'
    # Virtual (stored=False) results are part of both answers.
    assert [stage['letters'] for stage in replay[1]['children']['stages']] == [6, 5]
    assert replay[2][b'location'] == f"/api/plan/{first[1]['id']}".encode()
    app.database.close()

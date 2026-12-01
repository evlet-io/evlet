"""Instance fields (x_ columns added in Controls): adding and removing them, their rules, and every path that reads them."""

from concurrent.futures import ThreadPoolExecutor
import threading

import pytest

from evlet import (AddIndex, AnyLink, Application, Child, Currency, Decimal, Link, Migration, Model, Policy, Recompute,
                   Registry, Database, Rule, State, Table, Text)
from evlet.auth import User
from evlet.calc import F, round
from finite_fixtures import FiniteMeta
from support import client, http
from support_controls import add_user, build, field_of, local_auth, models, overrides, save, schema_of


def backups(app):
    folder = app.database.path.parent / 'backups'
    # Each backup is a set of files plus its manifest: count the manifests.
    return sorted(folder.glob('*.sqlite3.manifest.json')) if folder.exists() else []


def columns(app, table):
    with app.database._connection() as db:
        return [row[1] for row in db.execute(f'PRAGMA table_info({table})')]


def add_field(call, model, **body):
    return call('POST', f'/api/_controls/fields/{model}', {'type': 'Text', 'label': body.get('name', '').title(), **body})


def test_adding_and_removing_a_field_takes_backups_and_cleans_overrides(custom):
    admin = client(custom)
    status, added, _ = add_field(admin, 'Invoice', name='branch', label='Branch')
    assert status == 201 and added['name'] == 'x_branch' and len(backups(custom)) == 1
    assert 'x_branch' in columns(custom, 'invoice')
    assert admin('POST', '/api/invoice', {'customer': 'Gulf Steel', 'x_branch': 'dxb'})[1]['x_branch'] == 'dxb'
    assert field_of(schema_of(admin, 'invoice'), 'x_branch')['label'] == 'Branch'
    series = [{'id': 'dubai', 'label': 'Dubai', 'format': 'DXB-{####}', 'when': 'x_branch == "dxb"'},
              {'id': 'default', 'label': 'Invoices', 'format': 'INV-{YYYY}-{####}', 'when': ''}]
    assert save(admin, ('field', 'Invoice.x_branch', {'label': 'Branch code'}),
                ('list', 'Invoice', {'columns': ['reference', 'x_branch'], 'page_size': 50, 'sort': '-x_branch'}),
                ('layout', 'Invoice', [{'title': 'Main', 'fields': [{'name': 'customer', 'width': 6}, {'name': 'x_branch', 'width': 6}]}]),
                ('perm', 'editor|Invoice', {'ops': ['read'], 'read': ['reference', 'x_branch'], 'write': None, 'scope': None}),
                ('naming', 'Invoice', series))[0] == 200
    assert admin('POST', '/api/invoice', {'customer': 'Noor', 'x_branch': 'dxb'})[1]['reference'] == 'DXB-0001'
    status, removed, _ = admin('DELETE', '/api/_controls/fields/Invoice/x_branch')
    assert status == 200 and len(backups(custom)) == 2
    assert 'x_branch' not in columns(custom, 'invoice') and 'x_branch' not in custom.registry.models['invoice'].__declared_fields__
    values = {key: item['value'] for key, item in overrides(admin).items()}
    assert ('field', 'Invoice.x_branch') not in values
    assert values['list', 'Invoice'] == {'columns': ['reference'], 'page_size': 50, 'sort': '-id'}
    assert values['layout', 'Invoice'] == [{'title': 'Main', 'fields': [{'name': 'customer', 'width': 6}]}]
    assert values['perm', 'editor|Invoice']['read'] == ['reference']
    assert values['naming', 'Invoice'] == [series[1]]
    assert admin('GET', '/api/_controls/state')[1]['attention'] == []
    assert admin('POST', '/api/invoice', {'customer': 'Blue Dune'})[0] == 201
    with custom.database._connection() as db:
        details = [row[0] for row in db.execute("SELECT detail FROM evlet_audit WHERE area='Models' ORDER BY id")]
    assert details[0].startswith('Field added (Text)') and details[-1].startswith('Field removed with 5 overrides cleaned')


@pytest.mark.parametrize('body, field, message', [
    ({'name': 'Bad Name'}, 'name', 'Use lowercase letters'),
    ({'name': 'size', 'type': 'Blob'}, 'type', None),
    ({'name': 'kind', 'type': 'Select', 'options': ['one']}, 'options', None),
    ({'name': 'x_title'}, 'name', 'Lead already has a field called x_title.'),
    ({'name': 'title', 'label': ''}, 'label', None),
])
def test_a_new_field_is_checked(custom, body, field, message):
    admin = client(custom)
    assert add_field(admin, 'Lead', name='title')[0] == 201
    status, payload, _ = add_field(admin, 'Lead', **body)
    assert status == 422 and field in payload['fields'] and (message is None or message in payload['fields'][field]), payload


def test_select_link_and_required_fields_fill_existing_records(custom):
    admin = client(custom)
    assert admin('POST', '/api/lead', {'title': 'One'})[0] == 201
    status, payload, _ = add_field(admin, 'Lead', name='due', type='Date', required=True)
    assert status == 422 and '1 records already exist' in payload['fields']['default']
    assert add_field(admin, 'Lead', name='tier', type='Select', options=['gold', 'silver'], required=True, default='silver')[0] == 201
    assert admin('GET', '/api/lead')[1]['items'][0]['x_tier'] == 'silver'
    assert admin('POST', '/api/lead', {'title': 'Two', 'x_tier': None})[1]['fields'] == {'x_tier': 'This field is required'}
    assert add_field(admin, 'Lead', name='account', type='Link', target='customer')[0] == 201
    customer = admin('POST', '/api/customer', {'customer_name': 'Gulf Steel'})[1]
    assert admin('POST', '/api/lead', {'title': 'Three', 'x_tier': 'gold', 'x_account': customer['id']})[1]['x_account'] == customer['id']
    assert admin('DELETE', '/api/_controls/fields/Lead/x_account')[0] == 200
    assert admin('DELETE', '/api/_controls/fields/Lead/x_nothing')[0] == 404
    assert add_field(client(custom, 'editor'), 'Lead', name='a')[0] == 404


def test_old_sqlite_disables_removal_with_a_message(tmp_path, monkeypatch):
    from evlet import sqlite
    monkeypatch.setattr(sqlite, 'sqlite_version', lambda connection: '3.31.1')
    custom = build(tmp_path, *models())
    admin = client(custom)
    assert add_field(admin, 'Lead', name='grade', type='Integer')[0] == 201
    status, payload, _ = admin('DELETE', '/api/_controls/fields/Lead/x_grade')
    assert status == 409 and payload['error'].startswith('Removing a field needs SQLite 3.35 or later, and this server has 3.31.1.')
    assert admin('GET', '/api/_controls/state')[1]['remove_fields'] == payload['error']
    assert 'x_grade' in columns(custom, 'lead')
    custom.database.close()


def test_a_second_process_and_a_restart_pick_up_an_instance_field(tmp_path):
    first, second = build(tmp_path, *models()), build(tmp_path, *models())
    assert add_field(client(first), 'Lead', name='region')[0] == 201
    record = client(second)('POST', '/api/lead', {'title': 'Elsewhere', 'x_region': 'north'})[1]
    assert record['x_region'] == 'north'
    # A restart reads the instance fields again; app schema checks leave x_ columns alone.
    third = build(tmp_path, *models())
    assert client(third)('GET', f"/api/lead/{record['id']}")[1]['x_region'] == 'north'
    for app in (first, second, third):
        app.database.close()


def test_two_applications_sharing_classes_keep_their_own_instance_fields(tmp_path):
    classes = models()
    first, second = build(tmp_path / 'a', *classes), build(tmp_path / 'b', *classes)
    a, b = client(first), client(second)
    assert add_field(a, 'Customer', name='region')[0] == 201
    assert add_field(b, 'Customer', name='tier', type='Integer')[0] == 201
    assert b('POST', '/api/customer', {'customer_name': 'y', 'x_tier': 2})[1]['x_tier'] == 2
    assert b('POST', '/api/customer', {'customer_name': 'y', 'x_region': 'n'})[0] == 403
    assert save(b, ('field', 'Lead.title', {'label': 'Topic'}))[0] == 200
    record = a('POST', '/api/customer', {'customer_name': 'z', 'x_region': 'n'})[1]
    assert record['x_region'] == 'n' and 'x_tier' not in record
    assert [field['name'] for field in schema_of(a, 'customer')['fields']] == ['customer_name', 'name', 'title', 'x_region']
    assert 'x_region' not in classes[0].__declared_fields__ and not hasattr(classes[0], 'x_region')
    first.database.close()
    second.database.close()


def test_field_names_clash_with_the_prefix_ignoring_case_and_with_reference_columns(tmp_path):
    with pytest.raises(ValueError, match='kept for fields added on an instance'):
        type('Clash', (Model,), {'x_code': Text()})

    class Thing(Model):
        X_code = Text()

    class Note(Model):
        body = Text()
        x = AnyLink()

    app = build(tmp_path, Thing, Note)
    admin = client(app)
    assert add_field(admin, 'Thing', name='code')[1]['fields']['name'] == 'Thing already has a field called x_code.'
    assert add_field(admin, 'Note', name='id', type='Integer')[1]['fields']['name'] == 'Note already has a field called x_id.'
    assert build(tmp_path, Thing, Note).registry.models['note'] is Note
    app.database.close()


@pytest.mark.parametrize('phase', ['add', 'remove'])
def test_requests_during_field_changes_never_fail(custom, phase, http_capacity):
    # Four request workers plus the administrator's migration must all be admitted.
    http_capacity(write=5)
    admin, editor = client(custom), client(custom, 'editor')
    record = admin('POST', '/api/lead', {'title': 'seed'})[1]
    if phase == 'remove':
        for index in range(3):
            assert add_field(admin, 'Lead', name=f'f{index}')[0] == 201
    stop, failures = threading.Event(), []

    def work(index):
        while not stop.is_set():
            for status, payload, _ in (editor('POST', '/api/lead', {'title': f'w{index}'}), editor('GET', '/api/lead'),
                                       editor('GET', f"/api/lead/{record['id']}"), editor('PATCH', f"/api/lead/{record['id']}", {'title': 'p'})):
                if status >= 500:
                    failures.append((status, payload))
    with ThreadPoolExecutor(max_workers=4) as pool:
        running = [pool.submit(work, index) for index in range(4)]
        try:
            for index in range(3):
                if phase == 'add':
                    assert add_field(admin, 'Lead', name=f'f{index}')[0] == 201
                else:
                    assert admin('DELETE', f'/api/_controls/fields/Lead/x_f{index}')[0] == 200
        finally:
            stop.set()
        for future in running:
            future.result()
    assert failures == []


def test_records_keep_their_instance_fields_outside_requests(custom):
    assert add_field(client(custom), 'Lead', name='region')[0] == 201
    Lead = custom.registry.models['lead']
    with custom.database.transaction() as tx:
        record = tx.create(Lead, title='t', x_region='north')
        with pytest.raises(AttributeError, match='Records are snapshots'):
            record.x_region = 'south'
        tx.update(Lead, record.id, x_region='south')
    assert record.x_region == 'north' and 'x_region' not in record.__dict__
    with custom.database.transaction() as tx:
        stored = tx.get(Lead, record.id)
    assert stored.x_region == 'south' and stored.to_dict()['x_region'] == 'south'
    with pytest.raises(Exception, match='x_region is an instance field. Build the record inside database.transaction'):
        Lead(title='q', x_region='east')
    with custom.database.activated():
        built = Lead(title='q', x_region='east')
    assert built.x_region == 'east'
    with custom.database.transaction() as tx:
        assert tx.create(Lead, **built._values).x_region == 'east'


def test_jobs_and_event_pages_wait_for_a_schema_change(custom):
    from evlet.auth import AccessError
    from evlet.jobs import JobQueue
    business, started, done = custom.business, threading.Event(), threading.Event()
    queue = JobQueue(custom.database, [])
    queue.business, queue._execute = business, lambda claim, **options: done.set()

    def later():
        try:
            started.set()
            business.event_page({'method': 'GET', 'headers': []})
        except AccessError:
            queue.execute((1, 'lease'))
    with business.gate.exclusive():
        thread = threading.Thread(target=later)
        thread.start()
        assert started.wait(5)
        # Held off while the schema change holds the gate.
        assert not done.wait(0.1)
    thread.join(5)
    assert done.is_set()


class Quote(Model):
    qty = Decimal(default=1)
    rate = Currency(default=0)
    amount = Currency(compute=round(qty * rate, 2))

    class Meta:
        calculation_language = 'finite-v1'


def test_an_instance_field_on_a_finite_document_moves_its_revision(tmp_path):
    app = build(tmp_path, Quote)
    admin = client(app)
    first = admin('POST', '/api/quote', {'qty': '2', 'rate': '3'})
    assert add_field(admin, 'Quote', name='note')[0] == 201
    status, record, _ = admin('POST', '/api/quote', {'qty': '2', 'rate': '4', 'x_note': 'rush'})
    assert status == 201 and (record['amount'], record['x_note']) == ('8.00', 'rush'), record
    url = f"/api/quote/{first[1]['id']}"
    # The new field is part of each record now, so the revision a client holds from before has moved.
    assert admin('PATCH', url, {'x_note': 'later'}, headers={b'if-match': first[2][b'etag']})[0] == 409
    status, record, _ = admin('PATCH', url, {'x_note': 'later'}, headers={b'if-match': admin('GET', url)[2][b'etag']})
    assert status == 200 and (record['amount'], record['x_note']) == ('6.00', 'later'), record
    app.database.close()


def bill_models(factor):
    """A bill whose line amounts are qty * rate * factor; issuing releases it, so it keeps its saved totals."""
    class Customer(Model):
        permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
        title = Text(default='')

    class BillLine(Child):
        __resource__ = 'bill_lines'
        qty = Decimal(default=1)
        rate = Currency(default=0)
        amount = Currency(compute=F('qty') * F('rate') * factor)

    class Bill(Model):
        Meta = FiniteMeta
        permissions = {'admin': Rule(('read', 'create', 'update'))}
        customer = Link(Customer)
        lines = Table(BillLine)
        total = Currency(compute=lines.sum('amount'))
        memo = Text(default='', versioned=False, index=True)
        docstate = State(State.Step('draft'), State.Step('issued', release=True),
                         rules=(State.Move('draft', 'issued', 'Issue', key='issued'),))
    return Customer, Bill


def test_recompute_keeps_instance_fields_and_skips_released_records(tmp_path):
    path, base = tmp_path / 'db.sqlite3', Migration('0000_base', AddIndex('bill', 'memo'))
    database = Database(path, Registry(*bill_models(1)), migrations=[base])
    app = Application(database, auth=local_auth(database))
    app.initialize()
    add_user(app, 'admin', 'admin')
    admin = client(app)
    etag = lambda url: {b'if-match': admin('GET', url)[2][b'etag']}  # noqa: E731
    assert add_field(admin, 'Bill', name='region')[0] == 201
    urls = []
    for _ in range(2):
        status, record, _ = admin('POST', '/api/bill', {'children': {'lines': [{'qty': '2', 'rate': '1.50'}]}})
        assert status == 201, record
        urls.append(f"/api/bill/{record['id']}")
        assert admin('PATCH', urls[-1], {'x_region': 'north'}, headers=etag(urls[-1]))[1]['x_region'] == 'north'
    draft, issued = urls
    assert admin('POST', f'{issued}/moves/issued', {}, headers=etag(issued))[0] == 200
    database.close()
    # Instance columns are not part of the app schema, so the migration check passes and Recompute leaves them.
    steps = [base, Migration('0001_recompute', Recompute('bill_lines', ('amount',)), Recompute('bill', ('total',)))]
    database = Database(path, Registry(*bill_models(2)), migrations=steps)
    applied = database.migrate(database.migrations)
    assert applied == ['0001_recompute'] and applied.skipped == 1
    app = Application(database, auth=local_auth(database))
    app.initialize()
    admin = client(app)
    assert [(admin('GET', url)[1]['total'], admin('GET', url)[1]['x_region']) for url in urls] == [('6.00', 'north'), ('3.00', 'north')]
    # A released record refuses an ordinary write to an instance field like any other field.
    status, body, _ = admin('PATCH', issued, {'x_region': 'south'}, headers={b'if-match': admin('GET', issued)[2][b'etag']})
    assert status in (409, 422) and admin('GET', issued)[1]['x_region'] == 'north', body
    database.close()


class Deal(Model):
    title = Text(required=True)
    amount = Decimal(scale=2)
    notes = Text()


def test_instance_fields_follow_the_record_for_roles_whose_rules_list_fields(tmp_path):
    """Readable by every role that reads the record, writable by every role that creates or updates it, also when
    the app lists a role's fields. Overrides narrow it per role; portal roles get it only when an admin grants it."""
    registry = Registry(Deal)
    database = Database(tmp_path / 'deal.sqlite3', registry)
    rules = {('editor', Deal): Rule(('read', 'create', 'update'), read_fields=('title', 'amount'), write_fields=('title',)),
             ('viewer', Deal): Rule(('read',), read_fields=('title',)),
             ('portal', Deal): Rule(('read',), read_fields=('title',))}
    app = Application(database, auth=local_auth(database), policy=Policy(registry, rules=rules))
    app.initialize()
    for role in ('admin', 'editor', 'viewer'):
        add_user(app, role, role)
    admin, editor, viewer = client(app), client(app, 'editor'), client(app, 'viewer')
    assert add_field(admin, 'Deal', name='region')[0] == 201
    status, created, _ = admin('POST', '/api/deal', {'title': 'Payroll', 'amount': '10.00', 'notes': 'n', 'x_region': 'dxb'})
    assert status == 201
    deal = f"/api/deal/{created['id']}"
    # Read: the record, the list, the schema, an API key and the local MCP connector.
    seen = viewer('GET', deal)[1]
    assert seen['x_region'] == 'dxb' and 'amount' not in seen and 'notes' not in seen
    assert viewer('GET', '/api/deal')[1]['items'][0]['x_region'] == 'dxb'
    assert field_of(schema_of(viewer, 'deal'), 'x_region')['label'] == 'Region'
    assert field_of(schema_of(editor, 'deal'), 'x_region')['read_only'] is False and field_of(schema_of(editor, 'deal'), 'amount')['read_only'] is True
    viewer_id = next(row['id'] for row in admin('GET', '/api/_controls/users')[1]['items'] if row['username'] == 'viewer')
    _, key = app.business.auth.create_key(viewer_id, 'Script', {'access': 'read', 'models': None})
    assert http(app, 'GET', deal, headers={b'authorization': f'Bearer {key}'.encode(), b'x-evlet-request': b''})[1]['x_region'] == 'dxb'
    with app.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_users SET allow_mcp=1 WHERE username='viewer'")
    assert viewer('GET', deal, headers={b'x-evlet-client': b'mcp'})[1]['x_region'] == 'dxb'
    # Write: a role that updates the record writes the field; fields the app keeps from it stay closed.
    assert editor('PATCH', deal, {'x_region': 'auh'})[0] == 200 and editor('GET', deal)[1]['x_region'] == 'auh'
    assert editor('PATCH', deal, {'amount': '1.00'})[0] in (403, 422)
    assert viewer('PATCH', deal, {'x_region': 'shj'})[0] == 403
    # The override page shows the field in the file value, so an admin can hide it or make it read only per role.
    perms = {key: item for (kind, key), item in overrides(admin).items() if kind == 'perm'}
    assert perms['viewer|Deal']['file']['read'] == ['title', 'x_region'] and perms['editor|Deal']['file']['write'] == ['title', 'x_region']
    assert perms['portal|Deal']['file']['read'] == ['title']
    status, data, _ = save(admin, ('perm', 'viewer|Deal', {'ops': ['read'], 'read': ['title'], 'write': None, 'scope': None}),
                           ('perm', 'editor|Deal', {'ops': ['read', 'create', 'update'], 'read': ['title', 'amount', 'x_region'], 'write': ['title'], 'scope': None}))
    assert status == 200, data
    assert 'x_region' not in viewer('GET', deal)[1] and 'x_region' not in viewer('GET', '/api/deal')[1]['items'][0]
    assert not any(field['name'] == 'x_region' for field in schema_of(viewer, 'deal')['fields'])
    assert editor('GET', deal)[1]['x_region'] == 'auh' and editor('PATCH', deal, {'x_region': 'x'})[0] in (403, 422)
    # A field added later reaches roles whose overrides list fields too, until an admin unticks it there.
    assert add_field(admin, 'Deal', name='zone')[0] == 201
    assert admin('PATCH', deal, {'x_zone': 'north'})[0] == 200
    assert viewer('GET', deal)[1]['x_zone'] == 'north' and 'x_region' not in viewer('GET', deal)[1]
    assert editor('PATCH', deal, {'x_zone': 'south'})[0] == 200

    def fields(user):
        with app.database.activated():
            return app.business.policy.fields(user, Deal)
    buyer = User(99, 'buyer', 'portal')
    assert fields(buyer) == {'title'}
    assert save(admin, ('perm', 'portal|Deal', {'ops': ['read'], 'read': ['title', 'x_region'], 'write': None, 'scope': None}))[0] == 200
    assert fields(buyer) == {'title', 'x_region'}
    assert add_field(admin, 'Deal', name='cost', label='Internal cost')[0] == 201
    assert fields(buyer) == {'title', 'x_region'} and 'x_cost' in fields(User(98, 'viewer', 'viewer'))
    # Fields from the app file stay stricter only.
    status, data, _ = save(admin, ('perm', 'viewer|Deal', {'ops': ['read'], 'read': ['title', 'amount'], 'write': None, 'scope': None}))
    assert status == 422 and 'can only hide more' in str(data)
    status, data, _ = save(admin, ('perm', 'editor|Deal', {'ops': ['read', 'update'], 'read': ['title', 'amount'], 'write': ['amount'], 'scope': None}))
    assert status == 422 and 'can only allow fewer' in str(data)
    database.close()

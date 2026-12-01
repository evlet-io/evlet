"""Finite-v1 documents with nested tables over HTTP: settle, previews, schema plans, Link paths and plan versions."""

from datetime import date, datetime, timedelta, timezone
import re

import pytest

from evlet import (AddField, Boolean, Child, Currency, Database, Date, DateTime, Decimal, Integer, Link, Migration, Model, Policy,
                   Registry, Rule, Table, Text, ValidationError, action, validate)
from evlet.calc import CalcError, Document, F, days, parent, round, today, when
from evlet.documents import host_today, resolve_lookups
from evlet.identity import RecordId, sequential_ids
from finite_fixtures import FiniteMeta, Invoice
from support import client
from support_records import ALL, EDITOR, FULL, build, child_model, schema_entry


class Task(Child):
    title = Text(default='')
    hours = Decimal(default=0, minimum='0')
    amount = Currency(compute=round(hours * parent.hourly_rate, 2))

    @validate
    def not_invalid(self):
        if self.title == 'invalid':
            raise ValidationError({'title': 'Rejected'})


class Stage(Child):
    name = Text(default='')
    hourly_rate = Currency(compute=parent.hourly_rate, stored=False)
    tasks = Table(Task)
    total = Currency(compute=tasks.sum('amount'))


class Plan(Model):
    Meta = FiniteMeta
    permissions = ALL
    title = Text(default='Plan')
    hourly_rate = Currency(default=100)
    stages = Table(Stage)
    total = Currency(compute=stages.sum('total'))

    @action
    def double(self):
        self.hourly_rate = self.hourly_rate * 2


def plan_models(factor=None, note=False):
    """Plan as an upgraded release declares it: a changed task formula, or one more field nothing calculates from."""
    stage = Stage
    if factor is not None:
        hours = Decimal(default=0, minimum='0')
        task = type('Task', (Child,), {'__module__': __name__, 'title': Text(default=''), 'hours': hours,
                                       'amount': Currency(compute=round(hours * parent.hourly_rate * factor, 2))})
        tasks = Table(task)
        stage = type('Stage', (Child,), {'__module__': __name__, 'name': Text(default=''),
                                         'hourly_rate': Currency(compute=parent.hourly_rate, stored=False),
                                         'tasks': tasks, 'total': Currency(compute=tasks.sum('amount'))})
    stages = Table(stage)
    fields = {'__module__': __name__, 'Meta': FiniteMeta, 'storage_name': 'plan', 'permissions': ALL,
              'title': Text(default='Plan'), 'hourly_rate': Currency(default=100), 'stages': stages,
              'total': Currency(compute=stages.sum('total'))}
    if note:
        fields['note'] = Text(default='')
    return type('Plan', (Model,), fields)


def stages():
    return [{'_key': 'A', 'name': 'Design', 'children': {'tasks': [{'_key': 'a1', 'hours': '2'}, {'_key': 'a2', 'hours': '3'}]}},
            {'_key': 'B', 'name': 'Build', 'children': {'tasks': [{'_key': 'b1', 'hours': '4'}]}}]


def test_a_nested_document_creates_reloads_updates_and_deletes(serve):
    app = serve(Plan)
    call = client(app)
    stage_model, task_model = child_model(app.registry, 'stages'), child_model(app.registry, 'tasks')
    status, created, headers = call('POST', '/api/plan', {'children': {'stages': stages()}})
    assert status == 201, created
    assert created['total'] == '900.00' and created['_calculation']['model_schema_hash'] == app.registry.plans[Plan]['model_schema_hash']
    assert set(created['_row_ids']) == {'A', 'B', 'a1', 'a2', 'b1'}
    status, loaded, headers = call('GET', f"/api/plan/{created['id']}")
    assert [stage['total'] for stage in loaded['children']['stages']] == ['500.00', '400.00']
    assert [task['amount'] for task in loaded['children']['stages'][0]['children']['tasks']] == ['200.00', '300.00']
    with app.database.transaction() as tx:
        owners = {row.id: row.evlet_owner for row in tx.list(task_model)}
    ids = {key: RecordId(value) for key, value in created['_row_ids'].items()}
    assert owners[ids['a1']] == ids['A'] and owners[ids['b1']] == ids['B']

    stage_a = loaded['children']['stages'][0]
    body = {'hourly_rate': '120', 'children': {'stages': [
        {'id': stage_a['id'], 'children': {'tasks': [{'id': stage_a['children']['tasks'][0]['id'], 'hours': '5'}]}},
        {'id': loaded['children']['stages'][1]['id']}]}}
    status, updated, headers = call('PATCH', f"/api/plan/{created['id']}", body, headers={b'if-match': headers[b'etag']})
    assert status == 200 and updated['total'] == '1080.00'
    assert [task['hours'] for task in updated['children']['stages'][0]['children']['tasks']] == ['5.0000']
    with app.database.transaction() as tx:
        assert tx.count(task_model) == 2
    status, result, _ = call('PATCH', f"/api/plan/{created['id']}", {'children': {'stages': []}}, headers={b'if-match': headers[b'etag']})
    assert status == 200 and result['total'] == '0.00'
    with app.database.transaction() as tx:
        assert tx.count(task_model) == 0 and tx.count(stage_model) == 0
    status, again, headers = call('POST', '/api/plan', {'children': {'stages': stages()}})
    assert call('DELETE', f"/api/plan/{again['id']}", headers={b'if-match': headers[b'etag']})[0] == 204
    with app.database.transaction() as tx:
        assert tx.count(task_model) == 0 and tx.count(stage_model) == 0


def test_a_nested_failure_rolls_back_everything_and_computed_writes_are_refused(serve):
    app = serve(Plan)
    call = client(app)
    bad = stages()
    bad[1]['children']['tasks'][0]['title'] = 'invalid'
    status, result, _ = call('POST', '/api/plan', {'children': {'stages': bad}})
    assert status == 422 and result['fields'] == {'stages.B.tasks.b1.title': 'Rejected'}
    with app.database.transaction() as tx:
        assert all(tx.count(model) == 0 for model in app.registry.models.values())
    for body in ({'total': '900.00'}, {'children': {'stages': [{'total': '1'}]}},
                 {'children': {'stages': [{'children': {'tasks': [{'hours': '1', 'amount': '100.00'}]}}]}}):
        status, result, _ = call('POST', '/api/plan', body)
        assert status == 422 and 'COMPUTED_FIELD_WRITE' in str(result), body
    status, result, _ = call('POST', '/api/plan', {'children': {'stages': [{'children': {'tasks': [{'hours': '-1'}]}}]}})
    assert status == 422 and 'stages.' in next(iter(result['fields']))
    status, result, _ = call('POST', '/api/plan', {'_calculation': {'model_schema_hash': 'sha256:old'}})
    assert status == 409 and 'SCHEMA_VERSION_MISMATCH' in result['error']
    plan_hash = app.registry.plans[Plan]['model_schema_hash']
    assert call('POST', '/api/plan', {'_calculation': {'language': 'finite-v1', 'model_schema_hash': plan_hash}})[0] == 201


def test_actions_previews_and_revision_checks(serve):
    app = serve(Plan)
    call = client(app)
    status, created, headers = call('POST', '/api/plan', {'children': {'stages': stages()}})
    url = f"/api/plan/{created['id']}"
    assert call('PATCH', url, {'title': 'x'})[0] == 428
    assert call('PATCH', url, {'title': 'x'}, headers={b'if-match': b'"stale"'})[0] == 409
    status, doubled, headers = call('POST', url + '/actions/double', {}, headers={b'if-match': headers[b'etag']})
    assert status == 200 and doubled['total'] == '1800.00'
    preview = {'id': created['id'], 'values': {'hourly_rate': '10', 'children': {'stages': [
        {'id': doubled['children']['stages'][0]['id'], 'children': {'tasks': [{'_key': 'new', 'hours': '1'}]}}]}},
        'calculation': {'model_schema_hash': app.registry.plans[Plan]['model_schema_hash']}}
    status, result, _ = call('POST', '/api/_draft/plan', preview)
    assert status == 200, result
    # Submitted collections replace visible rows: stage B is dropped and stage A keeps only the new task.
    first = result['values']['children']['stages'][0]
    assert [task['amount'] for task in first['children']['tasks']] == ['10.00'] and result['values']['total'] == '10.00'
    assert call('GET', url)[1]['total'] == '1800.00'
    assert call('POST', '/api/_draft/plan', {**preview, 'calculation': {'model_schema_hash': 'sha256:x'}})[0] == 409


def test_raw_writes_cannot_bypass_settlement(serve):
    app = serve(Plan)
    with pytest.raises(ValueError, match='finite-v1 document'):
        app.database.create(Plan, title='raw')
    with app.database.transaction() as tx:
        with tx.maintenance():
            record = tx.create(Plan, title='repair', hourly_rate='1')
        with pytest.raises(ValueError, match='finite-v1 document'):
            tx.update(Plan, record.id, title='again')
    # A record written in maintenance without a plan version adopts the plan on its next save.
    call = client(app)
    _, _, headers = call('GET', f'/api/plan/{record.id}')
    status, result, _ = call('PATCH', f'/api/plan/{record.id}', {'title': 'fixed'}, headers={b'if-match': headers[b'etag']})
    assert status == 200 and result['total'] == '0.00'


def test_hidden_inputs_hide_derived_results_and_incomplete_collections():
    class DealLine(Child):
        cost = Currency(default=0)
        price = Currency(default=0)
        margin = Currency(compute=price - cost)

    class Deal(Model):
        Meta = FiniteMeta
        permissions = {'admin': FULL, 'editor': Rule(('read', 'create', 'update'))}
        lines = Table(DealLine)
        revenue = Currency(compute=lines.sum('price'))
        profit = Currency(compute=lines.sum('margin'))
    registry = Registry(Deal)
    line = registry.children[0].model
    policy = Policy(registry, rules={('editor', line): Rule(('read', 'create', 'update', 'delete'), read_fields=('price',))})
    assert 'margin' not in policy.fields(EDITOR, line)
    assert 'profit' not in policy.fields(EDITOR, Deal) and 'revenue' in policy.fields(EDITOR, Deal)
    scoped = Policy(registry, rules={('editor', line): Rule(('read',), scope=lambda user: {'price__gt': '0'})})
    assert 'revenue' not in scoped.fields(EDITOR, Deal)


def test_the_invoice_fixture_saves_with_strict_values(serve):
    app = serve(Invoice)
    app.business.policy = Policy(app.registry, rules={('admin', Invoice): FULL})
    call = client(app)
    status, created, _ = call('POST', '/api/invoice', {'inclusive': True, 'children': {'items': [{'_key': 'a', 'qty': '1', 'rate': '105'}]}})
    assert status == 201, created
    assert (created['net_total'], created['vat_total'], created['grand_total'], created['line_count']) == ('100.00', '5.00', '105.00', 1)
    assert call('POST', '/api/invoice', {'children': {'items': [{'_key': 'a', 'qty': '1', 'rate': '0.005'}]}})[0] == 422


def test_the_schema_ships_a_plan_only_to_roles_that_read_every_input(serve):
    class DealLine(Child):
        cost = Currency(default=0)
        price = Currency(default=0)
        margin = Currency(compute=price - cost)

    class Deal(Model):
        Meta = FiniteMeta
        permissions = {'admin': FULL, 'viewer': Rule(('read',))}
        lines = Table(DealLine)
        revenue = Currency(compute=lines.sum('price'))
        profit = Currency(compute=lines.sum('margin'))

    class Quote(Model):
        Meta = FiniteMeta
        permissions = {'admin': FULL, 'viewer': Rule(('read',), read_fields=('title', 'discount', 'net'))}
        title = Text(default='')
        discount = Currency(default=0)
        floor_price = Currency(default='1234.56')
        supplier_note = Text(default='Supplier X', hidden=True)
        net = Currency(compute=0 - discount)

    app = serve(Deal, Quote)
    line = app.registry.children[0].model
    app.business.policy = Policy(app.registry, rules={('viewer', line): Rule(('read',), read_fields=('price',))})
    admin = schema_entry(client(app), 'deal')['calculation']
    assert set(admin['capabilities'].values()) == {'local_universal'} and admin['plan']['source_plan_hash'] == admin['model_schema_hash']
    assert Document(admin['plan'], {'children': {'lines': [{'cost': '2', 'price': '5'}]}}).snapshot()['profit'] == '3.00'
    viewer = client(app, 'viewer')
    deal = schema_entry(viewer, 'deal')['calculation']
    assert deal['capabilities'] == {'revenue': 'local_universal', 'profit': 'unavailable'}
    assert 'plan' not in deal and 'cost' not in str(deal)
    # A shipped plan names only readable fields; defaults and hidden values never travel.
    quote = schema_entry(viewer, 'quote')['calculation']
    assert set(quote['plan']['tables']['$root']['fields']) == {'title', 'discount', 'net'}
    assert '1234.56' not in str(quote) and 'Supplier' not in str(quote)


def test_declared_fields_keep_order_and_refuse_truth_tests():
    fields = list(Plan.__declared_fields__.values())
    assert fields.index(Plan.title) == 0 and fields.index(Plan.hourly_rate) == 1
    with pytest.raises(TypeError):
        sorted(fields)
    with pytest.raises(CalcError, match='EXPRESSION_TRUTH_TEST'):
        (Plan.hourly_rate == 1) and Plan.title
    with pytest.raises(CalcError, match='EXPRESSION_TRUTH_TEST'):
        not (Plan.hourly_rate == 1)


def test_a_resubmitted_tree_counts_each_row_once(serve):
    call = client(serve(Plan))
    tree = [{'_key': f's{s}', 'children': {'tasks': [{'_key': f's{s}t{t}', 'hours': '1'} for t in range(70)]}} for s in range(10)]
    status, created, _ = call('POST', '/api/plan', {'children': {'stages': tree}})
    assert status == 201, created
    _, current, headers = call('GET', f"/api/plan/{created['id']}")
    resubmit = {'children': {'stages': [{'id': stage['id'], 'children': {'tasks': [{'id': task['id']} for task in stage['children']['tasks']]}}
                                        for stage in current['children']['stages']]}}
    assert call('POST', '/api/_draft/plan', {'id': created['id'], 'values': resubmit})[0] == 200
    status, result, _ = call('PATCH', f"/api/plan/{created['id']}", resubmit, headers={b'if-match': headers[b'etag']})
    assert status == 200, result


def test_row_keys_ids_and_row_permissions_in_nested_writes(serve):
    app = serve(Plan)
    task = child_model(app.registry, 'tasks')
    stage = child_model(app.registry, 'stages')
    call = client(app)
    # Sequential ids give the first stage and the first task the same id, so their keys collide below.
    with sequential_ids():
        status, created, headers = call('POST', '/api/plan', {'children': {'stages': stages()}})
    assert status == 201
    status, result, _ = call('POST', '/api/plan', {'children': {'stages': [{'_key': 'x', 'children': {'tasks': [{'_key': 'x'}]}}]}})
    assert status == 422 and 'within the document' in str(result)
    _, current, headers = call('GET', f"/api/plan/{created['id']}")
    first = current['children']['stages'][0]
    assert str(first['id']) in {str(task['id']) for task in first['children']['tasks']}
    same_keys = {'children': {'stages': [{'id': first['id'], '_key': str(first['id']), 'children': {'tasks': [
        {'id': task['id'], '_key': str(task['id'])} for task in first['children']['tasks']]}}]}}
    status, result, _ = call('PATCH', f"/api/plan/{created['id']}", same_keys, headers={b'if-match': headers[b'etag']})
    assert status == 200, result

    status, created, _ = call('POST', '/api/plan', {'children': {'stages': stages()}})
    app.business.policy = Policy(app.registry, rules={('editor', stage): FULL, ('editor', task): Rule(('read',))})
    editor = client(app, 'editor')
    _, current, headers = editor('GET', f"/api/plan/{created['id']}")
    with app.database.transaction() as tx:
        before = tx.count(task)
    # Removing stages would delete tasks the editor may not delete.
    status, _, _ = editor('PATCH', f"/api/plan/{created['id']}", {'children': {'stages': []}}, headers={b'if-match': headers[b'etag']})
    assert status == 403
    with app.database.transaction() as tx:
        assert tx.count(task) == before

    hidden = created['_row_ids']['a1']
    app.business.policy = Policy(app.registry, rules={('editor', task): Rule(('read', 'create', 'update', 'delete'),
                                                                             scope=lambda user: {'id__ne': hidden})})
    errors = app.business.visible_errors(EDITOR, Plan, {f"stages.{created['_row_ids']['A']}.tasks.{hidden}.amount": 'COMPUTE_DIVISION_BY_ZERO'})
    assert errors == {'_form': 'One or more values are invalid'}
    with pytest.raises(ValueError, match='finite-v1 document'):
        app.database.delete(task, created['_row_ids']['b1'])


def test_a_changed_formula_never_silently_rewrites_saved_documents(serve, tmp_path):
    call = client(serve(Plan, folder=tmp_path))
    status, created, _ = call('POST', '/api/plan', {'children': {'stages': stages()}})
    assert status == 201 and created['total'] == '900.00'
    Doubled = plan_models(factor=2)
    upgraded = build(Database(tmp_path / 'records.sqlite3', Registry(Doubled)))
    call = client(upgraded)
    url = f"/api/plan/{created['id']}"
    status, loaded, headers = call('GET', url)
    assert status == 200 and loaded['total'] == '900.00'
    status, result, _ = call('PATCH', url, {'title': 'renamed'}, headers={b'if-match': headers[b'etag']})
    assert status == 409 and 'SCHEMA_VERSION_MISMATCH' in result['error']
    assert call('GET', url)[1]['total'] == '900.00'
    active = upgraded.registry.plans[Doubled]['model_schema_hash']
    status, result, _ = call('PATCH', url, {'title': 'renamed', '_calculation': {'model_schema_hash': active, 'recalculate': True}},
                             headers={b'if-match': headers[b'etag']})
    assert status == 200 and result['total'] == '1800.00'
    _, _, headers = call('GET', url)
    assert call('PATCH', url, {'title': 'again'}, headers={b'if-match': headers[b'etag']})[0] == 200
    upgraded.database.close()


def test_unrelated_model_edits_keep_saved_documents_writable_and_old_versions_migrate(serve, tmp_path):
    app = serve(Plan, folder=tmp_path)
    status, created, _ = client(app)('POST', '/api/plan', {'children': {'stages': stages()}})
    assert status == 201
    with app.database.transaction() as tx:  # How releases before the formula hash recorded versions.
        tx.connection.execute('UPDATE evlet_calculation_versions SET plan_hash=?', (app.registry.plans[Plan]['model_schema_hash'],))
    # Starting the framework again moves those rows to the formula hash.
    build(Database(tmp_path / 'records.sqlite3', Registry(Plan))).database.close()
    with app.database.transaction() as tx:
        hashes = [tuple(row) for row in tx.connection.execute('SELECT DISTINCT plan_hash FROM evlet_calculation_versions')]
    assert hashes == [(app.registry.formula_hashes[Plan],)]
    Noted = plan_models(note=True)
    database = Database(tmp_path / 'records.sqlite3', Registry(Noted))
    database.migrate([Migration('add_note', AddField('plan', 'note', Text(default='')))])
    upgraded = build(database)
    assert upgraded.registry.plans[Noted]['model_schema_hash'] != app.registry.plans[Plan]['model_schema_hash']
    call = client(upgraded)
    url = f"/api/plan/{created['id']}"
    _, _, headers = call('GET', url)
    status, result, _ = call('PATCH', url, {'title': 'renamed'}, headers={b'if-match': headers[b'etag']})
    assert status == 200 and result['total'] == '900.00'
    upgraded.database.close()


class Entry(Child):
    n = Integer(default=0)


Ledger = type('Ledger', (Model,), {'permissions': ALL, 'title': Text(default='x'), **{f't{i}': Table(Entry) for i in range(11)}})


def test_row_limits_apply_to_finite_roots_only_and_allow_full_swaps(serve):
    call = client(serve(Plan, Ledger))
    # A one-level document without finite-v1 keeps only the per-collection limit.
    status, created, headers = call('POST', '/api/ledger', {'children': {f't{i}': [{'n': j} for j in range(95)] for i in range(11)}})
    assert status == 201, created
    assert call('PATCH', f"/api/ledger/{created['id']}", {'title': 'renamed'}, headers={b'if-match': headers[b'etag']})[0] == 200
    # A finite table near its cap can drop and add rows in one write.
    tree = [{'_key': f's{s}', 'children': {'tasks': [{'_key': f's{s}t{t}', 'hours': '1'} for t in range(99)]}} for s in range(2)]
    status, plan, _ = call('POST', '/api/plan', {'children': {'stages': tree}})
    assert status == 201, plan
    url = f"/api/plan/{plan['id']}"

    def resubmitted():
        _, current, headers = call('GET', url)
        return [{'id': stage['id'], 'children': {'tasks': [{'id': task['id']} for task in stage['children']['tasks']]}}
                for stage in current['children']['stages']], headers
    tree, headers = resubmitted()
    tree[0]['children']['tasks'] = tree[0]['children']['tasks'][5:] + [{'_key': f'n{k}', 'hours': '2'} for k in range(5)]
    assert call('PATCH', url, {'children': {'stages': tree}}, headers={b'if-match': headers[b'etag']})[0] == 200
    # A 100th task fits; a 101st exceeds the table's max_rows (100).
    tree, headers = resubmitted()
    tree[1]['children']['tasks'].append({'_key': 'fits', 'hours': '1'})
    assert call('PATCH', url, {'children': {'stages': tree}}, headers={b'if-match': headers[b'etag']})[0] == 200
    tree, headers = resubmitted()
    tree[1]['children']['tasks'].append({'_key': 'over', 'hours': '1'})
    assert call('PATCH', url, {'children': {'stages': tree}}, headers={b'if-match': headers[b'etag']})[0] == 422


def test_draft_previews_refuse_bad_ids_and_report_invalid_values(serve):
    class Visit(Model):
        permissions = ALL
        due = Date()
        at = DateTime()
        lines = Table(Entry)

    call = client(serve(Plan, Visit))
    for bad in ([1], {'a': 1}, True, 0):
        assert call('POST', '/api/_draft/plan', {'id': bad, 'values': {}})[0] == 422
    status, result, _ = call('POST', '/api/_draft/plan', {'values': {'hourly_rate': 'abc', 'children': {'stages': [
        {'_key': 'A', 'children': {'tasks': [{'_key': 'a1', 'hours': 'NaN'}, {'_key': 'a2', 'hours': [1]}]}}]}}})
    assert status == 200, result
    assert result['values']['hourly_rate'] is None and 'hourly_rate' in result['errors']
    assert {'stages.A.tasks.a1.hours', 'stages.A.tasks.a2.hours'} <= set(result['errors'])
    for values in ({'due': 'not-a-date'}, {'at': 'nope'}, {'due': 5}):
        status, result, _ = call('POST', '/api/_draft/visit', {'values': values})
        assert status == 200 and set(values) <= set(result['errors']) and all(result['values'][name] is None for name in values)


def test_scoped_rows_bounded_results_and_unreadable_tables_stay_private(serve):
    class Area(Child):
        permissions = {'admin': FULL, 'editor': Rule(('read', 'create', 'update', 'delete'), scope=lambda user: {'region': 'east'})}
        region = Text(default='east')
        amount = Currency(default=0)

    class Cost(Child):
        permissions = {'admin': FULL}
        supplier_code = Text(default='ACME-PRIVATE')

    class Deal(Model):
        Meta = FiniteMeta
        permissions = {'admin': FULL, 'editor': Rule(('read', 'create', 'update'), read_fields=('title', 'price'),
                                                     write_fields=('title', 'price'))}
        title = Text(default='x')
        price = Currency(default=0)
        secret_cost = Currency(default=0)
        margin = Currency(compute=price - secret_cost, minimum='0')

    class Order(Model):
        Meta = FiniteMeta
        permissions = {'admin': FULL, 'editor': FULL}
        areas = Table(Area)
        costs = Table(Cost)
        total = Currency(compute=areas.sum('amount'))

    app = serve(Deal, Order)
    admin, editor = client(app), client(app, 'editor')
    # An editor cannot move a scoped row out of their own scope.
    _, order, _ = admin('POST', '/api/order', {'children': {'areas': [{'region': 'east', 'amount': '5'}, {'region': 'west', 'amount': '9'}]}})
    _, seen, headers = editor('GET', f"/api/order/{order['id']}")
    row = seen['children']['areas'][0]
    status, _, _ = editor('PATCH', f"/api/order/{order['id']}", {'children': {'areas': [{'id': row['id'], 'region': 'west'}]}},
                          headers={b'if-match': headers[b'etag']})
    assert status == 404
    assert [area['region'] for area in admin('GET', f"/api/order/{order['id']}")[1]['children']['areas']] == ['east', 'west']
    # A bounded result over a hidden input is a redacted calculation error, never a 500 oracle.
    _, deal, _ = admin('POST', '/api/deal', {'price': '100', 'secret_cost': '42.50'})
    for price in ('42.49', '42.50'):
        status, result, _ = editor('POST', '/api/_draft/deal', {'id': deal['id'], 'values': {'price': price}})
        assert status == 200 and result['errors'] == {} and 'margin' not in result['values']
    status, result, _ = admin('POST', '/api/_draft/deal', {'id': deal['id'], 'values': {'price': '42.49'}})
    assert result['errors']['margin'].startswith('COMPUTE_RANGE_ERROR')
    # Tables and calculated fields the role cannot read are not described in the schema.
    calculation = schema_entry(editor, 'order')['calculation']
    assert 'ACME' not in str(calculation) and 'supplier_code' not in str(calculation)
    calculation = schema_entry(editor, 'deal')['calculation']
    assert calculation['capabilities'] == {} and 'plan' not in calculation


def test_link_paths_and_today_settle_on_the_server_and_withhold_unreadable_paths(serve):
    class Region(Model):
        permissions = {'admin': FULL, 'editor': Rule(('read',)), 'viewer': Rule(('read',))}
        grace = Integer(default=0)

    class Account(Model):
        # Editors cannot read rates; viewers see only accounts in their own scope.
        permissions = {'admin': FULL, 'editor': Rule(('read',), read_fields=('title', 'credit_days', 'region')),
                       'viewer': Rule(('read',), scope=lambda user: {'title': 'mine'})}
        title = Text(default='')
        credit_days = Integer(default=30)
        rate = Decimal(scale=2, default=0)
        vip = Boolean(default=False)
        region = Link(Region)

    class Bill(Model):
        Meta = FiniteMeta
        permissions = {'admin': FULL, 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}
        account = Link(Account)
        issued = Date()
        amount = Currency(default=0)
        due = Date(compute=F('issued') + days(F('account.credit_days')))
        grace_due = Date(compute=F('due') + days(F('account.region.grace')))
        age = Integer(compute=today() - F('issued'))
        discount = Currency(compute=F('amount') * F('account.rate') / 100)
        net = Currency(compute=when(F('account.vip'), F('amount') - F('discount'), F('amount')))

    app = serve(Region, Account, Bill)
    admin, editor, viewer = client(app), client(app, 'editor'), client(app, 'viewer')
    _, region, _ = admin('POST', '/api/region', {'grace': 5})
    _, account, _ = admin('POST', '/api/account', {'title': 'acme', 'credit_days': 30, 'rate': '2.50', 'region': region['id']})
    before = date.fromisoformat(host_today(app.business))
    status, bill, _ = admin('POST', '/api/bill', {'account': account['id'], 'issued': '2026-10-01', 'amount': '100.05'})
    after = date.fromisoformat(host_today(app.business))
    assert status == 201, bill
    # Two hops resolve on the server; 100.05 * 2.5% = 2.50125 is quantized half up to the Currency scale.
    assert (bill['due'], bill['grace_due'], bill['discount'], bill['net']) == ('2026-10-31', '2026-11-05', '2.50', '100.05')
    assert int(bill['age']) in {(day - date(2026, 10, 1)).days for day in (before, after)}
    # The editor cannot read Account.rate, so results over that path are withheld; the rest stay visible.
    seen = editor('GET', f"/api/bill/{bill['id']}")[1]
    assert seen['due'] == '2026-10-31' and seen['grace_due'] == '2026-11-05' and 'age' in seen
    assert 'discount' not in seen and 'net' not in seen
    status, created, _ = editor('POST', '/api/bill', {'account': account['id'], 'issued': '2026-02-28', 'amount': '10'})
    assert status == 201 and created['due'] == '2026-03-30' and 'discount' not in created
    assert admin('GET', f"/api/bill/{created['id']}")[1]['discount'] == '0.25'
    _, preview, _ = editor('POST', '/api/_draft/bill', {'values': {'account': account['id'], 'issued': '2024-02-28', 'amount': '1'}})
    assert preview['values']['due'] == '2024-03-29' and 'discount' not in preview['values']
    # A row-scoped looked-up model withholds every result that follows a path through it.
    status, scoped, _ = viewer('GET', f"/api/bill/{bill['id']}")
    assert status == 200 and not {'due', 'grace_due', 'discount', 'net'} & set(scoped) and 'age' in scoped
    schemas = {role: schema_entry(who, 'bill')['calculation'] for role, who in (('admin', admin), ('editor', editor))}
    assert set(schemas['admin']['capabilities'].values()) == {'local_universal'}
    assert schemas['admin']['plan']['tables']['$root']['lookups'] == [
        {'model': 'account', 'fields': ['credit_days', 'rate', 'region', 'vip']}, {'model': 'region', 'fields': ['grace']}]
    assert schemas['editor']['capabilities']['due'] == 'local_universal' and schemas['editor']['capabilities']['discount'] == 'unavailable'
    assert 'plan' not in schemas['editor']
    # A changed link value is looked up again; the server never keeps stale path values.
    _, other, _ = admin('POST', '/api/account', {'title': 'other', 'credit_days': 7, 'vip': True, 'rate': '10', 'region': region['id']})
    _, _, headers = admin('GET', f"/api/bill/{bill['id']}")
    status, moved, _ = admin('PATCH', f"/api/bill/{bill['id']}", {'account': other['id']}, headers={b'if-match': headers[b'etag']})
    assert status == 200 and (moved['due'], moved['discount'], moved['net']) == ('2026-10-08', '10.01', '90.04')
    # Without a region the second hop is a ready null; date arithmetic with it stays pending, so the save is refused.
    _, plain, _ = admin('POST', '/api/account', {'title': 'plain'})
    status, result, _ = admin('POST', '/api/bill', {'account': plain['id'], 'issued': '2026-10-01'})
    assert status == 422 and result['fields']['grace_due'].startswith('COMPUTE_INPUT_MISSING')
    status, result, _ = admin('POST', '/api/bill', {'issued': '2026-10-01'})
    assert status == 422 and result['fields']['due'].startswith('COMPUTE_INPUT_MISSING')


def test_today_uses_the_instance_timezone(serve):
    class Stamp(Model):
        Meta = FiniteMeta
        permissions = ALL
        on = Date(compute=today())

    app = serve(Stamp)
    admin = client(app)
    for zone, offset in (('Pacific/Kiritimati', 14), ('Etc/GMT+12', -12)):
        app.business.timezone = zone
        expected = {(datetime.now(timezone.utc) + timedelta(hours=offset, seconds=delta)).date().isoformat() for delta in (-5, 0, 5)}
        assert host_today(app.business) in expected
        status, stamp, _ = admin('POST', '/api/stamp', {})
        assert status == 201 and stamp['on'] in expected


def test_link_lookups_query_each_record_once_per_settle(serve):
    class Region(Model):
        permissions = ALL
        grace = Integer(default=0)

    class Account(Model):
        permissions = ALL
        region = Link(Region)

    class Ticket(Model):
        Meta = FiniteMeta
        permissions = ALL
        account = Link(Account)
        other = Link(Account)
        grace = Decimal(compute=F('account.region.grace'), stored=False, scale=None)
        other_grace = Decimal(compute=F('other.region.grace'), stored=False, scale=None)

    app = serve(Region, Account, Ticket)
    # The server reads lookups with full access, so no user is involved.
    with app.business.context(None) as context:
        statements = []
        context._tx.connection.set_trace_callback(lambda sql: statements.append(sql) if sql.lstrip().upper().startswith('SELECT') else None)
        region = context._tx.create(Region, grace=4)
        account = context._tx.create(Account, region=region.id)
        statements.clear()
        found = Document(app.registry.plans[Ticket], {'account': account.id}, checked=True)
        resolve_lookups(context, found)
        assert found.snapshot()['grace'] == '4' and len(statements) == 2
        statements.clear()
        # A record that does not exist stays pending and is not queried again in the next round.
        mixed = Document(app.registry.plans[Ticket], {'account': account.id, 'other': 999}, checked=True)
        resolve_lookups(context, mixed)
        snap = mixed.snapshot()
        assert snap['grace'] == '4' and snap['_states']['other_grace']['code'] == 'COMPUTE_INPUT_MISSING'
        # Ids are partly random, so match 999 as a whole number, not a digit run inside another id.
        assert len(statements) == 2 and not re.search(r'\b999\b', str(statements[1:]))
        context._tx.connection.set_trace_callback(None)

"""Documents with rows inside rows over HTTP: derive() at every depth, previews, row changes, limits and permissions."""

import pytest

from evlet import (Child, Currency, Date, DateTime, Decimal, Integer, Model, Policy, Rule, Table, Text, ValidationError, action,
                   validate)
from evlet.calc import CalcError
from evlet.identity import RecordId, sequential_ids
from support import client
from support_records import ALL, EDITOR, FULL, child_model


class Task(Child):
    title = Text(default='')
    hours = Decimal(default=0, minimum='0')
    amount = Currency(derived=True)

    @validate
    def not_invalid(self):
        if self.title == 'invalid':
            raise ValidationError({'title': 'Rejected'})


class Stage(Child):
    name = Text(default='')
    tasks = Table(Task)
    total = Currency(derived=True)


class Plan(Model):
    permissions = ALL
    title = Text(default='Plan')
    hourly_rate = Currency(default=100)
    stages = Table(Stage)
    total = Currency(derived=True)

    def derive(self):
        for stage in self.stages:
            for task in stage.tasks:
                task.amount = (task.hours or 0) * (self.hourly_rate or 0)
            stage.total = sum(task.amount for task in stage.tasks)
        self.total = sum(stage.total for stage in self.stages)

    @action
    def double(self):
        self.hourly_rate = self.hourly_rate * 2


def stages():
    return [{'_key': 'A', 'name': 'Design', 'children': {'tasks': [{'_key': 'a1', 'hours': '2'}, {'_key': 'a2', 'hours': '3'}]}},
            {'_key': 'B', 'name': 'Build', 'children': {'tasks': [{'_key': 'b1', 'hours': '4'}]}}]


def test_a_nested_document_creates_reloads_updates_and_deletes(serve):
    app = serve(Plan)
    call = client(app)
    stage_model, task_model = child_model(app.registry, 'stages'), child_model(app.registry, 'tasks')
    status, created, headers = call('POST', '/api/plan', {'children': {'stages': stages()}})
    assert status == 201, created
    assert created['total'] == '900.00'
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


def test_a_nested_failure_rolls_back_everything_and_derived_writes_are_refused(serve):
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
        assert status == 422 and 'DERIVED_FIELD_WRITE' in str(result), body
    status, result, _ = call('POST', '/api/plan', {'children': {'stages': [{'children': {'tasks': [{'hours': '-1'}]}}]}})
    assert status == 422 and 'stages.' in next(iter(result['fields']))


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
        {'id': doubled['children']['stages'][0]['id'], 'children': {'tasks': [{'_key': 'new', 'hours': '1'}]}}]}}}
    status, result, _ = call('POST', '/api/_draft/plan', preview)
    assert status == 200, result
    # Submitted collections replace visible rows: stage B is dropped and stage A keeps only the new task.
    first = result['values']['children']['stages'][0]
    assert [task['amount'] for task in first['children']['tasks']] == ['10.00'] and result['values']['total'] == '10.00'
    assert call('GET', url)[1]['total'] == '1800.00'


def test_session_writes_settle_the_whole_document(serve):
    app = serve(Plan)
    tasks = [{'hours': '2'}, {'hours': '3'}]
    plan = app.database.create(Plan, hourly_rate='10', children={'stages': [{'children': {'tasks': tasks}}]})
    task = child_model(app.registry, 'tasks')
    with app.database.transaction() as tx:
        assert str(tx.get(Plan, plan.id).total) == '50.00'
        # Changing or deleting a row of a row works the document out again.
        first, second = sorted(tx.list(task), key=lambda row: row.id)
        tx.update(task, first.id, hours='1')
        assert str(tx.get(Plan, plan.id).total) in ('40.00', '30.00')
        tx.delete(task, second.id)
        assert str(tx.get(Plan, plan.id).total) == '10.00'
        with tx.maintenance():
            record = tx.create(Plan, title='repair', hourly_rate='1')
        assert record.total is None
    # A record written in maintenance is worked out on its next save.
    call = client(app)
    _, _, headers = call('GET', f'/api/plan/{record.id}')
    status, result, _ = call('PATCH', f'/api/plan/{record.id}', {'title': 'fixed'}, headers={b'if-match': headers[b'etag']})
    assert status == 200 and result['total'] == '0.00'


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
    errors = app.business.visible_errors(EDITOR, Plan, {f"stages.{created['_row_ids']['A']}.tasks.{hidden}.amount": 'Too large'})
    assert errors == {'_form': 'One or more values are invalid'}


class Entry(Child):
    n = Integer(default=0)


Ledger = type('Ledger', (Model,), {'permissions': ALL, 'title': Text(default='x'), **{f't{i}': Table(Entry) for i in range(11)}})


def test_row_limits_allow_full_swaps(serve):
    call = client(serve(Plan, Ledger))
    # Several tables of one document each keep their own limit.
    status, created, headers = call('POST', '/api/ledger', {'children': {f't{i}': [{'n': j} for j in range(95)] for i in range(11)}})
    assert status == 201, created
    assert call('PATCH', f"/api/ledger/{created['id']}", {'title': 'renamed'}, headers={b'if-match': headers[b'etag']})[0] == 200
    # A table near its cap can drop and add rows in one write.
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
        permissions = {'admin': FULL, 'editor': Rule(('read', 'create', 'update'), read_fields=('title', 'price'),
                                                     write_fields=('title', 'price'))}
        title = Text(default='x')
        price = Currency(default=0)
        secret_cost = Currency(default=0)
        margin = Currency(derived=True, minimum='0')

        def derive(self):
            self.margin = (self.price or 0) - (self.secret_cost or 0)

    class Order(Model):
        permissions = {'admin': FULL, 'editor': FULL}
        areas = Table(Area)
        costs = Table(Cost)
        total = Currency(derived=True)

        def derive(self):
            self.total = sum(area.amount or 0 for area in self.areas)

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
    assert 'margin' in result['errors']

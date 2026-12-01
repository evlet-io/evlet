"""Team and hierarchy row scopes (any_of, Hierarchy.team) on every surface a row scope covers, and the Playground team."""

import json
from urllib.parse import quote

import pytest

from evlet import (Activity, Attachments, Boolean, Child, Database, Hierarchy, Integer, Link, Model, Policy, Registry, Rule, Table, Text,
                   any_of, action, qb)
from evlet.auth import AccessError, User
from evlet.identity import RecordId
from evlet.measures import Count, Sum
from evlet.permissions import scope_condition
from evlet.sqlite import Compiler, compile_statement
from examples.playground.team import seed_team
from support import PASSWORD, client
from support_access import start

ALL = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}
TEAM = Hierarchy('employee', parent='reports_to')


class Employee(Model):
    permissions = {**ALL, 'viewer': Rule(('read',), scope=TEAM.team())}
    full_name = Text(required=True)
    reports_to = Link('employee', index=True)


class LeaveDay(Child):
    half = Boolean(default=False)


class Leave(Model):
    """Viewers read their own and their team's leave, and every leave marked public; they may update it."""
    class Meta:
        activity = Activity()
        attachments = Attachments(max_files=3, max_size=1000)
    permissions = {**ALL, 'viewer': Rule(('read', 'update'), scope=any_of(TEAM.team('employee'), {'public': True}))}
    employee = Link(Employee, index=True)
    days = Integer(default=1)
    public = Boolean(default=False)
    note = Text(default='')
    days_taken = Table(LeaveDay)

    @action('Approve', roles=('admin', 'viewer'))
    def approve(self):
        self.note = 'approved'


class Payslip(Model):
    """Only the records below the user: a manager's reports, never their own."""
    permissions = {**ALL, 'viewer': Rule(('read',), scope=TEAM.team('employee', include_self=False))}
    employee = Link(Employee, index=True)
    amount = Integer(default=0)


MODELS = (Employee, Leave, Payslip)


def people(app, reports=150):
    """A chief, a manager with `reports` indirect reports in five chains, a member (the first report) and an outsider."""
    with app.database.transaction() as tx:
        chief = tx.create(Employee, full_name='Chief').id
        manager = tx.create(Employee, full_name='Manager', reports_to=chief).id
        outsider = tx.create(Employee, full_name='Outsider', reports_to=chief).id
        ids = []
        for index in range(reports):
            ids.append(tx.create(Employee, full_name=f'Report {index}', reports_to=manager if index < 5 else ids[index - 5]).id)
        for employee in (chief, manager, outsider, *ids):
            tx.create(Leave, employee=employee, days=2)
            tx.create(Payslip, employee=employee, amount=100)
        tx.create(Leave, employee=chief, days=7, public=True)
    return {'chief': chief, 'manager': manager, 'member': ids[0], 'outsider': outsider, 'deep': ids[-1], 'reports': ids}


def sign_in(app, name, employee):
    status, user, _ = client(app)('POST', '/api/auth/users', {'username': name, 'password': PASSWORD, 'role': 'viewer'})
    assert status == 201, user
    app.business.auth.link_user(user['id'], Employee, employee)
    return client(app, name)


def listed(c, model, filters=None):
    status, page, _ = c('GET', f'/api/{model}?limit=100' + ('' if filters is None else '&filters=' + quote(json.dumps(filters))))
    assert status == 200, page
    return page


def total(c, model, filters=None):
    return listed(c, model, filters)['total']


@pytest.fixture
def team(tmp_path):
    return start(Database(tmp_path / 'team.sqlite3', Registry(*MODELS)))


def test_team_scopes_cover_lists_aggregates_records_files_and_tools(team):
    app = team
    found = people(app)
    reports = found['reports']
    manager, member, outsider = (sign_in(app, name, found[name]) for name in ('manager', 'member', 'outsider'))
    admin = client(app)
    # The manager sees themselves and all 150 indirect reports; HR (admin) sees everyone.
    assert total(manager, 'employee') == 151 and total(admin, 'employee') == 153
    # A member of a chain sees themselves and the reports below them; the outsider only themselves.
    assert total(member, 'employee') == len({found['member'], *reports[5::5]}) and total(outsider, 'employee') == 1
    # Own or team leave, or the public one.
    assert total(manager, 'leave') == 152 and total(outsider, 'leave') == 2 and total(member, 'leave', {'public': True}) == 1
    # include_self=False: the manager's reports, not their own payslip; a leaf sees no payslip.
    assert total(manager, 'payslip') == 150 and total(sign_in(app, 'deep', found['deep']), 'payslip') == 0
    status, body, _ = manager('GET', '/api/leave/aggregate?measures=' + quote('n:count,d:sum:days'))
    assert status == 200 and body['items'] == [{'n': 152, 'd': 151 * 2 + 7}], body
    assert outsider('GET', '/api/payslip/aggregate?measures=' + quote('n:count'))[1]['items'] == [{'n': 0}]
    # Detail, writes, actions, attachments and activity follow the same scope.
    with app.database.transaction() as tx:
        rows = {RecordId(row['employee']): str(RecordId(row['id'])) for row in tx.connection.execute('SELECT id, employee FROM leave WHERE public = ?', (False,))}
    deep, theirs = f"/api/leave/{rows[found['deep']]}", f"/api/leave/{rows[found['outsider']]}"
    assert manager('GET', deep)[0] == 200 and manager('GET', theirs)[0] == 404 and outsider('GET', deep)[0] == 404
    etag = manager('GET', deep)[2][b'etag']
    assert manager('PATCH', deep, {'note': 'seen'}, headers={b'if-match': etag})[0] == 200
    assert outsider('PATCH', deep, {'note': 'no'}, headers={b'if-match': etag})[0] == 404
    etag = manager('GET', deep)[2][b'etag']
    assert manager('POST', deep + '/actions/approve', headers={b'if-match': etag})[0] == 200
    assert outsider('POST', deep + '/actions/approve', headers={b'if-match': etag})[0] == 404
    file = admin('POST', deep + '/attachments', {'name': 'a.txt', 'content': 'YQ=='})[1]
    assert manager('GET', deep + f"/attachments/{file['id']}")[0] == 200 and outsider('GET', deep + f"/attachments/{file['id']}")[0] == 404
    assert manager('GET', deep + '/activity')[0] == 200 and outsider('GET', deep + '/activity')[0] == 404
    # Filtering by a Link to someone in the team is allowed, outside it refused.
    assert total(manager, 'leave', {'employee': found['deep']}) == 1
    assert manager('GET', '/api/leave?filters=' + quote(json.dumps({'employee': found['outsider']})))[0] == 403
    # Links to employees outside the scope read as empty.
    assert listed(outsider, 'leave', {'public': True})['items'][0]['employee'] is None

    # Eva and MCP tools run the same routes in process, so they see the same team.
    def tool(c, name, **values):
        status, body, _ = c('POST', '/api/_tools/execute', {'tool': name, 'arguments': values})
        return status, body.get('result')
    assert tool(manager, 'list_records', model='employee')[1]['total'] == 151
    assert tool(manager, 'aggregate_records', model='payslip', measures='n:count')[1]['items'] == [{'n': 150}]
    assert tool(manager, 'get_record', model='employee', id=str(found['outsider']))[0] == 404
    assert tool(outsider, 'record_history', model='leave', id=rows[found['deep']])[0] == 404
    assert tool(outsider, 'list_records', model='leave')[1]['total'] == 2
    # Moving the outsider into the manager's team changes what the manager sees at once.
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE employee SET reports_to = ? WHERE id = ?', (found['deep'], found['outsider']))
    assert total(manager, 'employee') == 152
    # Filters on child tables apply inside the scope.
    admin('POST', '/api/leave', {'employee': found['deep'], 'children': {'days_taken': [{'half': True}]}})
    admin('POST', '/api/leave', {'employee': found['chief'], 'children': {'days_taken': [{'half': True}]}})
    half = [{'child': 'days_taken', 'match': 'any', 'where': [['half', 'eq', True]]}]
    assert (total(admin, 'leave', half), total(manager, 'leave', half), total(outsider, 'leave', half)) == (2, 1, 0)
    assert total(manager, 'leave', [['days', 'gte', 2], ['public', 'eq', False]]) == 152
    status, body, _ = manager('GET', '/api/leave/aggregate?measures=' + quote('n:count') + '&filters=' + quote(json.dumps(half)))
    assert status == 200 and body['items'] == [{'n': 1}], body


def test_cycles_stop_and_a_user_without_a_linked_record_sees_nothing(team):
    with team.database.transaction() as tx:
        first = tx.create(Employee, full_name='First').id
        second = tx.create(Employee, full_name='Second', reports_to=first).id
        tx.connection.execute('UPDATE employee SET reports_to = ? WHERE id = ?', (second, first))
    assert total(sign_in(team, 'looped', first), 'employee') == 2
    assert client(team)('POST', '/api/auth/users', {'username': 'unlinked', 'password': PASSWORD, 'role': 'viewer'})[0] == 201
    assert total(client(team, 'unlinked'), 'employee') == 0


def test_context_reads_and_the_query_plan_use_the_team(team):
    found = people(team, reports=12)
    user = User(99, 'manager', 'viewer', (('employee', found['manager']),))
    with team.business.context(user, readonly=True) as context:
        assert context.aggregate(Payslip, measures={'n': Count(), 's': Sum('amount')}) == [{'n': 12, 's': 1200}]
        assert context.list(Employee, limit=100)['total'] == 13
        with pytest.raises(AccessError):
            context.measures(Employee, found['outsider'])
    sql, values = compile_statement(qb.select(qb.table('payslip', 'record'), qb.count()).where(team.business.policy.scope(user, Payslip)))
    with team.database.transaction() as tx:
        plan = [row[-1] for row in tx.connection.execute('EXPLAIN QUERY PLAN ' + sql, values)]
    # The team is computed once, each level is an index lookup on reports_to, and payslips are found through their index.
    assert 'MATERIALIZE evlet_team' in plan, plan
    assert any(step.startswith('SEARCH below USING') and 'reports_to' in step for step in plan), plan
    assert any(step.startswith('SEARCH record USING') and 'employee' in step for step in plan), plan


def test_declarations_are_checked_when_the_policy_is_built():
    class Badge(Model):
        employee = Link(Employee)

    registry = Registry(*MODELS, Badge)
    with pytest.raises(ValueError, match='team field'):
        Policy(registry, rules={('viewer', Badge): Rule(('read',), scope=TEAM.team('id'))})
    with pytest.raises(ValueError, match='must be a Link to the same model'):
        Policy(registry, rules={('viewer', Badge): Rule(('read',), scope=Hierarchy('employee', parent='name').team())})
    with pytest.raises(ValueError, match='any_of'):
        any_of()
    with pytest.raises(ValueError):
        Hierarchy('employee', parent='')
    # A team inside any_of is checked too, and a Link path to the hierarchy model is accepted.
    with pytest.raises(ValueError, match='team field'):
        Policy(registry, rules={('viewer', Badge): Rule(('read',), scope=any_of({'id': 1}, TEAM.team('nothing')))})
    Policy(registry, rules={('viewer', Badge): Rule(('read',), scope=TEAM.team('employee__reports_to'))})


def test_scope_conditions_compile_to_parameterized_sql():
    def compiled(condition):
        compiler = Compiler()
        return compiler.expression(condition), compiler.values

    registry = Registry(*MODELS)
    nobody = User(1, 'u', 'viewer')
    sql, values = compiled(scope_condition(registry, Leave, TEAM.team('employee')(User(1, 'u', 'viewer', (('employee', 4), ('employee', 2), ('customer', 9))))))
    assert 'WITH RECURSIVE' in sql and values == [2, 4]
    assert qb.always(scope_condition(registry, Leave, {}))
    assert qb.always(scope_condition(registry, Leave, any_of({}, TEAM.team('employee'))(nobody)))
    assert compiled(scope_condition(registry, Leave, any_of(TEAM.team('employee'))(nobody))) == ('(1=0)', [])
    sql, values = compiled(scope_condition(registry, Leave, any_of({'days__gt': 3, 'public': True}, {'note': 'x'})(nobody)))
    assert sql == '(("record"."days" > ? AND "record"."public" = ?) OR ("record"."note" = ?))'
    assert values[0] == 3 and values[1] in (1, True) and values[2] == 'x'
    with pytest.raises(ValueError, match='filter object'):
        scope_condition(registry, Leave, ['days', 'eq', 1])


# ---------- the Playground team demo ----------

def names(c):
    return sorted(item['full_name'] for item in listed(c, 'employee')['items'])


def test_the_playground_manager_member_and_outsider_see_their_part_of_the_team(secured):
    accounts = seed_team(secured, PASSWORD)
    manager, member, outsider = (client(secured, name) for name in ('manager', 'member', 'outsider'))
    assert names(manager) == ['Mariam Haddad', 'Omar Khalil', 'Ravi Menon', 'Sara Nasser']
    assert names(member) == ['Omar Khalil', 'Sara Nasser'] and names(outsider) == ['Priya Shah']
    # HR (editor and admin) sees everyone; the outsider cannot open the manager's record.
    assert len(names(client(secured, 'editor'))) == 5
    assert outsider('GET', f"/api/employee/{accounts['manager']}")[0] == 404
    # The member's manager is outside their scope, so the link reads as empty.
    assert member('GET', f"/api/employee/{accounts['member']}")[1]['reports_to'] is None
    assert manager('GET', f"/api/employee/{accounts['member']}")[1]['reports_to'] == str(accounts['manager'])
    # Related blocks and charts on the record page read through the same routes, so the scope applies to them too.
    entry = next(item for item in manager('GET', '/api/schema')[1]['models'] if item['name'] == 'employee')
    blocks = entry['record_layout']['blocks']
    assert [(block['kind'], block['name'], block['main']) for block in blocks[:4]] == [
        ('section', 'Employee', True), ('section', 'Team', True), ('table', 'skills', True), ('table', 'skill_levels', False)]
    assert [block['kind'] for block in blocks[4:]] == ['html', 'chart', 'chart', 'related', 'related', 'custom']
    assert next(group for group in entry['layout'] if group['label'] == 'Team').get('heading') is True
    assert 'side_blocks' not in entry
    reports, same = blocks[7], blocks[8]

    def related(c, block, record, department=None):
        filters = [[block['link'], 'eq', record]] + [[field, op, department] for field, op, _ in block['filters']]
        return c('GET', f"/api/employee?order_by={','.join(block['order'])}&filters=" + quote(json.dumps(filters)))
    status, page, _ = related(manager, reports, accounts['manager'])
    assert status == 200 and [item['full_name'] for item in page['items']] == ['Omar Khalil', 'Ravi Menon']
    assert [item['full_name'] for item in related(manager, same, accounts['manager'], 'operations')[1]['items']] == ['Omar Khalil']
    chart = '/api/employee/aggregate?measures=people&group_by=department&filters=' + quote(json.dumps([['reports_to', 'eq', accounts['manager']]]))
    assert manager('GET', chart)[1]['items'] == [{'department': 'finance', 'people': 1}, {'department': 'operations', 'people': 1}]
    assert related(outsider, reports, accounts['manager'])[0] == 403 and outsider('GET', chart)[0] == 403


def test_playground_team_changes_are_on_record(secured):
    from examples.playground.models import Employee as PlaygroundEmployee
    accounts = seed_team(secured, PASSWORD)
    with secured.database._connection() as connection:
        logged = [tuple(row) for row in connection.execute("SELECT actor, area, target, detail FROM evlet_audit WHERE area='Users' ORDER BY id")]
    assert logged[-3:] == [('team-demo', 'Users', name, f'Linked to employee {accounts[name]}') for name in ('manager', 'member', 'outsider')]
    editor = client(secured, 'editor')
    url = f"/api/employee/{accounts['member']}"
    assert editor('PATCH', url, {'reports_to': accounts['outsider']}, headers={b'if-match': editor('GET', url)[2][b'etag']})[0] == 200
    # The demo wrote the records as the engine; the editor changed this one.
    audit = editor('GET', url)[1]['_audit']
    assert audit['created_by'] is None and audit['modified_by'] == {'id': 3, 'name': 'editor'} and audit['modified_at'] > audit['created_at']
    status, history, _ = editor('GET', url + '/history')
    assert status == 200 and 'reports_to' in json.dumps(history)
    secured.business.auth.unlink_user(secured.business.auth.users()[-1]['id'], PlaygroundEmployee, accounts['outsider'], actor='hr-admin')
    with secured.database._connection() as connection:
        assert tuple(connection.execute('SELECT actor, detail FROM evlet_audit ORDER BY id DESC LIMIT 1').fetchone()) == (
            'hr-admin', f"Unlinked from employee {accounts['outsider']}")


def test_playground_recognise_writes_its_ledger_in_the_actions_transaction(secured):
    from examples.playground.models import RECOGNITION_LIMIT, Recognition
    accounts = seed_team(secured, PASSWORD)
    editor = client(secured, 'editor')
    url = f"/api/employee/{accounts['member']}"

    def recognise(c, points):
        return c('POST', url + '/actions/recognise', {'points': points, 'reason': 'Helped a customer'}, headers={b'if-match': c('GET', url)[2][b'etag']})
    status, body, _ = recognise(editor, 40)
    assert status == 200 and body['_outcome'] == {'points_this_month': 40}, body
    assert recognise(editor, 50)[1]['_outcome'] == {'points_this_month': 90}
    status, body, _ = recognise(editor, 20)
    assert status == 422 and body['fields'] == {'points': f'Only {RECOGNITION_LIMIT - 90} points are left this month'}
    with secured.database.transaction() as tx:
        assert [row.points for row in tx.list(Recognition, filters={'employee': accounts['member']}, order_by=('id',))] == [40, 50]
    # A ledger model has no routes, and viewers may not run the action.
    assert editor('GET', '/api/recognition')[0] == 404
    assert recognise(client(secured, 'member'), 1)[0] == 403


def test_playground_skill_levels_are_derived_and_delete_waits_for_reports(secured):
    accounts = seed_team(secured, PASSWORD)
    editor = client(secured, 'editor')
    url = f"/api/employee/{accounts['member']}"
    patch = lambda path, body: editor('PATCH', path, body, headers={b'if-match': editor('GET', path)[2][b'etag']})
    skills = {'create': [{'section': 'Languages'}, {'skill': 'Python', 'level': 'expert'}, {'skill': 'SQL', 'level': 'learning'},
                         {'section': 'Tools'}, {'skill': 'Excel', 'level': 'expert'}]}
    status, body, _ = patch(url, {'children': {'skills': skills}})
    assert status == 200, body
    # Section rows group the skills; derive() counts real skills only.
    assert [row.get('section') or row['skill'] for row in body['children']['skills']] == ['Languages', 'Python', 'SQL', 'Tools', 'Excel']
    assert body['skill_count'] == 3
    assert [(row['level'], row['skills']) for row in body['children']['skill_levels']] == [('learning', 1), ('expert', 2)]
    schema = editor('GET', '/api/schema')[1]
    employee = next(model for model in schema['models'] if model['name'] == 'employee')
    assert employee['cards'] == ['skill_count']
    assert {child['name']: child.get('read_only', False) for child in employee['children']} == {'skills': False, 'skill_levels': True}
    assert next(child for child in employee['children'] if child['name'] == 'skills')['sections'] is True
    # Nobody writes the derived values.
    status, refused, _ = patch(url, {'skill_count': 9})
    assert status == 422 and refused['fields'] == {'skill_count': 'DERIVED_FIELD_WRITE: this value is set by the record'}
    # The manager and the member have reports, so their deletes are refused; someone nobody reports to can go.
    for record in (accounts['manager'], accounts['member']):
        path = f'/api/employee/{record}'
        assert editor('DELETE', path, None, headers={b'if-match': editor('GET', path)[2][b'etag']})[0] == 409
        assert editor('GET', path)[0] == 200
    outsider = f"/api/employee/{accounts['outsider']}"
    assert editor('DELETE', outsider, None, headers={b'if-match': editor('GET', outsider)[2][b'etag']})[0] == 204

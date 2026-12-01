"""The state manager: moves with by, when, remarks and asks, the hooks' order and rollback, and moves changed per instance."""

import pytest

from evlet import Integer, Model, Rule, State, Text, ValidationError, state, validate
from evlet.auth import KeyAccess, User
from evlet.calc import F
from support import client
from support_states import ADMIN, Counting, build, counted, etag, move, patch, record_id, schema_model, signed, template, user_id

Step, Move, Remark = State.Step, State.Move, State.Remark
ORDER, FAIL = [], set()
ROLES = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')),
         'viewer': Rule(('read',)), 'manager': Rule(('read', 'update'))}


class Note(Model):
    """A record the hooks write, so a rollback can be seen."""
    permissions = ROLES
    text = Text(default='')


class Ticket(Model):
    permissions = ROLES
    title = Text(default='')
    approver = Integer()
    discount = Integer(default=0)
    # Where the ticket is in its process, so it may change while the ticket is locked.
    reason = Text(versioned=False)
    docstate = State(
        Step('draft', 'Draft'),
        Step('review', 'In review', color='amber', lock=True),
        Step('done', 'Done', color='green', lock=True),
        Step('void', 'Void', color='rose', lock=True, final=True),
        rules=(
            Move('draft', 'review', 'Submit', key='submit', remark=Remark('optional', label='Note', required_when=F('discount') > 15)),
            Move('review', 'done', 'Approve', key='approve', by=('manager', F('approver')), primary=True),
            Move('review', 'draft', 'Send back', key='back', remark='required', ask=('reason',)),
            Move(('draft', 'review', 'done'), 'void', 'Void', key='void', by=('admin',), remark='required'),
            Move('done', 'draft', 'Reopen', key='reopen', by=()),
        ))

    def hook(self, kind):
        ORDER.append((kind, self.docstate, self.before.docstate if self.before else None, self.is_new))
        if kind in FAIL:
            if kind != 'validate':
                self.context.session.create(Note, text=f'written by {kind}')
            raise ValidationError({'_form': f'{kind} refused'})

    @state.exit('review')
    def leave_review(self):
        self.hook('exit')

    @state('done')
    def enter_done(self):
        self.hook('enter')
        self.title = self.title + ' (done)'

    @validate
    def check(self):
        if self.docstate in ('review', 'done') or 'validate' in FAIL:
            self.hook('validate')
        if self.title == 'read only':
            self.title = 'changed'


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, Note, Ticket, roles=('manager',), users=('editor', 'manager', 'viewer'), database=Counting)


@pytest.fixture
def app(built, tmp_path):
    ORDER.clear()
    FAIL.clear()
    with built.open(tmp_path) as app:
        yield app


def ticket(c, **values):
    status, body, _ = c('POST', '/api/ticket', {'title': 'Printer', **values})
    assert status == 201, body
    return f"/api/ticket/{body['id']}"


def force(app, url, **values):
    with app.database.transaction() as tx, tx.maintenance():
        tx.update(Ticket, record_id(url), **values)


def test_moves_check_by_when_and_remarks_and_log_the_move(app):
    c, editor, manager = signed(app), signed(app, 'editor'), signed(app, 'manager')
    url = ticket(c)
    # A remark is optional on Submit unless the discount is over 15, then required.
    assert move(editor, url, 'submit', {'remark': 'x' * 1001})[1]['fields'] == {'remark': 'Write a remark of at most 1000 characters'}
    force(app, url, discount=20)
    assert move(editor, url, 'submit')[1]['fields'] == {'remark': 'Submit needs a remark'}
    status, body, _ = move(editor, url, 'submit', {'remark': '  Big discount  '})
    assert status == 200 and body['docstate'] == 'review', body
    entry = editor('GET', url + '/activity')[1]['items'][0]
    assert (entry['kind'], entry['rule'], entry['remark'], entry['data']['to']) == ('moved', 'submit', 'Big discount', 'review')
    # by: a custom role or the user a field names; the editor is neither.
    assert move(editor, url, 'approve')[:2] == (403, {'error': 'Your role cannot use Approve'})
    assert [(item['key'], item['allowed'], item.get('primary')) for item in editor('GET', url)[1]['_moves']] == [
        ('approve', False, True), ('back', True, None), ('void', False, None)]
    # A move with no remark box refuses a remark; one that requires a remark refuses none.
    assert move(manager, url, 'approve', {'remark': 'ok'})[1]['fields'] == {'remark': 'Approve takes no remark'}
    assert move(editor, url, 'back', {'reason': 'Wrong model'})[1]['fields'] == {'remark': 'Send back needs a remark'}
    status, body, _ = move(editor, url, 'back', {'remark': 'Please check', 'reason': 'Wrong model'})
    assert status == 200 and (body['docstate'], body['reason']) == ('draft', 'Wrong model'), body
    # The user named by a field may use the move.
    force(app, url, approver=user_id(app, 'editor'))
    assert move(editor, url, 'submit', {'remark': 'Again'})[0] == 200
    assert move(editor, url, 'approve')[1]['docstate'] == 'done'


def test_unknown_wrong_state_final_and_application_only_moves(app):
    c = signed(app)
    url = ticket(c)
    assert move(c, url, 'nothing')[:2] == (404, {'error': 'Move not found'})
    assert move(c, url, 'approve')[:2] == (409, {'error': 'This record cannot move from draft to done'})
    # by=() is for application code only: never offered or published, refused over HTTP, allowed in trusted Python.
    force(app, url, docstate='done')
    assert 'reopen' not in [item['key'] for item in c('GET', url)[1]['_moves']]
    assert 'reopen' not in [rule['key'] for rule in schema_model(c, 'ticket')['state']['rules']]
    assert move(c, url, 'reopen')[:2] == (403, {'error': 'Reopen is made by the application only'})
    with app.business.context(ADMIN) as context:
        assert context.move(Ticket, record_id(url), 'reopen')['docstate'] == 'draft'
        context.move(Ticket, record_id(url), 'void', remark='Duplicate')
    assert move(c, url, 'reopen')[:2] == (409, {'error': 'This record is void, which is final; it has no moves'})


def test_the_schema_publishes_steps_and_moves(app):
    entry = schema_model(signed(app), 'ticket')
    assert [(step['key'], step['label'], step['color'], step['lock'], step['final']) for step in entry['state']['steps']] == [
        ('draft', 'Draft', None, False, False), ('review', 'In review', 'amber', True, False), ('done', 'Done', 'green', True, False),
        ('void', 'Void', 'rose', True, True)]
    rules = {rule['key']: rule for rule in entry['state']['rules']}
    assert rules['submit']['remark'] == {'mode': 'optional', 'label': 'Note'} and rules['back']['asks'] == ['reason']
    assert rules['approve']['by'] == ['manager'] and rules['approve']['primary'] and rules['void']['from'] == ['draft', 'review', 'done']
    field = next(item for item in entry['fields'] if item['name'] == 'docstate')
    assert field['state'] and field['colors'] == {'review': 'amber', 'done': 'green', 'void': 'rose'}


def test_hooks_run_in_order_and_see_the_document_before_and_after(app):
    c, manager = signed(app), signed(app, 'manager')
    url = ticket(c)
    assert move(c, url, 'submit')[0] == 200
    ORDER.clear()
    status, body, _ = move(manager, url, 'approve')
    assert status == 200 and body['title'] == 'Printer (done)'
    # @state.exit sees the old state, @state the new one, and @validate the final values after them.
    assert ORDER == [('exit', 'review', 'review', False), ('enter', 'done', 'review', False), ('validate', 'done', 'review', False)]


@pytest.mark.parametrize('kind', ['exit', 'enter', 'validate'])
def test_a_refusal_from_any_hook_rolls_back_the_move_and_what_hooks_wrote(app, kind):
    c, manager = signed(app), signed(app, 'manager')
    url = ticket(c)
    assert move(c, url, 'submit')[0] == 200
    entries = c('GET', url + '/activity')[1]['total']
    FAIL.add(kind)
    status, body, _ = move(manager, url, 'approve')
    assert (status, body['fields']) == (422, {'_form': f'{kind} refused'})
    assert c('GET', url)[1]['docstate'] == 'review' and app.database.count(Note) == 0
    assert c('GET', url + '/activity')[1]['total'] == entries
    # Python callers get the same error, and their context carries on.
    with app.business.context(ADMIN) as context:
        with pytest.raises(ValidationError, match=f'{kind} refused'):
            context.move(Ticket, record_id(url), 'approve')
        assert context.get(Ticket, record_id(url)).docstate == 'review'


def test_validate_runs_on_every_save_read_only_with_is_new(app):
    c = signed(app)
    FAIL.add('validate')
    assert c('POST', '/api/ticket', {'title': 'x'})[1]['fields'] == {'_form': 'validate refused'}
    assert ORDER[-1] == ('validate', 'draft', None, True)
    FAIL.clear()
    url = ticket(c)
    FAIL.add('validate')
    assert patch(c, url, {'title': 'y'})[1]['fields'] == {'_form': 'validate refused'}
    assert ORDER[-1] == ('validate', 'draft', 'draft', False)
    FAIL.clear()
    # Assigning in @validate is refused: it only checks.
    status, body, _ = patch(c, url, {'title': 'read only'})
    assert status == 422 and 'read only' in body['fields']['_form']


def test_locked_steps_keep_versioned_fields_and_take_unversioned_ones(app):
    c = signed(app)
    url = ticket(c)
    assert move(c, url, 'submit')[0] == 200
    assert patch(c, url, {'title': 'New'})[1]['fields'] == {'title': 'This record is review, so it is locked'}
    status, body, _ = patch(c, url, {'reason': 'Waiting for the part'})
    assert status == 200 and body['reason'] == 'Waiting for the part' and body['title'] == 'Printer'
    assert c('DELETE', url, headers=etag(c, url))[0] == 409


def test_field_permissions_hide_move_conditions_and_reasons(app):
    moves = signed(app, 'viewer')('GET', ticket(signed(app)))[1]['_moves']
    assert all(not item['allowed'] for item in moves)
    assert {item['reason'] for item in moves} <= {'Your role cannot use this move', 'You cannot change this record'}


@pytest.mark.parametrize('origin', ['eva', 'mcp'])
def test_tool_moves_go_through_the_same_checks(app, origin):
    from evlet.connector import ConnectorError
    from evlet.tools import ApprovalNeeded
    c = signed(app)
    url = ticket(c)
    editor_id = user_id(app, 'editor')
    tools = app.business.tools
    caller = User(editor_id, 'editor', 'editor', access=KeyAccess(True, None, None, None, origin))

    def run(arguments):
        """Run a tool call, approving it once as the person when it asks."""
        try:
            return tools.execute(caller, 'change_state', arguments)
        except ApprovalNeeded as asked:
            assert asked.approval['summary']['operation'] == arguments['rule']
            tools.decide(User(editor_id, 'editor', 'editor'), asked.approval['id'], True)
            return tools.execute(caller, 'change_state', arguments)
    target = {'model': 'ticket', 'id': record_id(url)}
    # A move for other roles is refused without asking anyone.
    with pytest.raises(ConnectorError) as refused:
        tools.execute(caller, 'change_state', {**target, 'rule': 'void', 'remark': 'x'})
    assert refused.value.status == 403
    run({**target, 'rule': 'submit'})
    assert c('GET', url)[1]['docstate'] == 'review'
    with pytest.raises(ConnectorError) as refused:
        run({**target, 'rule': 'back', 'values': {'reason': 'x'}})
    assert refused.value.status == 422 and refused.value.fields == {'remark': 'Send back needs a remark'}
    run({**target, 'rule': 'back', 'remark': 'Recheck', 'values': {'reason': 'x'}})
    entry = c('GET', url + '/activity')[1]['items'][0]
    # Logged as the person, via the assistant.
    assert (entry['rule'], entry['remark'], entry['actor']) == ('back', 'Recheck', editor_id)
    if origin == 'eva':
        assert entry['via'] == 'Eva'
    assert c('GET', url)[1]['docstate'] == 'draft'


def test_a_move_and_its_moves_cost_a_bounded_number_of_statements(app):
    c = signed(app)
    url = ticket(c)
    (status, body, _), reading = counted(c, 'GET', url)
    assert status == 200 and [item['key'] for item in body['_moves']] == ['submit', 'void']
    headers = etag(c, url)
    (status, _, _), moving = counted(c, 'POST', url + '/moves/submit', {}, headers=headers)
    assert status == 200
    # Not a statement per move: measured 11 and 23 on 13-11-2026, with room for small changes.
    assert reading <= 14 and moving <= 28, (reading, moving)


# Moves changed on an instance (evlet_overrides kinds "state" and "rule")

def overrides(c, *changes):
    return c('POST', '/api/_controls/overrides', {'changes': [{'kind': kind, 'key': key, 'value': value} for kind, key, value in changes]})


def state_schema(c):
    return schema_model(c, 'ticket')['state']


def test_labels_colours_and_code_moves_change_by_key(app):
    c = signed(app)
    status, body, _ = overrides(c, ('state', 'Ticket.review', {'label': 'Checking', 'color': 'blue'}),
                                ('rule', 'Ticket.submit', {'label': 'Send for checking', 'remark': 'required'}),
                                ('rule', 'Ticket.void', {'off': True}))
    assert status == 200, body
    schema = state_schema(c)
    assert next(step for step in schema['steps'] if step['key'] == 'review') == {
        'key': 'review', 'label': 'Checking', 'color': 'blue', 'lock': True, 'release': False, 'final': False}
    assert [rule['key'] for rule in schema['rules']] == ['submit', 'approve', 'back']
    url = ticket(c)
    assert [(item['key'], item['label']) for item in c('GET', url)[1]['_moves']] == [('submit', 'Send for checking')]
    assert move(c, url, 'void', {'remark': 'x'})[0] == 404
    assert move(c, url, 'submit')[1]['fields'] == {'remark': 'Send for checking needs a remark'}
    assert move(c, url, 'submit', {'remark': 'Ready'})[0] == 200
    # The move logs the move key and the rule set version it used.
    with app.database.transaction() as tx:
        version = tx.connection.execute('SELECT version FROM evlet_config').fetchone()[0]
        logged = tx.connection.execute("SELECT rule, rules_version FROM evlet_activity WHERE kind='moved' ORDER BY id DESC").fetchone()
        assert tuple(logged) == ('submit', version)
    # Deleting the overrides goes back to the code.
    overrides(c, ('rule', 'Ticket.void', None), ('rule', 'Ticket.submit', None), ('state', 'Ticket.review', None))
    assert [rule['key'] for rule in state_schema(c)['rules']] == ['submit', 'approve', 'back', 'void']


def test_an_added_move_with_a_text_condition_and_approval_levels(app):
    c, manager = signed(app), signed(app, 'manager')
    status, body, _ = overrides(c, ('rule', 'Ticket.hold', {'from': ['review'], 'to': 'draft', 'label': 'Hold', 'by': ['manager'],
                                                            'when': 'discount > 10'}),
                                ('rule', 'Ticket.approve', {'levels': [{'by': ['manager'], 'pending': 'Pending manager approval'},
                                                                       {'by': ['admin'], 'when': 'discount >= 50', 'pending': 'Pending admin'}]}))
    assert status == 200, body
    url = ticket(c, discount=5)
    move(c, url, 'submit')
    moves = {item['key']: item for item in manager('GET', url)[1]['_moves']}
    assert moves['hold']['allowed'] is False and moves['hold']['reason'] == 'The condition for this move is not met'
    assert moves['approve']['pending'] == 'Pending manager approval'
    # The admin level does not apply under 50, so the manager's approval moves it.
    assert move(manager, url, 'approve')[1]['docstate'] == 'done'


@pytest.mark.parametrize('changes, message', [
    ((('rule', 'Ticket.ghost', {'from': ['draft'], 'to': 'nowhere'}),), 'unknown state'),
    ((('rule', 'Ticket.undo', {'from': ['void'], 'to': 'draft'}),), 'leaves a final state'),
    ((('rule', 'Ticket.submit', {'by': ['nobody']}),), 'not a role of this instance'),
    ((('rule', 'Ticket.submit', {'when': 'colour == "red"'}),), "colour isn't a field"),
    ((('rule', 'Ticket.approve', {'levels': [{'by': ['manager']}]}),), 'pending text'),
    ((('rule', 'Ticket.missing', {'label': 'x'}),), 'names no code rule'),
    ((('rule', 'Ticket.submit', {'from': ['review']}),), 'change '),
    ((('state', 'Ticket.nowhere', {'label': 'x'}),), 'not a step'),
    ((('state', 'Ticket.review', {'lock': False}),), 'label'),
    ((('rule', 'Nobody.submit', {'label': 'x'}),), 'name a model with a State'),
    ((('rule', 'Ticket.submit', {'off': True}), ('rule', 'Ticket.void', {'off': True})), 'no rule leaves draft'),
])
def test_a_rule_set_that_does_not_hold_is_refused_on_save(app, changes, message):
    status, body, _ = overrides(signed(app), *changes)
    assert status == 422 and message in body['fields']['changes.0'], body


def test_orphans_are_ignored_and_other_processes_follow_the_version(app):
    c = signed(app)
    with app.database.transaction() as tx:
        tx.connection.execute("INSERT INTO evlet_overrides (kind, key, value) VALUES ('rule', 'Ticket.retired', '{\"label\": \"Old\"}')")
        tx.connection.execute('UPDATE evlet_config SET version = version + 1')
    listed = c('GET', '/api/_controls/overrides')[1]
    assert any(problem['key'] == 'Ticket.retired' and 'orphaned' in problem['error'] for problem in listed['problems'])
    assert [rule['key'] for rule in state_schema(c)['rules']] == ['submit', 'approve', 'back', 'void']
    # A second process on the same database picks up a change on its next request.
    other = build(app.database)
    assert overrides(c, ('rule', 'Ticket.submit', {'label': 'Propose'}))[0] == 200
    assert next(rule['label'] for rule in state_schema(client(other))['rules'] if rule['key'] == 'submit') == 'Propose'

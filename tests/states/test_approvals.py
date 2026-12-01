"""Approval levels on a move: order, conditions, one person per level, rejection, self-approval and voided approvals."""

import pytest

from evlet import Integer, Model, Rule, State, Text, action
from evlet.calc import F
from support_states import Counting, counted, etag, move, patch, record_id, signed, template, user_id

Step, Move, Level = State.Step, State.Move, State.Level
APPROVERS = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')),
             'viewer': Rule(('read',)), 'manager': Rule(('read', 'create', 'update')), 'cfo': Rule(('read', 'update')),
             'director': Rule(('read', 'update'))}
PEOPLE = ('editor', 'manager', 'cfo', 'director')


class Purchase(Model):
    permissions = APPROVERS
    total = Integer(default=0)
    docstate = State(
        Step('draft'), Step('review', 'In review', lock=True), Step('approved', lock=True, final=True),
        rules=(Move('draft', 'review', 'Submit', key='submit', by=('editor', 'manager')),
               Move('review', 'approved', 'Approve', key='approve', remark='optional', levels=(
                   Level(by=('manager',), pending='Pending manager approval'),
                   Level(by=('cfo', 'manager'), when=F('total') >= 10000, pending='Pending CFO approval'),
                   Level(by=('director',), when=F('total') >= 50000, pending='Pending director approval'))),
               Move('review', 'draft', 'Reject', key='reject', reject=True, remark='required'),
               Move('review', 'draft', 'Withdraw', key='withdraw', by=('editor',))))


class Expense(Model):
    permissions = APPROVERS
    total = Integer(default=0)
    docstate = State(Step('draft'), Step('approved', final=True), rules=(
        Move('draft', 'approved', 'Approve', key='approve', self_approve=True,
             levels=(Level(by=('manager',), pending='Pending manager approval'),)),))


class Spend(Model):
    """An approval out of a state that is not locked, so the record can change while it waits."""
    permissions = APPROVERS
    total = Integer(default=0)
    approver = Integer()
    note = Text(versioned=False)
    docstate = State(
        Step('draft'), Step('review'), Step('approved', lock=True, final=True),
        rules=(Move('draft', 'review', 'Submit', key='submit', by=('editor', 'manager')),
               Move('review', 'approved', 'Approve', key='approve',
                    levels=(Level(by=('manager', F('approver')), pending='Pending first approval'),
                            Level(by=('cfo',), when=F('total') >= 10000, pending='Pending CFO approval')))))

    @action('Double', roles=('admin', 'editor'))
    def double(self):
        self.total = self.total * 2


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, Purchase, Expense, Spend, roles=('manager', 'cfo', 'director'), users=PEOPLE, database=Counting)


@pytest.fixture
def app(built, tmp_path):
    with built.open(tmp_path) as app:
        app.people = {role: signed(app, role) for role in PEOPLE}
        yield app


def submitted(app, total, by='editor', model='purchase', **values):
    person = app.people[by]
    status, body, _ = person('POST', f'/api/{model}', {'total': total, **values})
    assert status == 201, body
    url = f"/api/{model}/{body['id']}"
    assert move(person, url, 'submit')[0] == 200
    return url


def approval(user, url):
    return next(item for item in user('GET', url)[1]['_moves'] if item['key'] == 'approve')


def test_levels_run_in_order_skip_what_does_not_apply_and_take_one_person_each(app):
    people = app.people
    url = submitted(app, 20000)
    # The CFO waits for the manager; the manager sees level 1 with its pending text.
    assert approval(people['cfo'], url) == {
        'key': 'approve', 'to': 'approved', 'label': 'Approve', 'allowed': False, 'reason': 'Waiting for another approver',
        'remark': {'mode': 'optional', 'label': None, 'required': False}, 'level': 1, 'pending': 'Pending manager approval',
        'can_approve': False}
    assert move(people['cfo'], url, 'approve')[0] == 403
    status, body, _ = move(people['manager'], url, 'approve', {'remark': 'Within budget'})
    assert status == 200 and body['docstate'] == 'review'
    entry = people['manager']('GET', url + '/activity')[1]['items'][0]
    assert (entry['kind'], entry['rule'], entry['level'], entry['remark']) == ('approved', 'approve', 0, 'Within budget')
    # Level 2 names managers too, but the manager approved level 1 already.
    assert approval(people['manager'], url)['level'] == 2 and approval(people['manager'], url)['can_approve'] is False
    assert move(people['manager'], url, 'approve')[0] == 403
    assert approval(people['cfo'], url)['pending'] == 'Pending CFO approval'
    # The director level does not apply under 50,000: the CFO's approval is the last, and moves the record.
    status, body, _ = move(people['cfo'], url, 'approve')
    assert status == 200 and body['docstate'] == 'approved', body
    moved = people['cfo']('GET', url + '/activity')[1]['items'][0]
    assert (moved['kind'], moved['rule'], moved['level']) == ('moved', 'approve', 1)
    # All three levels when the total is high enough.
    url = submitted(app, 60000)
    for role in ('manager', 'cfo'):
        assert move(people[role], url, 'approve')[1]['docstate'] == 'review'
    assert approval(people['director'], url)['pending'] == 'Pending director approval'
    assert move(people['director'], url, 'approve')[1]['docstate'] == 'approved'


def test_levels_are_decided_on_entry_and_approvals_expire_on_leaving(app):
    people = app.people
    url = submitted(app, 20000)
    assert move(people['manager'], url, 'approve')[0] == 200
    # A change after entry, outside the engine, does not add the director level to this stay.
    with app.database.transaction() as tx, tx.maintenance():
        tx.update(Purchase, record_id(url), total=90000)
    assert approval(people['cfo'], url)['level'] == 2
    # Withdrawing ends the stay: resubmitted, it starts again at level 1, with levels decided anew.
    assert move(people['editor'], url, 'withdraw')[1]['docstate'] == 'draft'
    assert move(people['editor'], url, 'submit')[0] == 200
    assert approval(people['manager'], url)['level'] == 1
    for role in ('manager', 'cfo'):
        assert move(people[role], url, 'approve')[1]['docstate'] == 'review'
    assert approval(people['director'], url)['level'] == 3


def test_only_the_waiting_level_rejects_and_one_rejection_ends_the_round(app):
    people = app.people
    url = submitted(app, 20000)
    assert move(people['editor'], url, 'reject', {'remark': 'No'})[0] == 403
    assert move(people['cfo'], url, 'reject', {'remark': 'No'})[0] == 403
    reject = next(item for item in people['cfo']('GET', url)[1]['_moves'] if item['key'] == 'reject')
    assert reject['allowed'] is False and reject['reason'] == 'Only the approvers of the waiting level can use this move'
    assert move(people['manager'], url, 'reject')[1]['fields'] == {'remark': 'Reject needs a remark'}
    assert move(people['manager'], url, 'reject', {'remark': 'Quote missing'})[1]['docstate'] == 'draft'
    assert move(people['editor'], url, 'submit')[0] == 200 and approval(people['manager'], url)['level'] == 1


def test_the_creator_approves_only_with_self_approve(app):
    manager = app.people['manager']
    url = submitted(app, 100, by='manager')
    assert approval(manager, url)['can_approve'] is False and move(manager, url, 'approve')[0] == 403
    expense = f"/api/expense/{manager('POST', '/api/expense', {'total': 5})[1]['id']}"
    assert move(manager, expense, 'approve')[1]['docstate'] == 'approved'


def test_awaiting_my_approval_lists_what_each_approver_may_approve_now(app):
    people = app.people
    first, second = submitted(app, 20000), submitted(app, 100)
    move(people['manager'], first, 'approve')

    def waiting(user):
        return sorted(item['id'] for item in user('GET', '/api/purchase?awaiting=me')[1]['items'])
    assert waiting(people['manager']) == [record_id(second)] and waiting(people['cfo']) == [record_id(first)]
    assert waiting(people['director']) == [] and waiting(people['editor']) == []
    assert people['cfo']('GET', '/api/purchase?awaiting=you')[0] == 422


def test_moves_with_an_approval_waiting_cost_a_bounded_number_of_statements(app):
    url = submitted(app, 60000)
    move(app.people['manager'], url, 'approve')
    (status, _, _), reading = counted(app.people['cfo'], 'GET', url)
    assert status == 200 and approval(app.people['cfo'], url)['can_approve']
    # Measured 15 on 13-11-2026: the stay is one statement and the creator one more, for all moves out of the state.
    assert reading <= 17, reading


def test_a_raise_after_entry_brings_back_the_levels_it_needs(app):
    people = app.people
    url = submitted(app, 5000, model='spend')
    assert approval(people['manager'], url)['level'] == 1
    assert patch(people['editor'], url, {'total': 100000})[0] == 200
    # The CFO level now applies: the manager's approval is no longer the last.
    assert move(people['manager'], url, 'approve')[1]['docstate'] == 'review'
    assert approval(people['cfo'], url)['level'] == 2 and move(people['cfo'], url, 'approve')[1]['docstate'] == 'approved'


def test_a_versioned_change_voids_earlier_approvals_and_an_unversioned_one_does_not(app):
    people = app.people
    url = submitted(app, 20000, model='spend')
    assert move(people['manager'], url, 'approve')[0] == 200
    assert patch(people['editor'], url, {'note': 'Quote attached'})[0] == 200
    assert approval(people['cfo'], url)['level'] == 2
    assert patch(people['editor'], url, {'total': 30000})[0] == 200
    assert approval(people['manager'], url)['level'] == 1 and approval(people['cfo'], url)['can_approve'] is False
    # An action that changes the content does the same.
    assert move(people['manager'], url, 'approve')[0] == 200
    assert people['editor']('POST', url + '/actions/double', {}, headers=etag(people['editor'], url))[0] == 200
    assert approval(people['manager'], url)['level'] == 1


def test_pointing_the_approver_field_elsewhere_voids_the_approval(app):
    people = app.people
    url = submitted(app, 20000, model='spend', approver=user_id(app, 'director'))
    assert move(people['director'], url, 'approve')[0] == 200 and approval(people['cfo'], url)['level'] == 2
    assert patch(people['editor'], url, {'approver': user_id(app, 'editor')})[0] == 200
    assert approval(people['cfo'], url)['level'] == 1 and move(people['cfo'], url, 'approve')[0] == 403

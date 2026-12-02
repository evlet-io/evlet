"""Values a role must not see stay hidden on every read path, and hidden stored values never decide a caller's input."""

import json
from urllib.parse import urlencode

import pytest

from evlet import AnyLink, Boolean, Currency, Database, Link, Model, Query, Ref, Registry, Rule, State, Text, User
from evlet.auth import AccessError
from evlet.calc import F
from evlet.permissions import calling
from finite_fixtures import FiniteMeta
from support import client
from support_access import add_user, start

FULL = Rule(('read', 'create', 'update', 'delete'))
ALL = {'admin': FULL, 'editor': Rule(('read', 'create', 'update'))}
# The editor reads only rows marked public.
PUBLIC_ONLY = {**ALL, 'editor': Rule(('read', 'create', 'update'), scope=lambda user: {'public': True})}


class Account(Model):
    permissions = PUBLIC_ONLY
    label = Text(required=True)
    public = Boolean(default=False)


class Ticket(Model):
    Meta = FiniteMeta
    permissions = ALL
    memo = Text(default='')
    account = Link(Account)
    about = AnyLink()


class Plan(Model):
    permissions = PUBLIC_ONLY
    label = Text(required=True)
    public = Boolean(default=False)
    limit = Currency(default='100.00')


class Booking(Model):
    permissions = ALL
    plan = Link(Plan)
    terms = Query(Plan, filters={'id': Ref('plan')}, fields=['limit'])
    limit_copy = Currency(compute='terms.limit', stored=False)


class Vault(Model):
    # Neither model declares permissions, so the hidden Link stays readable to trusted code.
    class Meta:
        api = None
    balance = Currency(default='0')


class Statement(Model):
    Meta = FiniteMeta
    vault = Link(Vault, hidden=True)
    shown_balance = Currency(compute=F('vault.balance'), stored=False)


class Confidential(Model):
    permissions = {'admin': FULL, 'viewer': Rule(('read',), read_fields=('memo',)),
                   'editor': Rule(('read', 'update'), read_fields=('memo',), write_fields=('memo',))}
    memo = Text(default='visible')
    secret = Text(default='approved')
    docstate = State(State.Step('approved'), State.Step('denied'))

    class Meta:
        title_field = 'secret'


@pytest.fixture(scope='module')
def app(tmp_path_factory):
    """One application over every model here; tests only add their own rows."""
    folder = tmp_path_factory.mktemp('hidden')
    application = start(Database(folder / 'hidden.sqlite3', Registry(Account, Ticket, Plan, Booking, Vault, Statement, Confidential)))
    add_user(application, 'editor')
    add_user(application, 'viewer')
    yield application
    application.database.close()


def test_the_draft_preview_hides_links_the_user_cannot_follow(app):
    admin, editor = client(app), client(app, 'editor')
    private = admin('POST', '/api/account', {'label': 'Private'})[1]
    status, ticket, _ = admin('POST', '/api/ticket', {'memo': 'x', 'account': private['id'], 'about': {'model': 'account', 'id': private['id']}})
    assert status == 201, ticket
    # A normal read blanks both, since the editor's row rule hides the account.
    shown = editor('GET', f"/api/ticket/{ticket['id']}")[1]
    assert shown['account'] is None and shown['about'] is None
    # The draft preview of the same saved record must not reveal them either.
    status, draft, _ = editor('POST', '/api/_draft/ticket', {'id': ticket['id'], 'values': {'memo': 'y'}})
    assert status == 200, draft
    values = draft.get('values', draft)
    assert values['account'] is None and values['about'] is None
    # The admin, who can read the account, still sees both.
    values = admin('POST', '/api/_draft/ticket', {'id': ticket['id'], 'values': {}})[1]
    values = values.get('values', values)
    assert values['account'] == private['id'] and values['about'] == {'model': 'account', 'id': private['id']}


def test_a_formula_over_a_row_scoped_query_source_is_not_shown(app):
    admin = client(app)
    plan = admin('POST', '/api/plan', {'label': 'Gold', 'limit': '900'})[1]
    booking = admin('POST', '/api/booking', {'plan': plan['id']})[1]
    assert booking['limit_copy'] == '900.00'
    # The editor's row rule hides the plan, so the copy of its limit would reveal it.
    assert 'limit_copy' not in client(app, 'editor')('GET', f"/api/booking/{booking['id']}")[1]


def test_trusted_code_does_not_fill_the_field_cache_for_callers(app):
    policy, editor = app.business.policy, User(2, 'editor', 'editor')
    # Trusted code (a job, a schedule, start-up work) may read the vault through the formula.
    assert 'shown_balance' in policy.fields(editor, Statement)
    # A caller may not reach a Meta.api = None model, so the formula over it stays hidden.
    with calling():
        assert 'shown_balance' not in policy.fields(editor, Statement)
    assert 'shown_balance' in policy.fields(editor, Statement)


def test_guesses_at_a_hidden_title_or_state_get_uniform_refusals(app):
    admin = client(app)
    record = admin('POST', '/api/confidential', {})[1]
    path = '/api/confidential/' + record['id']
    viewer, editor = client(app, 'viewer'), client(app, 'editor')
    assert not {'title', 'secret', 'docstate'} & viewer('GET', path)[1].keys()
    for field in ('title', 'docstate'):
        for actor in (viewer, editor):
            answers = [actor('POST', '/api/_draft/confidential', {'id': record['id'], 'values': {field: guess}})[:2]
                       for guess in ('approved', 'denied', None, '')]
            assert all(answer == answers[0] and answer[0] == 403 for answer in answers)
        answers = [editor('PATCH', path, {field: guess}, headers={b'if-match': editor('GET', path)[2][b'etag']})[:2] for guess in ('approved', 'denied')]
        assert answers[0] == answers[1] and answers[0][0] == 403
    # Trusted state writes keep their own authority.
    assert admin('PATCH', path, {'title': 'approved', 'docstate': 'approved'}, headers={b'if-match': admin('GET', path)[2][b'etag']})[0] == 200


def test_context_link_filters_match_http_and_keep_denials(app):
    admin, editor = client(app), client(app, 'editor')
    allowed = admin('POST', '/api/account', {'label': 'Allowed', 'public': True})[1]['id']
    hidden = admin('POST', '/api/account', {'label': 'Hidden'})[1]['id']
    record = admin('POST', '/api/ticket', {'account': allowed, 'memo': 'filtered'})[1]
    account = editor('GET', '/api/auth/session')[1]['user']
    with app.business.context(User(account['id'], account['username'], account['role']), readonly=True) as context:
        for filters in ({'account': allowed}, {'account__in': [allowed]}):
            status, page, _ = editor('GET', '/api/ticket?' + urlencode({'filters': json.dumps(filters)}))
            assert status == 200
            rows = context.list(Ticket, filters=filters)
            assert [str(row['id']) for row in rows['rows']] == [item['id'] for item in page['items']] == [record['id']]
            assert [str(row['account']) for row in rows['rows']] == [item['account'] for item in page['items']]
            assert context.count(Ticket, filters=filters) == rows['total'] == 1
        for filters in ({'account': hidden}, {'account__in': [allowed, hidden]}, {'account__ne': allowed}):
            with pytest.raises(AccessError):
                context.list(Ticket, filters=filters)
        with pytest.raises(AccessError):
            context.list(Ticket, order_by=('account',))

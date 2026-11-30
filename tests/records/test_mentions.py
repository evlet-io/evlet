"""Mentions in Activity notes and the per-person inbox: sanitised HTML, permission-safe rows, realtime hints and email."""

import pytest

from evlet import Activity, EventStore, Model, Rule, Text, User
from evlet.richtext import mention_ids, sanitise
from support import PASSWORD, client

ADMIN_ID, EDITOR_ID, VIEWER_ID = 1, 2, 3


class Case(Model):
    class Meta:
        activity = Activity()
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')),
                   'viewer': Rule(())}
    title = Text(default='')


@pytest.fixture
def app(serve):
    return serve(Case)


def mention(user_id, name):
    return f'<span data-mention="{user_id}">{name}</span>'


def case(admin, title='Leak in unit 4'):
    status, created, _ = admin('POST', '/api/case', {'title': title})
    assert status == 201, created
    return created['id']


def note(admin, record, html):
    status, entry, _ = admin('POST', f'/api/case/{record}/activity', {'kind': 'note', 'html': html})
    assert status == 201, entry
    return entry


def test_the_sanitiser_keeps_mentions_only_where_asked():
    markup = '<p>Hi <span data-mention="3" onclick="x()" class="y">Priya</span> <span data-mention="abc">no</span></p>'
    assert sanitise(markup, mentions=True) == ('<p>Hi <span data-mention="3">Priya</span> no</p>', 'Hi @Priya no')
    # A RichText field's value is not an activity: a mention there is plain text.
    assert sanitise(markup)[0] == '<p>Hi Priya no</p>'
    assert mention_ids('<p><span data-mention="4">A</span><span data-mention="4">A</span><span data-mention="5">B</span></p>') == [4, 5]


def test_the_picker_lists_active_people_and_who_can_open_the_record(app):
    admin = client(app)
    record = case(admin)
    found = admin('GET', f'/api/case/{record}/mentionable?q=')[1]
    by_name = {item['username']: item for item in found['items']}
    assert by_name['editor']['can_read'] is True and by_name['viewer']['can_read'] is False
    # Never yourself; names that start with the typed text come first.
    assert 'admin' not in by_name
    assert [item['username'] for item in admin('GET', f'/api/case/{record}/mentionable?q=edi')[1]['items']] == ['editor']
    assert [item['username'] for item in admin('GET', f'/api/case/{record}/mentionable?q=v')[1]['items']][0] == 'viewer'
    # Someone who cannot post on the record cannot list people for it.
    assert client(app, 'viewer')('GET', f'/api/case/{record}/mentionable?q=')[0] in (403, 404)
    # A person added later is offered at once.
    assert admin('POST', '/api/auth/users', {'username': 'vera', 'password': PASSWORD, 'role': 'editor'})[0] == 201
    vera = next(user['id'] for user in admin('GET', '/api/auth/users')[1]['items'] if user['username'] == 'vera')
    assert [(item['id'], item['can_read']) for item in admin('GET', f'/api/case/{record}/mentionable?q=ver')[1]['items']] == [(vera, True)]


def test_a_note_stores_html_and_mentions_fill_the_inbox(app):
    admin, editor = client(app), client(app, 'editor')
    record = case(admin)
    entry = note(admin, record, f'<p>Please check, {mention(EDITOR_ID, "Ed")} and {mention(ADMIN_ID, "me")}<script>x()</script></p>')
    assert entry['data']['html'] == f'<p>Please check, {mention(EDITOR_ID, "Ed")} and {mention(ADMIN_ID, "me")}</p>'
    assert entry['data']['text'] == 'Please check, @Ed and @me'
    # The author is never told about their own mention.
    assert admin('GET', '/api/_inbox/count')[1] == {'unread': 0}
    status, inbox, _ = editor('GET', '/api/_inbox')
    assert status == 200 and inbox['unread'] == 1
    [item] = inbox['items']
    assert item['kind'] == 'mention' and item['actor'] == 'System Administrator' and item['read'] is False
    assert item['record']['title'] == 'Leak in unit 4' and item['text'] == 'System Administrator mentioned you on Case Leak in unit 4'
    # The activity names mentioned people with their current username.
    assert admin('GET', f'/api/case/{record}/activity')[1]['users'][str(EDITOR_ID)] == 'editor'
    assert editor('POST', '/api/_inbox/read', {'ids': [item['id']]})[:2] == (200, {'unread': 0})


def test_someone_who_cannot_open_the_record_learns_nothing_about_it(app):
    admin, viewer = client(app), client(app, 'viewer')
    record = case(admin, 'Confidential merger')
    note(admin, record, f'<p>{mention(VIEWER_ID, "Vi")} the price is 5m</p>')
    inbox = viewer('GET', '/api/_inbox')[1]
    [item] = inbox['items']
    assert item['record'] is None and item['text'] == "System Administrator mentioned you on a record you can't open"
    flat = repr(inbox)
    assert 'Confidential' not in flat and 'price' not in flat and str(record) not in flat


def test_inbox_rows_are_each_persons_own(app):
    admin, editor, viewer = client(app), client(app, 'editor'), client(app, 'viewer')
    note(admin, case(admin), f'<p>{mention(EDITOR_ID, "Ed")}</p>')
    item = editor('GET', '/api/_inbox')[1]['items'][0]
    assert viewer('GET', '/api/_inbox')[1]['items'] == []
    # Marking another person's row does nothing.
    viewer('POST', '/api/_inbox/read', {'ids': [item['id']]})
    assert editor('GET', '/api/_inbox/count')[1] == {'unread': 1}
    assert editor('POST', '/api/_inbox/read', {'all': True})[1] == {'unread': 0}


def test_inactive_and_unknown_users_are_not_notified(app):
    admin = client(app)
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_users SET active=0 WHERE id=?', (EDITOR_ID,))
    note(admin, case(admin), f'<p>{mention(EDITOR_ID, "Ed")} {mention(999, "Ghost")}</p>')
    with app.database.transaction() as tx:
        assert tx.connection.execute('SELECT count(*) FROM evlet_inbox').fetchone()[0] == 0


def test_preferences_decide_the_inbox_and_email(app, monkeypatch):
    admin, editor = client(app), client(app, 'editor')
    sent = []
    monkeypatch.setattr(app.business.connectors, 'accounts', lambda kind='smtp': [{'id': 'smtp:main'}])
    monkeypatch.setattr(app.business.connectors, 'send_mail', lambda to, subject, text, **options: sent.append((to, subject, text)))
    with app.database.transaction() as tx:
        tx.connection.execute("INSERT INTO evlet_user_profile(user_id, email) VALUES (?, 'ed@example.test') "
                              "ON CONFLICT(user_id) DO UPDATE SET email=excluded.email", (EDITOR_ID,))
    record = case(admin, 'Roof repair')
    note(admin, record, f'<p>{mention(EDITOR_ID, "Ed")} secret detail</p>')
    [(to, subject, text)] = sent
    assert to == 'ed@example.test' and subject == 'System Administrator mentioned you on Case Roof repair'
    assert 'secret detail' not in text
    # In Evlet off, email on: no inbox row, still an email.
    assert editor('PATCH', '/api/_settings/me/prefs', {'notify.mention': [False, True]})[0] == 200
    note(admin, record, f'<p>{mention(EDITOR_ID, "Ed")} again</p>')
    assert len(sent) == 2 and editor('GET', '/api/_inbox')[1]['total'] == 1
    # Both off: nothing at all.
    assert editor('PATCH', '/api/_settings/me/prefs', {'notify.mention': [False, False]})[0] == 200
    note(admin, record, f'<p>{mention(EDITOR_ID, "Ed")} third</p>')
    assert len(sent) == 2 and editor('GET', '/api/_inbox')[1]['total'] == 1


def test_no_email_without_an_outgoing_account(app):
    admin = client(app)
    note(admin, case(admin), f'<p>{mention(EDITOR_ID, "Ed")}</p>')
    with app.database.transaction() as tx:
        assert tx.connection.execute('SELECT email FROM evlet_inbox').fetchone()[0] in ('no_email', 'no_account')


def test_the_inbox_change_reaches_only_its_person(app):
    store = EventStore(app.database)
    store.initialize()
    with app.database.transaction() as tx:
        store.publish_user(tx, '_inbox', EDITOR_ID)
    editor, viewer = User(EDITOR_ID, 'editor', 'editor'), User(VIEWER_ID, 'viewer', 'viewer')
    assert {'type': 'inbox.changed'} in store.page(editor, app.business.policy, after='0')['items']
    assert store.page(viewer, app.business.policy, after='0')['items'] == []

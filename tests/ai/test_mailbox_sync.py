"""Personal mailboxes with app passwords: the workspace switch, the sync job, matching as the person, privacy, sending and limits."""

import json
import logging
import socketserver
import time

import pytest

from evlet import Application, Database, Email, LocalAuth, Mail, Model, Registry, Rule, Text
from evlet import connectors
from evlet import mailboxes as module
from evlet import secrets as vault
from evlet.auth import AccessError
from support import client, http
from support_ai import (APP_PASSWORD, ORIGIN, closed_port, drain, entries, links, mailbox_id, message, page_of, person, serve, silent,
                        stored, switch)


def body(imap, smtp, address='editor@acme.test', password=APP_PASSWORD, **extra):
    return {'address': address, 'imap_host': '127.0.0.1', 'imap_port': imap.port, 'smtp_host': '127.0.0.1', 'smtp_port': smtp.port,
            'password': password, **extra}


def point_imap_at(app, port):
    with app.database.transaction() as tx:
        settings = json.loads(tx.connection.execute('SELECT settings FROM evlet_mailboxes').fetchone()[0])
        settings['imap']['port'] = port
        tx.connection.execute('UPDATE evlet_mailboxes SET settings=?', (json.dumps(settings),))


@pytest.fixture
def connected(mailbox, mail):
    """The editor's mailbox connected with an app password, its first sync done."""
    imap, smtp, _ = mail
    switch(mailbox, True)
    assert client(mailbox, 'editor')('POST', '/api/_settings/me/mailbox', body(imap, smtp))[0] == 200
    drain(mailbox)
    return mailbox


def test_off_by_default_and_refused_until_an_admin_turns_it_on(mailbox, mail):
    imap, smtp, _ = mail
    editor = client(mailbox, 'editor')
    assert editor('GET', '/api/_settings/me/mailbox')[1] == {'allowed': False, 'providers': {'microsoft': False, 'google': False}, 'shared': None, 'mailbox': None}
    assert editor('POST', '/api/_settings/me/mailbox', body(imap, smtp))[:2] == (403, {'error': module.OFF})
    assert editor('POST', '/api/_settings/me/mailbox/oauth', {'provider': 'google'})[:2] == (403, {'error': module.OFF})
    assert editor('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': 'mail.personal', 'value': True}]})[0] == 404
    status, payload, _ = client(mailbox)('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': 'mail.personal', 'value': 'yes'}]})
    assert status == 422 and payload['fields'] == {'changes.0': 'Use on or off.'}
    switch(mailbox, True)
    assert editor('GET', '/api/_settings/me/mailbox')[1]['allowed'] is True
    assert editor('POST', '/api/_settings/me/mailbox', body(imap, smtp))[0] == 200
    switch(mailbox, False)
    # Off again: nothing is read and syncing is refused; the person can still disconnect.
    imap.mail.append(message(1, 'buyer@acme.test', 'While off'))
    drain(mailbox)
    assert links(mailbox) == [] and imap.bodies == []
    assert editor('POST', '/api/_settings/me/mailbox/sync')[0] == 403
    assert editor('DELETE', '/api/_settings/me/mailbox')[1]['mailbox'] is None
    with mailbox.database._connection() as connection:
        audit = [tuple(row) for row in connection.execute("SELECT target, detail FROM evlet_audit WHERE area='Email' ORDER BY id")]
    assert audit == [('mail.personal', 'Changed'), ('editor · own mailbox', 'Connected (Other mailbox)'),
                     ('mail.personal', 'Reset to the file value'), ('editor · own mailbox', 'Disconnected; saved sign-in deleted')]


def test_sync_links_only_matching_messages_as_the_person_and_keeps_nothing_else(mailbox, mail):
    imap, smtp, _ = mail
    switch(mailbox, True)
    editor = client(mailbox, 'editor')
    status, payload, _ = editor('POST', '/api/_settings/me/mailbox', body(imap, smtp, password='wrong'))
    assert status == 422 and payload['fields'] == {'password': 'The server rejected the username or password.'}
    imap.mail += [message(1, 'Buyer <buyer@acme.test>', 'Order question', body='Can you ship on Monday?'),
                  message(2, 'mina@acme.test', 'From my contact'),
                  message(3, 'omar@acme.test', "Private: someone else's contact"),
                  message(4, 'lina@lead.test', 'Lead asks'),
                  message(5, 'sales@parts.test', 'Supplier offer'),
                  message(6, 'stranger@nowhere.test', 'Secret: not for Evlet', body='Do not copy this')]
    page = editor('POST', '/api/_settings/me/mailbox', body(imap, smtp))[1]
    assert page['mailbox'] | {'connected_at': 0} == {
        'provider': 'imap', 'title': 'Other mailbox', 'address': 'editor@acme.test', 'status': 'connected', 'error': None, 'connected_at': 0,
        'synced_at': None, 'send_from': 'mine', 'link_replies': True, 'only_crm': True}
    drain(mailbox)
    found = {(model, record_id): data for model, record_id, data in links(mailbox)}
    records = mailbox.records
    assert set(found) == {('customer', records['customer']), ('contact', records['mine']), ('lead', records['lead'])}
    assert found['customer', records['customer']] == {'text': 'Can you ship on Monday?', 'subject': 'Order question', 'party': 'buyer@acme.test', 'direction': 'in'}
    # Only matching messages were opened; nothing of the others is stored.
    assert sorted(imap.bodies) == [1, 2, 4]
    text = stored(mailbox)
    for leaked in ('stranger', 'Secret: not for Evlet', 'Do not copy', 'omar@acme.test', 'Supplier offer', APP_PASSWORD):
        assert leaked not in text
    assert editor('GET', '/api/_settings/me/mailbox')[1]['mailbox']['synced_at'] is not None
    # Linked messages follow the record's permissions; the mailbox owner is the entry's actor.
    viewer, admin = client(mailbox, 'viewer'), client(mailbox)
    assert entries(editor, 'contact', records['mine'])[1]['items'][0]['data']['subject'] == 'From my contact'
    assert entries(viewer, 'contact', records['mine'])[0] == 404
    assert entries(admin, 'contact', records['mine'])[1]['total'] == 1
    shown = entries(viewer, 'customer', records['customer'])[1]
    assert shown['users'][str(shown['items'][0]['actor'])] == 'editor' and shown['items'][0]['data']['source'] == 'mailbox'
    assert 'field' not in shown['items'][0]['data']
    assert editor('GET', f"/api/customer/{records['customer']}/messages")[0] in (404, 405)
    # Admins can't read a personal mailbox.
    assert admin('GET', '/api/_settings/me/mailbox')[1]['mailbox'] is None
    everything = json.dumps([admin('GET', path)[1] for path in ('/api/_controls/state', '/api/_controls/connectors', '/api/_controls/overrides')])
    assert 'editor@acme.test' not in everything and APP_PASSWORD not in everything
    assert admin('GET', '/api/_controls/mailboxes')[0] == 404
    # Reading the same messages again (a lost cursor, a new UIDVALIDITY) links nothing twice.
    with mailbox.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_mailboxes SET cursor=NULL')
    imap.validity = 8
    assert editor('POST', '/api/_settings/me/mailbox/sync')[1]['queued'] is True
    drain(mailbox)
    assert len(links(mailbox)) == 3
    # With only_crm off, addresses on any opted-in model the person can read match too.
    assert editor('PATCH', '/api/_settings/me/mailbox', {'only_crm': False})[1]['mailbox']['only_crm'] is False
    imap.mail += [message(7, 'sales@parts.test', 'Second offer'), message(8, 'stranger@nowhere.test', 'Still not'),
                  message(9, 'hello@partner.test', 'Not opted in')]
    mailbox.business.mailboxes.run_job(None, {})
    assert [(model, data['subject']) for model, _, data in links(mailbox)[3:]] == [('supplier', 'Second offer')]
    assert editor('PATCH', '/api/_settings/me/mailbox', {'only_crm': 'no'})[0] == 422


def test_field_permissions_apply_as_the_person(mailbox, mail):
    imap, smtp, _ = mail
    switch(mailbox, True)
    imap.mail += [message(1, 'lina@lead.test', 'Lead writes', to='viewer@acme.test'), message(2, 'buyer@acme.test', 'Customer writes', to='viewer@acme.test')]
    assert client(mailbox, 'viewer')('POST', '/api/_settings/me/mailbox', body(imap, smtp, address='viewer@acme.test'))[0] == 200
    drain(mailbox)
    # The viewer can't read Lead.email, so the lead's address doesn't match for them.
    assert [model for model, _, _ in links(mailbox)] == ['customer']


def test_a_hidden_email_field_is_not_shown_as_the_party(mailbox, mail):
    imap, smtp, _ = mail
    switch(mailbox, True)
    imap.mail.append(message(1, 'lina@lead.test', 'Lead mail'))
    client(mailbox, 'editor')('POST', '/api/_settings/me/mailbox', body(imap, smtp))
    drain(mailbox)
    assert entries(client(mailbox, 'editor'), 'lead', mailbox.records['lead'])[1]['items'][0]['data']['party'] == 'lina@lead.test'
    item = entries(client(mailbox, 'viewer'), 'lead', mailbox.records['lead'])[1]['items'][0]
    assert item['data']['party'] is None and item['data']['subject'] == 'Lead mail' and item['partial']


def test_batches_are_bounded_and_link_replies_off_reads_nothing(mailbox, mail, monkeypatch):
    imap, smtp, _ = mail
    monkeypatch.setattr(module, 'BATCH', 2)
    switch(mailbox, True)
    imap.mail += [message(uid, 'buyer@acme.test', f'Message {uid}') for uid in range(1, 6)]
    editor = client(mailbox, 'editor')
    editor('POST', '/api/_settings/me/mailbox', body(imap, smtp))
    assert mailbox.business.jobs.run_one() and len(links(mailbox)) == 2
    with mailbox.database._connection() as connection:
        queued = [row[0] for row in connection.execute("SELECT dedupe FROM evlet_jobs WHERE state='queued'")]
    assert queued == [f'mail:{mailbox_id(mailbox)}:7:2']
    drain(mailbox)
    assert len(links(mailbox)) == 5
    editor('PATCH', '/api/_settings/me/mailbox', {'link_replies': False})
    imap.mail.append(message(6, 'buyer@acme.test', 'Not read'))
    imap.log.clear()
    editor('POST', '/api/_settings/me/mailbox/sync')
    drain(mailbox)
    assert len(links(mailbox)) == 5 and imap.log == []


def test_disconnect_deletes_the_sign_in_and_stops_sync(mailbox, mail):
    imap, smtp, _ = mail
    switch(mailbox, True)
    editor = client(mailbox, 'editor')
    editor('POST', '/api/_settings/me/mailbox', body(imap, smtp))
    saved = mailbox_id(mailbox)
    assert editor('DELETE', '/api/_settings/me/mailbox')[1]['mailbox'] is None
    imap.mail.append(message(1, 'buyer@acme.test', 'After disconnect'))
    imap.log.clear()
    # The sync queued on connect finds no mailbox.
    drain(mailbox)
    assert mailbox.business.mailboxes.sync(saved) == 0
    assert imap.log == [] and links(mailbox) == []
    with mailbox.database._connection() as connection:
        assert connection.execute('SELECT count(*) FROM evlet_mailboxes').fetchone()[0] == 0
    assert editor('DELETE', '/api/_settings/me/mailbox')[0] == 404


def test_sync_now_is_one_job_a_minute_and_throttled(mailbox, mail):
    imap, smtp, _ = mail
    switch(mailbox, True)
    editor = client(mailbox, 'editor')
    editor('POST', '/api/_settings/me/mailbox', body(imap, smtp))
    for _ in range(3):
        editor('POST', '/api/_settings/me/mailbox/sync')
    with mailbox.database._connection() as connection:
        assert connection.execute("SELECT count(*) FROM evlet_jobs WHERE dedupe LIKE 'mail:%:now:%'").fetchone()[0] == 1
    assert 429 in [editor('POST', '/api/_settings/me/mailbox/sync')[0] for _ in range(10)]


def test_sending_as_the_person_or_the_shared_account_and_replies_link_to_the_record(mailbox, mail):
    imap, smtp, _ = mail
    switch(mailbox, True)
    shared = {'settings': {'address': 'noreply@acme.test', 'host': '127.0.0.1', 'port': smtp.port, 'security': 'none', 'username': 'editor@acme.test'},
              'secrets': {'password': APP_PASSWORD}}
    assert client(mailbox)('PUT', '/api/_controls/connectors/smtp:notifications', shared)[0] == 200
    editor = client(mailbox, 'editor')
    editor('POST', '/api/_settings/me/mailbox', body(imap, smtp))
    mailboxes, deal = mailbox.business.mailboxes, mailbox.models['Deal']
    sent = mailboxes.send_mail(person(mailbox), 'buyer@acme.test', 'Your quote', 'Here it is.', record=(deal, mailbox.records['deal']))
    assert 'From: editor@acme.test' in smtp.messages[-1][1]
    assert links(mailbox) == [('deal', mailbox.records['deal'], {'text': 'Here it is.', 'subject': 'Your quote', 'party': 'buyer@acme.test', 'direction': 'out'})]
    editor('PATCH', '/api/_settings/me/mailbox', {'send_from': 'shared'})
    mailboxes.send_mail(person(mailbox), 'buyer@acme.test', 'From the shared account', 'Hi.')
    assert 'From: noreply@acme.test' in smtp.messages[-1][1]
    imap.mail.append(message(1, 'buyer@acme.test', 'Re: Your quote', reply_to=sent))
    drain(mailbox)
    assert sorted((model, data['subject']) for model, _, data in links(mailbox)) == [
        ('customer', 'Re: Your quote'), ('deal', 'Re: Your quote'), ('deal', 'Your quote')]
    # Linking to a record needs update on it.
    with pytest.raises(AccessError):
        mailboxes.send_mail(person(mailbox, 'viewer'), 'buyer@acme.test', 'Hi', 'x', record=(mailbox.models['Contact'], mailbox.records['mine']))
    with pytest.raises(AccessError):
        mailboxes.send_mail(person(mailbox), 'a@b.test', 'Hi', 'x', record=(mailbox.models['Supplier'], mailbox.records['supplier']))


def test_replies_link_to_the_record_they_answer_and_reused_ids_keep_both(connected, mail):
    imap = mail[0]
    app = connected
    sent = app.business.mailboxes.send_mail(person(app), 'new.person@nowhere.test', 'Quote', 'Here.', record=(app.models['Deal'], app.records['deal']))
    imap.mail.append(message(1, 'new.person@nowhere.test', 'Re: Quote', reply_to=sent))
    # A message someone else linked to another record doesn't pull this one there.
    with app.database.transaction() as tx:
        module.link_message(app.business, tx, person(app, 'admin'), app.models['Supplier'], app.records['supplier'], module.key_of('<admin@acme.test>'),
                            {'text': 'x', 'subject': 'x', 'party': 'x', 'direction': 'out'})
    imap.mail.append(message(2, 'buyer@acme.test', 'Hi', reply_to='<admin@acme.test>'))
    first, second = message(3, 'buyer@acme.test', 'First'), message(4, 'buyer@acme.test', 'Second, same id')
    imap.mail += [first, (4, second[1].replace(b'<m4@mail.test>', b'<m3@mail.test>'))]
    client(app, 'editor')('POST', '/api/_settings/me/mailbox/sync')
    drain(app)
    subjects = sorted((model, data['subject']) for model, _, data in links(app) if model != 'supplier')
    assert subjects == [('customer', 'First'), ('customer', 'Hi'), ('customer', 'Second, same id'), ('deal', 'Quote'), ('deal', 'Re: Quote')]


def test_a_message_is_kept_once_per_record_and_threads_through_the_index(mailbox, mail):
    imap, smtp, _ = mail
    switch(mailbox, True)
    imap.mail.append(message(1, 'buyer@acme.test', 'First'))
    client(mailbox, 'editor')('POST', '/api/_settings/me/mailbox', body(imap, smtp))
    drain(mailbox)
    with mailbox.database._connection() as connection:
        index = [dict(row) for row in connection.execute('SELECT * FROM evlet_mail_links')]
        entry = connection.execute("SELECT id FROM evlet_activity WHERE kind='message'").fetchone()[0]
    assert len(index) == 1 and set(index[0]) == {'model', 'record_id', 'message_key', 'entry_id'} and index[0]['entry_id'] == entry
    (_, _, data), = links(mailbox)
    customer, record = mailbox.models['Customer'], mailbox.records['customer']
    with mailbox.database.transaction() as tx:
        # The same message again is not stored twice; another message reusing its Message-ID is.
        assert module.link_message(mailbox.business, tx, person(mailbox), customer, record, index[0]['message_key'], data, 'email') is None
        assert module.link_message(mailbox.business, tx, person(mailbox), customer, record, index[0]['message_key'], {**data, 'text': 'Other'}, 'email')
    assert [item['text'] for _, _, item in links(mailbox)] == [data['text'], 'Other']


def test_matching_splits_long_address_lists(mailbox):
    wanted = {f'person{index}@example.test' for index in range(40_000)} | {'buyer@acme.test'}
    found = mailbox.business.mailboxes.match(person(mailbox), wanted, True)
    assert found == {'buyer@acme.test': [(mailbox.models['Customer'], mailbox.records['customer'], 'email')]}


def test_keys_and_assistants_cannot_use_the_mailbox_routes_and_activity_follows_key_scope(connected, mail):
    app = connected
    mail[0].mail.append(message(1, 'buyer@acme.test', 'Hello'))
    client(app, 'editor')('POST', '/api/_settings/me/mailbox/sync')
    drain(app)
    admin = client(app)

    def bearer(models):
        token = admin('POST', '/api/_controls/keys', {'name': f'Key {models}', 'user': 'editor', 'scope': {'access': 'write', 'models': models}})[1]['token']
        return {b'authorization': f'Bearer {token}'.encode(), b'x-evlet-request': b''}
    assert http(app, 'GET', '/api/_settings/me/mailbox', headers=bearer(None))[0] == 403
    assert http(app, 'GET', '/api/_settings/me/mailbox')[0] == 401
    path = f"/api/customer/{app.records['customer']}/activity?kind=message"
    assert http(app, 'GET', path, headers=bearer(['Deal']))[0] in (403, 404)
    assert http(app, 'GET', path, headers=bearer(None))[1]['total'] == 1


# ---------- addresses and limits ----------

def test_personal_servers_follow_the_connector_address_rules(mailbox, mail):
    imap, smtp, _ = mail
    switch(mailbox, True)
    editor = client(mailbox, 'editor')
    for host in ('169.254.169.254', '100.100.100.200', '0.0.0.0'):
        status, payload, _ = editor('POST', '/api/_settings/me/mailbox', body(imap, smtp, imap_host=host, imap_port=993))
        assert status == 422 and payload['fields'] == {'imap_host': connectors.NOT_ALLOWED}, host
    status, payload, _ = editor('POST', '/api/_settings/me/mailbox', body(imap, smtp, imap_host='mail.example.test', imap_security='none'))
    assert status == 422 and 'must be on this machine' in payload['fields']['imap_security']
    status, payload, _ = editor('POST', '/api/_settings/me/mailbox', body(imap, smtp, imap_host='mail.example.test', imap_port=2525))
    assert status == 422 and payload['fields']['imap_port'] == 'Use port 143 or 993.'


def test_personal_mailboxes_reach_only_encrypted_public_servers(mailbox, mail, monkeypatch):
    imap, smtp, _ = mail
    monkeypatch.setattr(module, 'PUBLIC_SERVERS_ONLY', True)
    switch(mailbox, True)
    editor = client(mailbox, 'editor')
    for host in ('10.0.0.5', '192.168.1.1', '172.16.0.9', '100.64.0.1', 'fc00::1'):
        status, payload, _ = editor('POST', '/api/_settings/me/mailbox', body(imap, smtp, imap_host=host, imap_port=993, smtp_host=host, smtp_port=587))
        assert status == 422 and payload['fields'] == {'imap_host': connectors.PUBLIC_ONLY}, host
    assert 'ask an admin' in connectors.PUBLIC_ONLY
    status, payload, _ = editor('POST', '/api/_settings/me/mailbox', body(imap, smtp))
    assert status == 422 and payload['fields'] == {'imap_host': connectors.PUBLIC_ONLY, 'smtp_host': connectors.PUBLIC_ONLY}
    # The port list and encryption apply whatever the security choice.
    public = {'imap_host': '93.184.216.34', 'smtp_host': '93.184.216.34', 'smtp_port': 587}
    status, payload, _ = editor('POST', '/api/_settings/me/mailbox', body(imap, smtp, **public, imap_port=993, imap_security='none'))
    assert status == 422 and 'encrypted' in payload['fields']['imap_security']
    status, payload, _ = editor('POST', '/api/_settings/me/mailbox', body(imap, smtp, **public, imap_port=2525))
    assert status == 422 and payload['fields']['imap_port'] == 'Use port 143 or 993.'
    assert imap.log == [] and smtp.messages == []


def test_a_saved_mailbox_is_checked_again_on_each_connection(connected, mail, monkeypatch):
    imap, smtp, _ = mail
    monkeypatch.setattr(module, 'PUBLIC_SERVERS_ONLY', True)
    imap.log.clear()
    imap.mail.append(message(1, 'buyer@acme.test', 'Never read'))
    client(connected, 'editor')('POST', '/api/_settings/me/mailbox/sync')
    drain(connected)
    state = page_of(connected)
    assert state['status'] == 'error' and state['error'] == connectors.PUBLIC_ONLY
    assert imap.log == [] and links(connected) == []
    with pytest.raises(connectors.ConnectionFailed, match='public mail server'):
        connected.business.mailboxes.send_mail(person(connected), 'buyer@acme.test', 'Hello', 'Hi')
    assert smtp.messages == []


def test_a_silent_mail_server_times_out(mailbox, mail, monkeypatch):
    imap, smtp, _ = mail
    monkeypatch.setattr(connectors, 'TIMEOUT', 0.2)
    switch(mailbox, True)
    quiet = silent()
    try:
        started = time.monotonic()
        status, payload, _ = client(mailbox, 'editor')('POST', '/api/_settings/me/mailbox', body(imap, smtp, imap_port=quiet.getsockname()[1]))
        assert time.monotonic() - started < 2
        assert status == 422 and payload['fields'] == {'imap_host': connectors.UNREACHABLE}
    finally:
        quiet.close()


def test_unreadable_messages_are_skipped_and_nothing_reaches_the_logs(mailbox, mail, caplog, monkeypatch):
    imap, smtp, _ = mail
    caplog.set_level(logging.DEBUG)
    switch(mailbox, True)
    poison = (b'From: x@stranger.test ' + b'(' * 5000 + b')' * 5000 + b'\r\nTo: editor@acme.test\r\nSubject: Stranger poison\r\n'
              b'Message-ID: <p1@x.test>\r\n\r\nbody\r\n')
    deep = b''.join(b'Content-Type: multipart/mixed; boundary="b%d"\r\n\r\n--b%d\r\n' % (i, i) for i in range(3000)) + b'Content-Type: text/plain\r\n\r\nhi\r\n'
    nested = b'From: buyer@acme.test\r\nTo: editor@acme.test\r\nSubject: Deep parts\r\nMessage-ID: <p2@x.test>\r\nMIME-Version: 1.0\r\n' + deep
    imap.mail += [(1, poison), (2, nested), message(3, 'buyer@acme.test', 'Legit after poison')]
    client(mailbox, 'editor')('POST', '/api/_settings/me/mailbox', body(imap, smtp))
    drain(mailbox)
    mailbox.business.mailboxes.run_job(None, {})
    assert sorted(data['subject'] for _, _, data in links(mailbox)) == ['Deep parts', 'Legit after poison']
    assert page_of(mailbox)['status'] == 'connected'
    # A run that fails is recorded on the mailbox, never raised, and logged by type only.
    imap.mail.append(message(4, 'buyer@acme.test', 'Another'))
    monkeypatch.setattr(module.Mailboxes, 'match', lambda *args: (_ for _ in ()).throw(ValueError('buyer@acme.test Secret subject')))
    assert mailbox.business.mailboxes.sync(mailbox_id(mailbox)) == 0
    assert (page_of(mailbox)['status'], page_of(mailbox)['error']) == ('error', module.FAILED)
    for leaked in ('stranger', 'Stranger poison', 'Secret subject', 'buyer@acme.test', 'Legit'):
        assert leaked not in caplog.text
    assert 'Mailbox' in caplog.text and 'ValueError' in caplog.text


def test_a_message_larger_than_the_limit_is_cut_off(connected, mail, monkeypatch):
    monkeypatch.setattr(connectors._Limits, 'LITERAL', 10_000)
    mail[0].mail.append(message(1, 'buyer@acme.test', 'Huge', body='A' * 50_000))
    assert connected.business.mailboxes.sync(mailbox_id(connected)) == 0 and page_of(connected)['status'] == 'error'


class Drip(socketserver.StreamRequestHandler):
    """Greets, then sends one byte every 20 ms for ever."""

    def handle(self):
        self.wfile.write(b'* OK [CAPABILITY IMAP4rev1] fake\r\n')
        self.rfile.readline()
        for byte in b'* CAPABILITY IMAP4rev1 ' + b'X' * 500:
            time.sleep(0.02)
            try:
                self.wfile.write(bytes([byte]))
            except OSError:
                return


def test_a_server_that_answers_too_slowly_is_cut_off_at_the_run_limit(connected, monkeypatch):
    monkeypatch.setattr(module, 'RUN_SECONDS', 0.3)
    monkeypatch.setattr(connectors, 'TIMEOUT', 0.1)
    drip = serve(Drip)
    try:
        point_imap_at(connected, drip.port)
        started = time.monotonic()
        assert connected.business.mailboxes.sync(mailbox_id(connected)) == 0
        assert time.monotonic() - started < 2 and page_of(connected)['status'] == 'error'
    finally:
        drip.stop()


class HangUp(socketserver.StreamRequestHandler):
    """Closes the connection when asked to sign in."""

    def handle(self):
        self.wfile.write(b'* OK [CAPABILITY IMAP4rev1 AUTH=PLAIN] fake\r\n')
        while line := self.rfile.readline():
            tag, command = line.split(b' ', 2)[:2]
            if command.upper().startswith(b'LOGIN'):
                return
            self.wfile.write(b'* CAPABILITY IMAP4rev1 AUTH=PLAIN\r\n' + tag + b' OK done\r\n')


def test_a_connection_dropped_during_sign_in_keeps_the_saved_sign_in(connected):
    server = serve(HangUp)
    try:
        point_imap_at(connected, server.port)
        assert connected.business.mailboxes.sync(mailbox_id(connected)) == 0
        assert page_of(connected)['status'] == 'error'
        with connected.database._connection() as connection:
            assert connection.execute('SELECT secrets FROM evlet_mailboxes').fetchone()[0] is not None
    finally:
        server.stop()


def test_send_only_and_failing_mailboxes_do_not_hold_up_the_others(connected, mail):
    port = closed_port()
    with connected.database.transaction() as tx:
        base = json.loads(tx.connection.execute('SELECT settings FROM evlet_mailboxes').fetchone()[0])
        for index in range(50):
            owner = tx.connection.execute("INSERT INTO evlet_users(username,password,role) VALUES (?, 'x', 'viewer')", (f'u{index}',)).lastrowid
            sending_only = index < 25
            settings = {**base, 'link_replies': not sending_only, 'imap': {**base['imap'], 'port': port}}
            sealed = module.seal(connected.business, tx.connection, {'password': 'x'}, connectors.mailbox_context(owner))
            tx.connection.execute("INSERT INTO evlet_mailboxes(user_id,provider,address,settings,secrets,status,linking,created_at) "
                                  "VALUES (?,'imap',?,?,?,'connected',?,0)", (owner, f'u{index}@x.test', json.dumps(settings), sealed, int(not sending_only)))
    mail[0].mail.append(message(1, 'buyer@acme.test', 'Should sync'))
    for _ in range(2):
        connected.business.mailboxes.run_job(None, {})
    assert [data['subject'] for _, _, data in links(connected)] == ['Should sync']


def test_secret_rotation_covers_mailboxes(connected, mail, tmp_path, monkeypatch):
    monkeypatch.delenv('EVLET_SECRET_KEY')
    key = vault.SecretKey(tmp_path / 'secret.key')
    key.write([b'k' * 32], new=True)
    done, failed = vault.rotate(tmp_path / 'mail.sqlite3', key)
    # One key seals everything on the instance: the mailbox and the admin's two-step secrets.
    assert failed == [] and done >= 1
    connected.business.connectors.key = key
    mail[0].mail.append(message(1, 'buyer@acme.test', 'After rotation'))
    client(connected, 'editor')('POST', '/api/_settings/me/mailbox/sync')
    drain(connected)
    assert len(links(connected)) == 1


# ---------- declarations ----------

def test_mail_declarations_are_checked(tmp_path):
    with pytest.raises(ValueError, match='kind'):
        Mail(match=('email',), kind='vendor')

    class Wrong(Model):
        permissions = {'admin': Rule(('read',))}
        title = Text(default='')

        class Meta:
            mail = Mail(match=('title',), kind='customer')

    class WithoutActivity(Model):
        permissions = {'admin': Rule(('read',))}
        email = Email()

        class Meta:
            mail = Mail(match=('email',), kind='contact')
    for model, error in ((Wrong, 'stored Email fields'), (WithoutActivity, r'Add Meta.activity = Activity\(\)')):
        database = Database(tmp_path / f'{model.__name__}.sqlite3', Registry(model))
        with pytest.raises(ValueError, match=error):
            Application(database, auth=LocalAuth(database, origins=(ORIGIN,), secure_cookies=False))

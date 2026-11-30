"""Personal settings: profile, preferences and theme, password and sessions, photo, email, and the portal subset."""

import base64
import json
import re

from evlet import LocalAuth, LocalFileStorage
from evlet.settings import NO_EMAIL
from examples.playground.app import build_app
from examples.playground.migrate import configured_database
from support import PASSWORD, client, http
from support_access import cookie_of, deny_model, insert_user, save, session_client

PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01' + b'\x00' * 48
PORTAL = {b'host': b'portal.localhost:8000'}


def test_profile_and_preferences_save_and_the_last_page_is_remembered(secured):
    c = client(secured, 'editor')
    me = c('GET', '/api/_settings/me')[1]
    assert me['pages'] == ['profile', 'appearance', 'security', 'notifications', 'email', 'ai', 'keys'] and not me['portal'] and not me['controls']
    assert me['prefs'] == {'theme': 'system', 'density': 'comfortable', 'text': 'default', 'start': '', 'counts': False, 'lang': 'en',
                           'tz': 'Asia/Dubai', 'date': 'dd-MM-yyyy', 'num': '1,234.56', 'week': 'mon', 'enter_next': False, 'keep_unsaved': True}
    profile = {'full_name': 'Sara Khan', 'short_name': 'Sara', 'title': 'Sales', 'phone': '+971 50 123 4567', 'signature': 'Sara\nAcme'}
    assert c('PATCH', '/api/_settings/me/profile', profile)[0] == 200
    status, payload, _ = c('PATCH', '/api/_settings/me/profile', {'short_name': '  ', 'phone': 'call me'})
    assert status == 422 and payload['fields'] == {'short_name': "This can't be empty.", 'phone': 'Use digits, spaces, +, - and brackets only.'}
    changes = {'density': 'compact', 'text': 'large', 'start': 'project', 'counts': True, 'enter_next': True, 'lang': 'ar', 'tz': 'Asia/Kolkata',
               'date': 'd MMM yyyy', 'num': '1.234,56', 'week': 'sun', 'notify.assigned': [False, True], 'notify.new_device': [False, False],
               'quiet': {'on': True, 'from': '21:00', 'to': '08:00'}, 'last_page': 'notifications'}
    assert c('PATCH', '/api/_settings/me/prefs', changes)[0] == 200
    status, payload, _ = c('PATCH', '/api/_settings/me/prefs', {'theme': 'sepia', 'enter_next': 'yes', 'tz': 'Mars/Base', 'date': 'yy',
                                                               'last_page': 'billing', 'other': 1})
    assert status == 422 and payload['fields'] == {'theme': 'Choose one of the options.', 'enter_next': 'Use true or false.',
                                                   'tz': 'Choose a time zone.', 'date': 'Choose one of the options.',
                                                   'last_page': 'Choose a settings page.', 'other': 'Choose a known preference.'}
    me = c('GET', '/api/_settings/me')[1]
    assert me['profile'] | {'photo': None} == {**profile, 'email': '', 'photo': None}
    assert me['prefs']['date'] == 'd MMM yyyy' and me['prefs']['lang'] == 'ar' and me['last_page'] == 'notifications'
    channels = {item['key']: item['channels'] for group in me['notifications']['events'] for item in group['items']}
    # Security emails cannot be turned off.
    assert channels['assigned'] == [False, True] and channels['new_device'] == [False, True]
    assert me['notifications']['quiet'] == {'on': True, 'from': '21:00', 'to': '08:00'}
    status, _, headers = c('GET', '/settings')
    assert status == 302 and headers[b'location'] == b'/settings/notifications'
    assert c('GET', '/settings/appearance')[0] == 200 and c('GET', '/settings/billing')[0] == 404
    status, _, headers = http(secured, 'GET', '/settings/profile')
    assert status == 302 and headers[b'location'] == b'/login?next=/settings/profile'
    # Other people never see someone else's settings.
    assert client(secured, 'viewer')('GET', '/api/_settings/me')[1]['profile']['full_name'] == ''


def test_the_theme_is_saved_per_person_and_painted_before_any_script_runs(secured, tmp_path, monkeypatch):
    # A stand-in for the built index.html keeps the page small.
    (tmp_path / 'index.html').write_text('<!doctype html><html lang="en"><head><title>Evlet</title></head><body></body></html>')
    monkeypatch.setattr('evlet.ui.serving.STATIC', tmp_path)
    c = client(secured, 'editor')

    def painted(response):
        status, page, _ = response
        assert status == 200
        theme = re.search(rb'data-theme="([a-z]+)"', re.search(rb'<html[^>]*>', page)[0])
        config = json.loads(re.search(rb'<script id="evlet-config" type="application/json">(.*?)</script>', page)[1])
        return (theme[1].decode() if theme else None), config['theme']

    assert painted(c('GET', '/docs')) == (None, 'system')
    for theme in ('light', 'dark', 'system'):
        assert c('PATCH', '/api/_settings/me/prefs', {'theme': theme})[0] == 200
        # Docs, a model screen and Settings all open in the chosen theme; "system" is left to the stylesheet.
        for path in ('/docs', '/app/customer', '/settings/appearance'):
            assert painted(c('GET', path)) == (None if theme == 'system' else theme, theme)
    assert c('PATCH', '/api/_settings/me/prefs', {'theme': 'dark'})[0] == 200
    assert client(secured, 'viewer')('GET', '/api/_settings/me')[1]['prefs']['theme'] == 'system'
    assert c('PATCH', '/api/_settings/me/prefs', {'theme': 'Dark'})[0] == 422
    # Signed out, the sign-in page follows the theme this browser last showed, from the app's cookie.
    for cookie, expected in (('evlet_theme=dark', ('dark', 'dark')), ('evlet_theme=light', ('light', 'light')), ('', (None, 'system')),
                             ('evlet_theme=sepia', (None, 'system')), ('evlet_theme="><script>', (None, 'system')),
                             ('evlet_theme=system', (None, 'system'))):
        assert painted(http(secured, 'GET', '/login', cookie=cookie)) == expected
    # The signed-in person's choice wins over the cookie.
    assert painted(http(secured, 'GET', '/docs', cookie=c.cookie + '; evlet_theme=light')) == ('dark', 'dark')


def test_the_start_page_must_be_a_model_the_person_can_read(secured):
    admin = client(secured)
    assert admin('POST', '/api/_controls/roles', {'id': 'clerk', 'base': 'viewer'})[0] == 201
    assert save(admin, deny_model('clerk', 'Project'))[0] == 200
    insert_user(secured, 'clerk', 'clerk')
    clerk = client(secured, 'clerk')
    assert clerk('PATCH', '/api/_settings/me/prefs', {'start': 'project'})[1]['fields'] == {'start': 'Choose a page you can open.'}
    assert clerk('PATCH', '/api/_settings/me/prefs', {'start': 'customer'})[0] == 200


def test_a_password_change_needs_the_current_password_and_signs_out_other_sessions(secured):
    first, second = client(secured, 'editor'), client(secured, 'editor')
    change = lambda current, new: first('POST', '/api/_settings/me/password', {'current': current, 'new': new})
    assert change('wrong password here', 'another long enough password')[1]['fields'] == {'current': 'Your current password is not right.'}
    assert change(PASSWORD, 'short')[1]['fields'] == {'new': 'Your workspace needs at least 15 characters.'}
    assert change(PASSWORD, PASSWORD)[1]['fields'] == {'new': "Choose a password you haven't used here before."}
    assert len(first('GET', '/api/_settings/me')[1]['security']['sessions']) == 2
    assert change(PASSWORD, 'a brand new long password')[0] == 200
    assert first('GET', '/api/_settings/me')[0] == 200 and second('GET', '/api/_settings/me')[0] == 401
    assert http(secured, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})[0] == 401
    assert http(secured, 'POST', '/api/auth/login', {'username': 'editor', 'password': 'a brand new long password'})[0] == 200
    sessions = first('GET', '/api/_settings/me')[1]['security']['sessions']
    other = next(item for item in sessions if not item['current'])
    assert first('DELETE', f"/api/_settings/me/sessions/{other['id']}")[1] == {'ended': 1}
    assert first('DELETE', '/api/_settings/me/sessions')[1] == {'ended': 0}


def test_photo_type_size_and_who_can_see_it(secured):
    c = client(secured, 'editor')
    send = lambda content, kind='image/png': c('POST', '/api/_settings/me/photo', {'type': kind, 'data': base64.b64encode(content).decode()})
    assert send(b'GIF89a' + b'\0' * 10, 'image/gif')[1]['fields'] == {'photo': 'Use a PNG, JPG or WebP image.'}
    assert send(b'not really a png', 'image/png')[1]['fields'] == {'photo': 'Use a PNG, JPG or WebP image.'}
    assert send(PNG + b'\0' * (2 * 1024 * 1024))[1]['fields'] == {'photo': 'That photo is over 2 MB. Choose a smaller one.'}
    bomb = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x4e\x20\x00\x00\x4e\x20' + b'\x00' * 48
    assert 'megapixels' in send(bomb)[1]['fields']['photo']
    assert send(PNG)[1] == {'photo': True}
    status, content, headers = c('GET', '/api/_settings/me/photo')
    assert status == 200 and content == PNG and headers[b'content-type'] == b'image/png'
    assert http(secured, 'GET', '/api/_settings/me/photo')[0] == 401
    assert client(secured, 'viewer')('GET', '/api/_settings/me/photo')[0] == 404
    webp = b'RIFF\x24\x00\x00\x00WEBPVP8 \x18\x00\x00\x00\x00\x00\x00\x9d\x01\x2a\x01\x00\x01\x00' + b'\x00' * 10
    assert send(webp, 'image/webp')[1] == {'photo': True}
    with secured.database._connection() as db:
        assert db.execute("SELECT count(*) FROM evlet_attachments WHERE model='evlet_user_photo'").fetchone()[0] == 1
    assert c('DELETE', '/api/_settings/me/photo')[1] == {'photo': False} and c('GET', '/api/_settings/me/photo')[0] == 404


def test_a_photo_is_kept_in_private_file_storage_and_a_replaced_one_is_removed(tmp_path, monkeypatch, hashed):
    monkeypatch.setenv('EVLET_DATABASE', str(tmp_path / 'files.sqlite3'))
    database = configured_database()
    storage = tmp_path / 'private'
    app = build_app(database, LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False), storage=LocalFileStorage(storage))
    app.initialize()
    with database.transaction() as tx:
        tx.connection.execute("INSERT INTO evlet_users(username,password,role) VALUES ('editor', ?, 'editor')", (hashed,))
    c = client(app, 'editor')
    files = lambda: sorted(path.read_bytes() for path in storage.iterdir() if not path.name.startswith('.'))
    large = PNG + b'\1' * (1024 * 1024 + 10)
    for content in (PNG + b'1', large):
        assert c('POST', '/api/_settings/me/photo', {'type': 'image/png', 'data': base64.b64encode(content).decode()})[0] == 200
    assert files() == [large] and c('GET', '/api/_settings/me/photo')[1] == large
    assert c('DELETE', '/api/_settings/me/photo')[0] == 200 and files() == []
    database.close()


def test_an_email_change_goes_through_a_one_time_link(secured, caplog):
    c = client(secured, 'editor')
    assert c('POST', '/api/_settings/me/email', {'email': 'nope'})[1]['fields'] == {'email': 'Enter a valid email address.'}
    assert c('POST', '/api/_settings/me/email', {'email': 'sara@example.com'})[1]['fields'] == {'password': 'Enter your password.'}
    with caplog.at_level('INFO', logger='evlet.settings'):
        sent = c('POST', '/api/_settings/me/email', {'email': 'sara@example.com', 'password': PASSWORD})[1]
    assert sent['sent'] == 'sara@example.com' and sent['link'].startswith('http://127.0.0.1:8000/settings/profile?confirm=')
    assert sent['link'] in caplog.text
    token = sent['link'].split('confirm=')[1]
    with secured.database._connection() as db:
        stored = db.execute('SELECT token_hash, new_email FROM evlet_email_tokens').fetchall()
    assert len(stored) == 1 and stored[0]['token_hash'] != token and stored[0]['new_email'] == 'sara@example.com'
    # Only the person who asked can use the link, and only once.
    assert client(secured, 'viewer')('POST', '/api/_settings/me/email/confirm', {'token': token})[0] == 422
    assert c('GET', '/api/_settings/me')[1]['profile']['email'] == ''
    assert c('POST', '/api/_settings/me/email/confirm', {'token': token})[1] == {'email': 'sara@example.com'}
    assert c('GET', '/api/_settings/me')[1]['profile']['email'] == 'sara@example.com'
    assert c('POST', '/api/_settings/me/email/confirm', {'token': token})[1]['fields'] == {
        'token': 'This link has expired or was already used. Ask for a new one.'}


def test_an_email_change_is_off_on_production_instances(secured, caplog):
    routes = secured.business.routes
    c = client(secured, 'editor')
    object.__setattr__(routes, 'primary', '127.0.0.1')
    try:
        with caplog.at_level('INFO', logger='evlet.settings'):
            assert c('POST', '/api/_settings/me/email', {'email': 'x@example.com', 'password': PASSWORD})[:2] == (409, {'error': NO_EMAIL})
    finally:
        object.__setattr__(routes, 'primary', None)
    assert 'confirm=' not in caplog.text
    with secured.database._connection() as db:
        assert db.execute('SELECT count(*) FROM evlet_email_tokens').fetchone()[0] == 0


def test_portal_hosts_serve_the_portal_subset_of_settings(portal):
    status, data, headers = http(portal, 'POST', '/api/auth/login', {'username': 'buyer', 'password': PASSWORD}, headers=PORTAL)
    assert status == 200
    buyer = session_client(portal, cookie_of(headers), data['csrf'], headers=PORTAL)
    me = buyer('GET', '/api/_settings/me')[1]
    assert me['portal'] and me['pages'] == ['profile', 'security', 'notifications'] and me['apps'] == [] and not me['controls']
    assert me['customize_workspaces'] is False
    assert [group['group'] for group in me['notifications']['events']] == ['Account']
    assert buyer('PATCH', '/api/_settings/me/profile', {'full_name': 'Buyer One'})[0] == 200
    assert buyer('PATCH', '/api/_settings/me/prefs', {'notify.new_device': [False, True], 'last_page': 'security'})[0] == 200
    assert buyer('PATCH', '/api/_settings/me/prefs', {'date': 'yyyy-MM-dd'})[0] == 422
    assert buyer('PATCH', '/api/_settings/me/prefs', {'last_page': 'appearance'})[0] == 422
    for method, path in (('POST', '/api/_settings/me/two-step'), ('GET', '/api/_settings/app/projects'), ('PATCH', '/api/_settings/app/projects')):
        assert buyer(method, path, {})[0] == 404, path
    assert buyer('POST', '/api/_settings/me/password', {'current': PASSWORD, 'new': 'a new portal password'})[0] == 200
    status, _, location = buyer('GET', '/settings')
    assert status == 302 and location[b'location'] == b'/settings/security'
    for path, expected in (('/settings/profile', 200), ('/settings/notifications', 200), ('/settings/appearance', 404),
                           ('/settings/app/projects', 404)):
        assert buyer('GET', path)[0] == expected, path
    status, _, location = http(portal, 'GET', '/settings/profile', headers=PORTAL)
    assert status == 302 and location[b'location'] == b'/'


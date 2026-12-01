"""App settings and per-person preferences: editors, audit, read-only fields, visibility, and declarations."""

import json

import pytest

from evlet import AppDefinition, AppSettings, Database, Decimal, Integer, Model, MultiSelect, Registry, Text, UserPreferences, qb
from evlet.auth import User
from examples.playground.models import Project
from support import client
from support_access import deny_model, insert_user, save


def test_app_settings_respect_editors_audit_and_the_config_version(secured):
    app = secured
    editor, viewer = client(app, 'editor'), client(app, 'viewer')
    state = viewer('GET', '/api/_settings/app/projects')[1]
    assert not state['can_edit'] and state['editors'] == ['editor']
    assert [section['title'] for section in state['sections']] == ['Work week', 'Progress', 'Money']
    hours = state['sections'][0]['fields'][1]
    assert (hours['name'], hours['value'], hours['default'], hours['suffix'], hours['label']) == ('hours', 8, 8, 'hours', 'Hours per day')
    assert viewer('PATCH', '/api/_settings/app/projects', {'values': {'hours': 7}})[0] == 403
    status, payload, _ = editor('PATCH', '/api/_settings/app/projects', {'values': {'hours': 30, 'days': ['mon', 'xmas'], 'vat': '5.001'}})
    assert status == 422 and set(payload['fields']) == {'hours', 'days', 'vat'}
    before = app.business.controls.version
    saved = editor('PATCH', '/api/_settings/app/projects', {'values': {'hours': 7, 'days': ['fri', 'mon'], 'vat': '5'}})[1]
    assert saved['saved'] == 2 and app.business.controls.version == before + 1
    fields = {field['name']: field for section in saved['sections'] for field in section['fields']}
    assert fields['days']['value'] == ['mon', 'fri'] and fields['vat']['value'] == '5.00'
    # Server code reads the values, cached per config version; a reset goes back to the default.
    assert app.business.settings.values.get('projects', 'hours') == 7
    assert app.business.settings.values.get('projects', 'days') == ('mon', 'fri')
    assert editor('PATCH', '/api/_settings/app/projects', {'values': {'hours': None}})[1]['saved'] == 1
    assert app.business.settings.values.get('projects', 'hours') == 8
    with app.database._connection() as db:
        rows = [dict(row) for row in db.execute("SELECT actor, target, detail, after FROM evlet_audit WHERE area='Settings' ORDER BY id")]
    assert [(row['actor'], row['target'], row['detail']) for row in rows] == [
        ('editor', 'projects.hours', 'Changed'), ('editor', 'projects.days', 'Changed'), ('editor', 'projects.hours', 'Reset to the default')]
    assert json.loads(rows[1]['after']) == ['mon', 'fri']
    # Just for you: saved at once, per person.
    assert viewer('PATCH', '/api/_settings/me/app/projects', {'group': 'due', 'cc_me': True})[0] == 200
    assert viewer('PATCH', '/api/_settings/me/app/projects', {'group': 'week'})[0] == 422
    prefs = {field['name']: field['value'] for field in viewer('GET', '/api/_settings/app/projects')[1]['preferences']}
    assert prefs == {'group': 'due', 'cc_me': True}
    viewer_id = next(user['id'] for user in app.business.auth.users() if user['username'] == 'viewer')
    assert app.business.settings.preferences(User(viewer_id, 'viewer', 'viewer')).get('projects', 'group') == 'due'
    assert app.business.settings.preferences(User(1, 'admin', 'admin')).get('projects', 'group') == 'status'
    labels = viewer('GET', '/api/_settings/me')[1]['apps'][0]['labels']
    assert labels[:2] == ['Working days', 'Hours per day'] and 'Group my board by' in labels


@pytest.mark.parametrize('scope,role', [('app', 'admin'), ('app', 'editor'), ('me/app', 'admin'), ('me/app', 'editor'), ('me/app', 'viewer')])
@pytest.mark.parametrize('stored', [False, True], ids=['declared-default', 'stale-stored'])
def test_read_only_settings_refuse_changes_and_resets_atomically(secured, scope, role, stored):
    class Shared(AppSettings):
        editors = ('editor',)
        managed = Text(default='declared', read_only=True)
        editable = Text(default='original')

    class Personal(UserPreferences):
        managed = Text(default='declared', read_only=True)
        editable = Text(default='original')

    settings = secured.business.settings
    settings.register('locked', Shared, Personal, (Project,))
    c = client(secured, role)
    user_id = next(user['id'] for user in secured.business.auth.users() if user['username'] == role)
    shared = scope == 'app'
    if stored:
        # A value stored before the field became read only is ignored: the declared default wins.
        with secured.database.transaction() as tx:
            tx.connection.run(qb.insert('evlet_app_settings', app='locked', key='managed', value=json.dumps('server-owned')))
            tx.connection.run(qb.insert('evlet_user_prefs', user_id=user_id, scope='locked', key='managed', value=json.dumps('server-owned')))
            secured.business.controls.publish(tx)
        secured.business.controls.refresh()

    def fields():
        state = c('GET', '/api/_settings/app/locked')[1]
        items = [field for section in state['sections'] for field in section['fields']] if shared else state['preferences']
        return {field['name']: field for field in items}

    def change(values):
        return c('PATCH', f'/api/_settings/{scope}/locked', {'values': values} if shared else values)

    def snapshot():
        with secured.database._connection() as db:
            return ([tuple(row) for row in db.run(qb.select('evlet_app_settings').where(app='locked').order_by('key'))],
                    [tuple(row) for row in db.run(qb.select('evlet_user_prefs').where(scope='locked').order_by('user_id', 'key'))],
                    db.run(qb.select('evlet_audit', qb.count())).value(), secured.business.controls.version)

    assert fields()['managed']['read_only'] is True
    before = snapshot()
    for attempted in ('tampered', None, 'declared', 'server-owned'):
        # The writable field comes first: a later forbidden field must refuse the whole request.
        status, payload, _ = change({'editable': 'unsaved', 'managed': attempted})
        assert status == 422 and payload['fields'] == {'managed': 'This setting is read only.'}
        assert snapshot() == before
        current = fields()
        assert current['managed']['value'] == 'declared' and current['editable']['value'] == 'original'
    # Omitting the managed field leaves it alone; normal writes and resets still work.
    assert change({'editable': 'changed'})[0] == 200 and fields()['editable']['value'] == 'changed'
    assert change({'editable': None})[0] == 200
    current = fields()
    assert current['editable']['value'] == 'original' and current['managed']['value'] == 'declared'
    values = settings.values if shared else settings.preferences(User(user_id, role, role))
    assert values.get('locked', 'managed') == 'declared'


def test_app_settings_are_visible_only_to_people_who_read_one_of_its_models(secured):
    admin = client(secured)
    assert admin('POST', '/api/_controls/roles', {'id': 'clerk', 'base': 'viewer'})[0] == 201
    assert save(admin, deny_model('clerk', 'Project'))[0] == 200
    insert_user(secured, 'clerk', 'clerk')
    clerk = client(secured, 'clerk')
    assert clerk('GET', '/api/_settings/me')[1]['apps'] == []
    assert clerk('GET', '/api/_settings/app/projects')[0] == 404 and clerk('GET', '/settings/app/projects')[0] == 404


def test_settings_declarations_are_checked():
    with pytest.raises(ValueError, match='sections'):
        type('Broken', (AppSettings,), {'sections': {'A': ('x',)}, 'y': Integer(default=1)})
    with pytest.raises(ValueError, match='editors'):
        type('Broken', (AppSettings,), {'editors': 'admin'})
    with pytest.raises(ValueError, match='settings take'):
        type('Broken', (UserPreferences,), {'total': Integer(compute=None, stored=False)})
    with pytest.raises(ValueError, match='preferences takes'):
        AppDefinition(preferences=AppSettings)
    assert AppDefinition(settings=type('Fine', (AppSettings,), {'x': Integer(default=1)})).settings.__sections__ == {'General': ('x',)}


def test_multiselect_and_suffix_fields(tmp_path):
    class Shift(Model):
        name = Text(required=True)
        days = MultiSelect(['mon', 'tue', 'wed'], default=['mon'], label='Days')
        rate = Decimal(scale=2, default='5', suffix='%')
        hours = Integer(default=8, suffix='hours')

    database = Database(tmp_path / 'fields.sqlite3', Registry(Shift))
    database.initialize()
    first = database.create(Shift, name='Early', days=['wed', 'mon'])
    database.create(Shift, name='Late', days=['tue'])
    assert first.days == ('mon', 'wed') and first.to_dict()['days'] == ['mon', 'wed']
    assert database.create(Shift, name='Default').days == ('mon',)
    for wrong in (['fri'], ['mon', 'mon'], 'mon,fri', 7):
        with pytest.raises(Exception):
            database.create(Shift, name='Bad', days=wrong)
    assert sorted(item.name for item in database.list(Shift, filters={'days__contains': 'mon'})) == ['Default', 'Early']
    schema = {field['name']: field for field in database.registry.ui_schema()['models'][0]['fields']}
    assert schema['days']['type'] == 'multiselect' and schema['days']['choices'] == ['mon', 'tue', 'wed']
    assert schema['rate']['suffix'] == '%' and schema['hours']['suffix'] == 'hours' and 'suffix' not in schema['name']
    with pytest.raises(ValueError):
        Integer(suffix='x' * 21)
    with pytest.raises(ValueError):
        MultiSelect(['a', 'a'])
    database.close()

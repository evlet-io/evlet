"""Field overrides from Controls: required, hidden options, read only and defaults, always stricter than models.py."""

import pytest

from evlet import CurrentUser, Integer, Model, Rule, Select, State, Text, action
from evlet.auth import User
from support import client
from support_controls import attention, build, field_of, save, schema_of, stale


def model_of(app, name):
    return app.registry.models[name.lower()]


def test_a_required_override_is_enforced_by_the_api_and_shown_in_the_schema(custom):
    admin = client(custom)
    assert save(admin, ('field', 'Lead.value', {'required': True, 'label': 'Expected value'}))[0] == 200
    status, payload, _ = admin('POST', '/api/lead', {'title': 'Fit-out'})
    assert status == 422 and payload['fields'] == {'value': 'This field is required'}
    assert admin('POST', '/api/lead', {'title': 'Fit-out', 'value': '1200.00'})[0] == 201
    value = field_of(schema_of(client(custom, 'editor'), 'lead'), 'value')
    assert value['required'] is True and value['label'] == 'Expected value'
    # Rows saved before the override are not back-filled; an edit must fill the field.
    with custom.database.transaction() as tx:
        old = tx.create(model_of(custom, 'Lead'), title='Old lead')
    assert admin('PATCH', f'/api/lead/{old.id}', {'title': 'Old lead, renamed'})[1]['fields'] == {'value': 'This field is required'}
    # A State document takes the override as well.
    assert admin('POST', '/api/order', {})[0] == 201
    assert save(admin, ('field', 'Order.amount', {'required': True}))[0] == 200
    assert admin('POST', '/api/order', {})[1]['fields'] == {'amount': 'This field is required'}


def test_a_hidden_option_is_refused_on_create_and_kept_on_an_unchanged_update(custom):
    admin = client(custom)
    with custom.database.transaction() as tx:
        kept = tx.create(model_of(custom, 'Lead'), title='Walked in', source='walk_in')
    assert save(admin, ('field', 'Lead.source', {'options_hidden': ['walk_in'], 'options_add': ['exhibition']}))[0] == 200
    status, payload, _ = admin('POST', '/api/lead', {'title': 'New', 'source': 'walk_in'})
    assert status == 422 and payload['fields'] == {'source': 'This option is no longer offered. Choose another one.'}
    assert admin('POST', '/api/lead', {'title': 'Stand visit', 'source': 'exhibition'})[1]['source'] == 'exhibition'
    status, record, _ = admin('PATCH', f'/api/lead/{kept.id}', {'title': 'Walked in, called back', 'source': 'walk_in'})
    assert status == 200 and record['source'] == 'walk_in'
    moved = admin('POST', '/api/lead', {'title': 'Moved', 'source': 'web'})[1]
    assert admin('PATCH', f"/api/lead/{moved['id']}", {'source': 'walk_in'})[0] == 422
    source = field_of(schema_of(admin, 'lead'), 'source')
    assert source['choices'] == ['web', 'referral', 'exhibition'] and source['retired_choices'] == ['walk_in']


def test_an_added_option_holds_on_every_write_path(custom):
    assert save(client(custom), ('field', 'Lead.source', {'options_add': ['exhibition']}))[0] == 200
    Lead = model_of(custom, 'Lead')
    record = custom.database.create(Lead, title='a', source='exhibition')
    assert custom.database.update(Lead, record.id, title='b').source == 'exhibition'
    with custom.database.transaction() as tx:
        assert tx.create(Lead, title='c', source='exhibition').source == 'exhibition'
    with custom.business.context(User(0, 'job', 'admin')) as context:
        assert context._tx.create(Lead, title='d', source='exhibition').source == 'exhibition'
    with pytest.raises(Exception):
        custom.database.create(Lead, title='e', source='nowhere')


def test_read_only_and_default_overrides_apply_to_people_not_to_server_code(custom):
    admin, editor = client(custom), client(custom, 'editor')
    assert save(admin, ('field', 'Lead.notes', {'read_only': True}), ('field', 'Lead.source', {'default': 'referral'}))[0] == 200
    assert editor('POST', '/api/lead', {'title': 'A', 'notes': 'hello'})[0] == 403
    record = editor('POST', '/api/lead', {'title': 'A'})[1]
    assert record['source'] == 'referral'
    entry = schema_of(editor, 'lead')
    assert field_of(entry, 'notes')['read_only'] is True
    assert (field_of(entry, 'source')['default'], field_of(entry, 'source')['default_kind']) == ('referral', 'static')
    with custom.database.transaction() as tx:
        assert tx.update(model_of(custom, 'Lead'), record['id'], notes='from a job').notes == 'from a job'


@pytest.mark.parametrize('key, value, message', [
    ('Lead.title', {'required': False}, 'is required in models.py and stays required'),
    ('Lead.title', {'hidden': True}, "A required field can't be hidden"),
    ('Lead.value', {'required': True, 'hidden': True}, "A required field can't be hidden"),
    ('Lead.title', {'label': '  '}, "A label can't be empty."),
    ('Lead.source', {'options_hidden': ['web', 'walk_in', 'referral']}, 'Keep at least one option shown.'),
    ('Lead.source', {'options_add': ['web']}, 'web is already an option.'),
    ('Lead.source', {'options_add': ['Walk In']}, 'is not a usable option'),
    ('Lead.source', {'default': 'walk_in', 'options_hidden': ['walk_in']}, 'Choose a default from the options shown.'),
    ('Lead.customer', {'default': 1}, "Links don't take a default."),
    ('Lead.value', {'default': 'lots'}, 'The default is not a valid value'),
    ('Lead.title', {'options_add': ['x']}, 'Only choice fields have options.'),
    ('Invoice.reference', {'required': True}, 'filled by the app or the server'),
    # Overrides that would block every create.
    ('Invoice.status', {'options_hidden': ['draft']}, "draft is the default in models.py, so it can't be hidden."),
    ('Lead.value', {'required': True, 'read_only': True}, 'A field that is required and read only needs a default'),
    ('Lead.nothing', {'label': 'X'}, 'Choose a field of an installed model.'),
])
def test_field_overrides_can_only_make_things_stricter(refusing, key, value, message):
    status, payload, _ = save(refusing, ('field', key, value))
    assert status == 422 and message in payload['fields']['changes.0'], payload


def test_a_field_override_that_no_longer_validates_makes_the_field_read_only(custom):
    stale(custom, 'field', 'Lead.source', {'options_add': ['web']})
    admin = client(custom)
    assert admin('POST', '/api/lead', {'title': 'x', 'source': 'web'})[0] == 403
    assert any(item['page'] == 'models' and 'Lead.source' in item['title'] for item in attention(admin))


def test_a_required_instance_field_stays_required_and_shown(custom):
    admin = client(custom)
    assert admin('POST', '/api/_controls/fields/Customer', {'name': 'code', 'type': 'Text', 'label': 'Code', 'required': True})[0] == 201
    assert save(admin, ('field', 'Customer.x_code', {'hidden': True}))[1]['fields']['changes.0'] == \
        "A required field can't be hidden. People couldn't fill it in."
    assert save(admin, ('field', 'Customer.x_code', {'required': False}))[1]['fields']['changes.0'].startswith('x_code is required on this instance.')
    assert field_of(schema_of(admin, 'customer'), 'x_code')['required'] is True


ALL = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}


class Visit(Model):
    permissions = ALL
    title = Text()
    host = Text(default=CurrentUser)


class Ticket(Model):
    title = Text(required=True)
    kind = Select(('bug', 'task', 'idea'), default='task')
    estimate = Integer()
    docstate = State(State.Step('open'), State.Step('done'), rules=(State.Move('open', 'done', 'Close', key='done'),))

    @action('Spawn')
    def spawn(self):
        self.context.create(Ticket, title='child', kind='idea')


def test_a_current_user_default_cannot_be_replaced(tmp_path):
    app = build(tmp_path, Visit)
    admin = client(app)
    status, payload, _ = save(admin, ('field', 'Visit.host', {'default': 'someone'}))
    assert status == 422 and 'filled with the signed-in user' in payload['fields']['changes.0'], payload
    # Its label still changes, and new records still take the signed-in user.
    assert save(admin, ('field', 'Visit.host', {'label': 'Host'}))[0] == 200
    status, record, _ = admin('POST', '/api/visit', {'title': 'Call'})
    assert status == 201 and record['host'] == 'admin', record
    app.database.close()


def test_people_meet_required_overrides_and_app_code_does_not(tmp_path):
    app = build(tmp_path, Ticket)
    admin = client(app)
    assert admin('POST', '/api/_controls/fields/Ticket', {'name': 'region', 'type': 'Text', 'label': 'Region', 'required': True})[0] == 201
    assert save(admin, ('field', 'Ticket.estimate', {'required': True}), ('field', 'Ticket.kind', {'options_hidden': ['idea']}))[0] == 200
    assert admin('POST', '/api/ticket', {'title': 'a'})[1]['fields'] == {'estimate': 'This field is required', 'x_region': 'This field is required'}
    status, record, headers = admin('POST', '/api/ticket', {'title': 'a', 'estimate': 1, 'x_region': 'n'})
    assert status == 201
    # The action creates a ticket with a hidden option and without the required fields: trusted code is not held to them.
    assert admin('POST', f"/api/ticket/{record['id']}/actions/spawn", {}, headers={b'if-match': headers[b'etag']})[0] == 200
    app.database.close()

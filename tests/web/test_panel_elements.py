"""The side panel (panel=False, Meta.panel and the Controls toggles) is display only and never changes what a role reads."""

import pytest

from evlet import Application, Child, Database, Decimal, Link, LocalAuth, LongText, Model, Registry, Rule, Section, Select, Table, Text
from evlet.ui.metadata import ui_schema, view_for
from support import client
from support_web import ORIGIN, add_user, entry as schema_of

ALL = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}


def models():
    """Fresh classes per test: Controls attaches custom fields to the classes themselves."""
    class Customer(Model):
        customer_name = Text(required=True)

    class Lead(Model):
        title = Text(required=True)
        source = Select(('web', 'walk_in', 'referral'))
        value = Decimal(scale=2)
        customer = Link(Customer)
        notes = LongText()
    return Customer, Lead


def build(path, *classes, children=()):
    database = Database(path / 'panel.sqlite3', Registry(*classes))
    app = Application(database, auth=LocalAuth(database, origins=ORIGIN, secure_cookies=False), children=children)
    app.initialize()
    return app


def save(c, *changes):
    return c('POST', '/api/_controls/overrides', {'changes': [{'kind': kind, 'key': key, 'value': value} for kind, key, value in changes]})


class Line(Child):
    item = Text(required=True)


def flagged():
    class Ticket(Model):
        permissions = ALL
        subject = Text(required=True)
        owner = Text()
        notes = LongText(panel=False)
        audit_note = Text()
        lines = Table(Line, panel=False)

        class Meta:
            open_in = 'panel'
            layout = (Section('Ticket', ('subject', 'owner', 'notes')), Section('Internal', ('audit_note',), panel=False))
    return Ticket


def listed():
    class Ticket(Model):
        permissions = ALL
        subject = Text(required=True)
        owner = Text()
        notes = LongText(panel=False)
        audit_note = Text()
        lines = Table(Line)

        class Meta:
            open_in = 'panel'
            layout = (Section('Ticket', ('subject', 'owner', 'notes')), Section('Internal', ('audit_note',)))
            panel = ('owner', 'activity', 'files', 'Internal')
    return Ticket


def test_flags_hide_sections_fields_and_tables_in_the_side_panel():
    view = view_for(flagged())
    assert view['panel'] == {'sections': ['Internal'], 'fields': ['notes'], 'tabs': ['lines']}
    # The layout itself is unchanged: the full page shows everything.
    assert [group['label'] for group in view['layout']] == ['Ticket', 'Internal']
    assert all('panel' not in group for group in view['layout'])


def test_a_model_without_flags_has_no_panel_key():
    class Plain(Model):
        subject = Text()
    assert 'panel' not in view_for(Plain)


def test_meta_panel_keeps_what_it_names_in_order_and_wins_over_flags():
    view = view_for(listed())
    # notes has panel=False and is not named; owner is named, so Ticket shows with only owner (subject is
    # hidden here, and the record page still shows a required field while it is empty on a new record).
    assert view['panel'] == {'fields': ['notes', 'subject'], 'tabs': ['lines', 'related'],
                             'blocks': ['info', 'key_fields', 'summary'], 'order': ['details', 'activity', 'files']}


def test_meta_panel_details_keeps_every_section():
    class Ticket(Model):
        subject = Text()
        notes = LongText(panel=False)

        class Meta:
            panel = ('details',)
    assert view_for(Ticket)['panel'] == {'tabs': ['activity', 'related'],
                                         'blocks': ['files', 'info', 'key_fields', 'summary'], 'order': ['details']}


def test_meta_panel_summary_false_hides_the_summary_strip_or_key_cards_only():
    class Ticket(Model):
        subject = Text()
        notes = LongText(panel=False)

        class Meta:
            panel_summary = False
    assert view_for(Ticket)['panel'] == {'fields': ['notes'], 'blocks': ['summary']}

    class Shown(Model):
        subject = Text()

        class Meta:
            panel_summary = True
    assert 'panel' not in view_for(Shown)


def test_meta_panel_summary_must_be_a_boolean():
    class Ticket(Model):
        subject = Text()

        class Meta:
            panel_summary = 'no'
    with pytest.raises(ValueError, match='Meta.panel_summary must be True or False'):
        Registry(Ticket)


@pytest.mark.parametrize('value, message', [
    (('nothing',), 'names unknown elements: nothing'),
    ('owner', 'list what the side panel shows once each'),
    (('owner', 'owner'), 'list what the side panel shows once each'),
    ((1,), 'list what the side panel shows once each'),
])
def test_meta_panel_names_are_checked_when_the_model_is_defined(value, message):
    class Ticket(Model):
        subject = Text()
        owner = Text()

        class Meta:
            panel = value
    with pytest.raises(ValueError, match=message):
        Registry(Ticket)


@pytest.mark.parametrize('make', [lambda: Text(panel='no'), lambda: Table(Line, panel=0)])
def test_panel_flags_must_be_booleans(make):
    with pytest.raises(ValueError, match='panel must be True or False'):
        make()


def test_a_section_panel_flag_that_is_not_a_boolean_is_ignored_with_a_warning():
    class Ticket(Model):
        subject = Text()

        class Meta:
            layout = (Section('A', ('subject',), panel=None),)
    (_, text), = Registry(Ticket).layout_warnings
    assert 'panel must be True or False' in text


def test_a_field_named_like_a_block_is_the_field():
    class Ticket(Model):
        subject = Text()
        info = Text()

        class Meta:
            panel = ('info',)
    panel = view_for(Ticket)['panel']
    assert 'info' in panel['blocks'] and panel['fields'] == ['subject']


def test_the_schema_carries_panel_only_when_used():
    registry = Registry(flagged())
    entry = ui_schema(registry)['models'][0]
    assert entry['panel'] == {'sections': ['Internal'], 'fields': ['notes'], 'tabs': ['lines']}
    plain = Registry(*models())
    assert all('panel' not in entry for entry in ui_schema(plain)['models'])


def test_hiding_is_display_only(tmp_path):
    app = build(tmp_path, flagged())
    add_user(app, 'editor')
    editor = client(app, 'editor')
    entry = schema_of(editor, 'ticket')
    assert entry['panel']['fields'] == ['notes']
    # The hidden field is still in the schema, readable and writable by the same rules as before.
    assert 'notes' in [field['name'] for field in entry['fields']]
    status, record = editor('POST', '/api/ticket', {'subject': 'A', 'notes': 'kept', 'audit_note': 'x'})[:2]
    assert status == 201 and record['notes'] == 'kept' and record['audit_note'] == 'x'


@pytest.fixture
def app(tmp_path):
    app = build(tmp_path, *models())
    for role in ('admin', 'editor'):
        add_user(app, role)
    yield app
    app.database.close()


@pytest.fixture(scope='module')
def refusing(tmp_path_factory):
    """An app the refused changes below leave as it was, shared by them."""
    app = build(tmp_path_factory.mktemp('panel'), *models())
    for role in ('admin', 'editor'):
        add_user(app, role)
    yield app
    app.database.close()


SECTIONS = [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}, {'name': 'source', 'width': 6}, {'name': 'value', 'width': 6}]},
            {'title': 'Notes', 'fields': [{'name': 'notes', 'width': 12}]}]


def test_controls_hides_side_panel_elements_per_role_and_exports_them(app):
    admin = client(app)
    value = {'sections': SECTIONS, 'panel': {'sections': ['Notes'], 'fields': ['value'], 'tabs': ['activity'], 'blocks': ['summary', 'info']}}
    assert save(admin, ('layout', 'Lead', value))[0] == 200
    entry = schema_of(admin, 'lead')
    assert entry['panel'] == {'sections': ['Notes'], 'fields': ['value'], 'tabs': ['activity'], 'blocks': ['info', 'summary']}
    saved = next(item for item in admin('GET', '/api/_controls/overrides')[1]['items'] if item['kind'] == 'layout' and item['key'] == 'Lead')
    assert saved['value']['panel'] == {'sections': ['Notes'], 'fields': ['value'], 'tabs': ['activity'], 'blocks': ['info', 'summary']}
    # The export notes what the side panel hides.
    code = '\n'.join(item['code'] for item in admin('GET', '/api/_controls/overrides/export')[1])
    assert "# Side panel hides (panel=False or Meta.panel): {'blocks': ['info', 'summary'], 'fields': ['value'], 'sections': ['Notes'], 'tabs': ['activity']}" in code
    # The panel names only fields the role can read.
    assert save(admin, ('layout', 'Lead', {'sections': SECTIONS, 'panel': {'fields': ['value', 'notes']}}),
                ('perm', 'editor|Lead', {'ops': ['read'], 'read': ['title', 'source', 'notes'], 'write': None, 'scope': None}))[0] == 200
    assert schema_of(client(app, 'editor'), 'lead')['panel'] == {'fields': ['notes']}
    # An empty object shows everything again.
    assert save(admin, ('layout', 'Lead', {'sections': SECTIONS, 'panel': {}}))[0] == 200
    assert 'panel' not in schema_of(admin, 'lead')


def test_controls_panel_overrides_the_app_and_keeps_its_order(tmp_path):
    app = build(tmp_path, listed())
    add_user(app, 'admin')
    admin = client(app)
    file = next(item for item in admin('GET', '/api/_controls/overrides')[1]['items'] if item['kind'] == 'layout' and item['key'] == 'Ticket')
    # The toggles start from what the app hides.
    assert file['file']['panel']['fields'] == ['notes', 'subject']
    sections = file['file']['sections']
    assert save(admin, ('layout', 'Ticket', {'sections': sections, 'panel': {'tabs': ['related']}}))[0] == 200
    assert schema_of(admin, 'ticket')['panel'] == {'tabs': ['related'], 'order': ['details', 'activity', 'files']}


@pytest.mark.parametrize('panel, message', [
    ({'fields': ['nope']}, 'Hide fields of Lead in the side panel once each'),
    ({'sections': ['Elsewhere']}, 'Hide sections of Lead in the side panel once each'),
    ({'tabs': ['details']}, 'Hide tabs of Lead in the side panel once each'),
    ({'blocks': ['related']}, 'Hide blocks of Lead in the side panel once each'),
    ({'fields': ['value', 'value']}, 'Hide fields of Lead in the side panel once each'),
    ({'other': []}, 'Send what the side panel hides as sections, fields, tabs, blocks'),
    (['value'], 'Send what the side panel hides as'),
])
def test_controls_panel_values_are_checked(refusing, panel, message):
    admin = client(refusing)
    assert message in save(admin, ('layout', 'Lead', {'sections': SECTIONS, 'panel': panel}))[1]['fields']['changes.0']


def test_only_controls_admins_change_the_side_panel(refusing):
    editor = client(refusing, 'editor')
    assert save(editor, ('layout', 'Lead', {'sections': SECTIONS, 'panel': {'fields': ['value']}}))[0] in (403, 404)
    assert 'panel' not in schema_of(client(refusing), 'lead')


def test_removing_a_field_drops_it_from_the_side_panel(app):
    admin = client(app)
    assert admin('POST', '/api/_controls/fields/Lead', {'name': 'region', 'type': 'Text', 'label': 'Region'})[0] == 201
    sections = [SECTIONS[0], {'title': 'Extra', 'fields': [{'name': 'x_region', 'width': 6}]}]
    assert save(admin, ('layout', 'Lead', {'sections': sections, 'panel': {'sections': ['Extra'], 'fields': ['x_region', 'value']}}))[0] == 200
    assert admin('DELETE', '/api/_controls/fields/Lead/x_region')[0] == 200
    saved = next(item for item in admin('GET', '/api/_controls/overrides')[1]['items'] if item['kind'] == 'layout' and item['key'] == 'Lead')['value']
    assert saved == {'sections': [SECTIONS[0]], 'panel': {'fields': ['value']}}
    assert admin('GET', '/api/_controls/state')[1]['attention'] == []


def test_meta_panel_hides_an_application_child_table_it_does_not_name(tmp_path):
    from evlet import ChildTable

    class Order(Model):
        reference = Text()

        class Meta:
            panel = ('reference',)

    class OrderNote(Model):
        order = Link(Order, required=True)
        text = Text()

    app = build(tmp_path, Order, OrderNote, children=(ChildTable(Order, 'notes', OrderNote, 'order', 'Notes'),))
    add_user(app, 'admin')
    entry = schema_of(client(app), 'order')
    assert [child['name'] for child in entry['children']] == ['notes']
    assert 'notes' in entry['panel']['tabs']

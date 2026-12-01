"""Layout and list overrides from Controls: form sections, the Other group, list columns, sort and opening records."""

import json
import sqlite3

import pytest

from evlet import LongText, Model, Text
from support import client
from support_controls import attention, build, models, overrides, save, schema_of

WIDE = {'name': 'notes', 'width': 12}


def layout_of(call, name='lead'):
    return schema_of(call, name)['layout']


def saved_layout(call):
    return overrides(call)['layout', 'Lead']['value']


def test_an_unplaced_field_goes_to_other_and_the_first_section_is_the_main_zone(custom):
    admin = client(custom)
    layout = [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 12}]}, {'title': 'Money', 'fields': [{'name': 'value', 'width': 6}]}]
    assert save(admin, ('layout', 'Lead', layout))[0] == 200
    plain = {'collapsible': False, 'collapsed': False, 'flow': 'rows'}
    assert layout_of(admin) == [{'label': 'Lead', 'fields': ['title'], 'wide': ['title'], **plain, 'main': True},
                                {'label': 'Money', 'fields': ['value'], 'wide': [], **plain},
                                {'label': 'Other', 'fields': ['source', 'customer', 'notes'], 'wide': ['notes'],
                                 'collapsible': True, 'collapsed': True, 'flow': 'rows'}]


@pytest.mark.parametrize('layout, message', [
    ([], 'Keep between 1 and 12 sections.'),
    ([{'title': '', 'fields': []}], 'Give every section a title'),
    ([{'title': 'A', 'fields': [{'name': 'title', 'width': 6}, {'name': 'title', 'width': 6}]}], 'Put each field in one place.'),
    ([{'title': 'A', 'fields': [{'name': 'nothing', 'width': 6}]}], 'Place fields of Lead by name'),
    ([{'title': 'One', 'fields': []}, {'title': 'Two', 'fields': [{'name': 'title', 'width': 12}]}], 'Every section needs at least one field'),
    ([{'title': 'Money', 'fields': [{'name': 'value', 'width': 6}], 'collapsible': 'yes'}], 'Section Money: use true or false for Can collapse.'),
    ([{'title': 'Money', 'fields': [{'name': 'value', 'width': 6}], 'collapsible': True, 'collapsed': 'later'}], 'Section Money: Starts must be open'),
    ([{'title': 'Money', 'fields': [{'name': 'value', 'width': 6}], 'collapsible': True, 'collapsed': 1}], 'Section Money: Starts must be open'),
    ([{'title': 'Money', 'fields': [{'name': 'value', 'width': 6}], 'collapsible': False, 'collapsed': True}], "Section Money can't collapse, so it starts open."),
    ([{'title': 'Money', 'fields': [{'name': 'value', 'width': 6}], 'collapsed': 'empty'}], "Section Money can't collapse"),
    ([{'title': 'Money', 'fields': [{'name': 'value', 'width': 6}], 'open': True}], 'optionally collapsible, collapsed and flow'),
    ([{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}], 'flow': 'down'}], 'Section Lead: fill fields in rows ("rows") or down each column ("columns").'),
    ({'sections': [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}]}], 'tabs': ['activity', 'details']},
     'Record pages have no tabs: send the layout as a list of sections'),
    ({'sections': [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}]}], 'default_tab': 'activity'}, 'Record pages have no tabs'),
    ({'sections': [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}]}], 'extra': 1},
     'Send the layout as a list of sections, or as sections and panel.'),
])
def test_a_layout_is_checked_when_saved(refusing, layout, message):
    status, payload, _ = save(refusing, ('layout', 'Lead', layout))
    assert status == 422 and message in payload['fields']['changes.0'], payload


def test_a_section_can_collapse_choose_how_it_starts_and_its_flow(custom):
    admin = client(custom)
    layout = [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}, {'name': 'source', 'width': 6}], 'flow': 'columns'},
              {'title': 'Money', 'fields': [{'name': 'value', 'width': 6}], 'collapsible': True, 'collapsed': True},
              {'title': 'Notes', 'fields': [WIDE], 'collapsible': True, 'collapsed': 'empty'}]
    assert save(admin, ('layout', 'Lead', layout))[0] == 200
    entry = schema_of(admin, 'lead')
    assert [(group['label'], group['collapsible'], group['collapsed'], group['flow']) for group in entry['layout']] == [
        ('Lead', False, False, 'columns'), ('Money', True, True, 'rows'), ('Notes', True, 'empty', 'rows'), ('Other', True, True, 'rows')]
    assert 'tabs' not in entry and 'default_tab' not in entry
    # Stored with the options only where they apply, so plain sections read as before.
    saved = overrides(admin)['layout', 'Lead']
    assert [{key: section[key] for key in ('collapsible', 'collapsed', 'flow') if key in section} for section in saved['value']] == [
        {'flow': 'columns'}, {'collapsible': True, 'collapsed': True}, {'collapsible': True, 'collapsed': 'empty'}]
    details = [{'name': name, 'width': 12 if name == 'notes' else 6} for name in ('title', 'source', 'value', 'customer', 'notes')]
    assert saved['file'] == [{'title': 'Details', 'fields': details}]
    # The record's parts the side panel can hide: record pages have no tabs.
    lead = next(model for model in admin('GET', '/api/_controls/state')[1]['models'] if model['name'] == 'Lead')
    assert [tab['name'] for tab in lead['tabs']] == ['activity', 'details', 'related']
    # A layout equal to the file value is not stored.
    plain = [{'title': 'Details', 'fields': details, 'collapsible': False, 'collapsed': False, 'flow': 'rows'}]
    assert save(admin, ('layout', 'Lead', plain))[0] == 200
    assert overrides(admin)['layout', 'Lead']['value'] is None


def stored_layout(tmp_path, value):
    """An app whose Lead layout override was written directly, as an older version or a hand edit left it."""
    build(tmp_path, *models(), roles=()).database.close()
    with sqlite3.connect(tmp_path / 'custom.sqlite3') as connection:
        connection.execute("INSERT INTO evlet_overrides(kind,key,value,changed_by,changed_at) VALUES ('layout','Lead',?,NULL,0)",
                           (json.dumps(value),))
    return build(tmp_path, *models())


def test_a_layout_saved_before_collapsible_sections_still_loads(tmp_path):
    old = [{'title': 'Main', 'fields': [{'name': 'title', 'width': 6}]}, {'title': 'Rest', 'fields': [WIDE]}]
    app = stored_layout(tmp_path, old)
    admin = client(app)
    assert attention(admin) == []
    assert [(group['label'], group['collapsible'], group['collapsed']) for group in layout_of(admin)] == [
        ('Main', False, False), ('Rest', False, False), ('Other', True, True)]
    assert saved_layout(admin) == old
    app.database.close()


def test_a_stored_layout_ignores_orphaned_and_wrong_items_and_lists_them(tmp_path):
    stored = [{'title': 'Main', 'fields': [{'name': 'title', 'width': 6}, {'name': 'gone', 'width': 6}, {'name': 'title', 'width': 6}]},
              {'title': 'Rest', 'fields': [WIDE], 'collapsible': True, 'collapsed': 'later'},
              {'title': 'Empty', 'fields': [{'name': 'gone_too', 'width': 6}]}]
    app = stored_layout(tmp_path, stored)
    admin = client(app)
    # Each wrong item is left out; the fields it would have placed go to Other.
    assert [(group['label'], group['fields'], group['collapsed']) for group in layout_of(admin)] == [
        ('Main', ['title'], False), ('Rest', ['notes'], False), ('Other', ['source', 'value', 'customer'], True)]
    problems = [problem for problem in app.business.controls.problems if problem['key'] == 'Lead']
    assert [problem['error'] for problem in problems] == [
        'Place fields of Lead by name, with a width of 6 or 12 (gone is not one); it is ignored.',
        'title is placed twice. Put each field in one place; it is ignored.',
        'Section Rest: Starts must be open (false), closed (true) or closed when empty ("empty"); it is ignored.',
        'Place fields of Lead by name, with a width of 6 or 12 (gone_too is not one); it is ignored.',
        'Every section needs at least one field, so section ids stay in place; it is ignored.']
    assert all(problem['kind'] == 'layout' and problem['ignored'] for problem in problems)
    assert [item['title'] for item in attention(admin)] == ['Part of the Lead layout is ignored'] * 5
    # A save still refuses a wrong item.
    assert 'Place fields of Lead by name' in save(admin, ('layout', 'Lead', stored))[1]['fields']['changes.0']
    app.database.close()


def test_a_layout_saved_with_a_record_tab_order_keeps_its_sections_and_panel(tmp_path):
    sections = [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}, {'name': 'source', 'width': 6}]},
                {'title': 'More', 'fields': [WIDE]}]
    app = stored_layout(tmp_path, {'sections': sections, 'tabs': ['activity', 'details'], 'default_tab': 'activity',
                                   'panel': {'sections': ['More']}})
    admin = client(app)
    assert app.business.controls.problems == []
    entry = schema_of(admin, 'lead')
    assert [group['label'] for group in entry['layout']] == ['Lead', 'More', 'Other'] and entry['panel']['sections'] == ['More']
    assert 'tabs' not in entry and 'default_tab' not in entry
    app.database.close()


def test_app_layout_warnings_are_listed_with_the_controls_problems(tmp_path):
    class Meta:
        layout = (('Lead', ('title', 'nope')),)
    app = build(tmp_path, *models(Meta))
    assert [(item['title'], item['text']) for item in attention(client(app))] == [
        ('Part of the Lead layout is ignored',
         "Lead.Meta.layout: ('Lead', ('title', 'nope')) names 'nope', which is not a visible field of Lead; it is ignored")]
    app.database.close()


def test_removing_an_instance_field_keeps_the_sections_of_a_layout(custom):
    admin = client(custom)
    assert admin('POST', '/api/_controls/fields/Lead', {'name': 'region', 'type': 'Text', 'label': 'Region'})[0] == 201
    assert save(admin, ('layout', 'Lead', [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}, {'name': 'x_region', 'width': 6}]}]))[0] == 200
    assert admin('DELETE', '/api/_controls/fields/Lead/x_region')[0] == 200
    assert saved_layout(admin) == [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}]}]


def test_unplaced_fields_go_to_other_in_a_file_layout_and_an_override(tmp_path):
    class Site(Model):
        title = Text(required=True)
        city = Text()

        class Meta:
            layout = (('Site', ('title', 'city')),)

    class Room(Model):
        title = Text(required=True)
        floor = Text()
        notes = LongText()

        class Meta:
            layout = (('Room', ('title',)),)

    class Desk(Model):
        title = Text(required=True)

    app = build(tmp_path, Site, Room, Desk)
    admin = client(app)
    for model in ('Site', 'Room', 'Desk'):
        assert admin('POST', f'/api/_controls/fields/{model}', {'name': 'zone', 'type': 'Text', 'label': 'Zone'})[0] == 201
    groups = lambda name: [(group['label'], group['fields']) for group in layout_of(admin, name)]  # noqa: E731
    # A declared layout leaves unplaced fields to Other, joining the Other group it already has.
    assert groups('site') == [('Site', ['title', 'city']), ('Other', ['x_zone'])]
    assert groups('room') == [('Room', ['title']), ('Other', ['floor', 'notes', 'x_zone'])]
    # The default Details group takes every field.
    assert groups('desk') == [('Details', ['title', 'x_zone'])]
    layout = [{'title': 'Where', 'fields': [{'name': 'city', 'width': 6}]}, {'title': 'Site', 'fields': [{'name': 'title', 'width': 6}]}]
    assert save(admin, ('layout', 'Site', layout))[0] == 200
    assert groups('site') == [('Where', ['city']), ('Site', ['title']), ('Other', ['x_zone'])]
    app.database.close()


def test_sections_labels_and_columns_a_role_cannot_read_never_reach_it(custom):
    admin, editor = client(custom), client(custom, 'editor')
    assert save(admin, ('perm', 'editor|Lead', {'ops': ['read'], 'read': ['title'], 'write': None, 'scope': None}),
                ('field', 'Lead.notes', {'label': 'Secret label'}),
                ('layout', 'Lead', [{'title': 'Secret section', 'fields': [WIDE]}, {'title': 'Main', 'fields': [{'name': 'title', 'width': 6}]}]),
                ('list', 'Lead', {'columns': ['notes', 'title'], 'page_size': 25, 'sort': '-notes'}))[0] == 200
    seen = json.dumps(schema_of(editor, 'lead'))
    assert 'Secret' not in seen and '"notes"' not in seen


def test_a_list_override_sets_columns_page_size_and_sort_and_drops_unreadable_columns(custom):
    admin = client(custom)
    value = {'columns': ['title', 'value', 'source'], 'page_size': 25, 'sort': '-value'}
    assert save(admin, ('list', 'Lead', value),
                ('perm', 'editor|Lead', {'ops': ['read'], 'read': ['title', 'source', 'customer', 'notes'], 'write': None, 'scope': None}))[0] == 200
    entry = schema_of(admin, 'lead')
    assert (entry['list_fields'], entry['page_size'], entry['order_by']) == (['id', 'title', 'value', 'source'], 25, '-value')
    entry = schema_of(client(custom, 'editor'), 'lead')
    assert entry['list_fields'] == ['id', 'title', 'source'] and 'order_by' not in entry


@pytest.mark.parametrize('extra, message', [
    ({'page_size': 30}, 'Show 25, 50 or 100 rows per page.'),
    ({'open_in': 'drawer'}, 'Open records in the full page or a side panel.'),
    ({'open': 'panel'}, 'Send columns, page_size and sort, and optionally open_in, list_tabs and list_tab.'),
])
def test_a_list_override_is_checked_when_saved(refusing, extra, message):
    value = {'columns': ['title', 'value'], 'page_size': 25, 'sort': 'title', **extra}
    assert save(refusing, ('list', 'Lead', value))[1]['fields']['changes.0'] == message


def test_a_list_override_chooses_whether_records_open_in_a_side_panel(custom):
    admin = client(custom)
    assert schema_of(admin, 'lead')['open_in'] == 'page'
    # A list view saved without open_in keeps the app's choice.
    value = {'columns': ['title', 'value'], 'page_size': 25, 'sort': 'title'}
    assert save(admin, ('list', 'Lead', value))[0] == 200
    assert schema_of(admin, 'lead')['open_in'] == 'page'
    assert save(admin, ('list', 'Lead', {**value, 'open_in': 'panel'}))[0] == 200
    assert schema_of(admin, 'lead')['open_in'] == 'panel' and schema_of(client(custom, 'editor'), 'lead')['open_in'] == 'panel'


def test_the_list_sort_is_the_default_order_on_the_server_unless_the_role_cannot_read_it(custom):
    admin, editor = client(custom), client(custom, 'editor')
    for value in ('3', '1', '2'):
        assert admin('POST', '/api/lead', {'title': 't' + value, 'value': value})[0] == 201
    assert save(admin, ('list', 'Lead', {'columns': ['title', 'value'], 'page_size': 25, 'sort': 'value'}))[0] == 200
    assert [item['title'] for item in editor('GET', '/api/lead')[1]['items']] == ['t1', 't2', 't3']
    assert save(admin, ('perm', 'editor|Lead', {'ops': ['read'], 'read': ['title'], 'write': None, 'scope': None}))[0] == 200
    assert [item['title'] for item in editor('GET', '/api/lead')[1]['items']] == ['t2', 't1', 't3']

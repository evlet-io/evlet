"""Layout and list overrides of 0.6 and before: kept in the database, and used by nothing."""

import json
import sqlite3

from support import client
from support_controls import attention, build, models, overrides, save, schema_of


def test_layout_and_list_overrides_cannot_be_saved(custom):
    admin = client(custom)
    for change in (('layout', 'Lead', [{'title': 'Lead', 'fields': [{'name': 'title', 'width': 6}]}]),
                   ('list', 'Lead', {'columns': ['title'], 'page_size': 25, 'sort': 'title'})):
        status, body, _ = save(admin, change)
        assert status == 422 and body['fields'] == {'changes.0': 'Choose a known kind of change.'}


def test_stored_layout_and_list_overrides_are_kept_and_ignored(tmp_path):
    build(tmp_path, *models(), roles=()).database.close()
    stored = {'layout': [{'title': 'Lead', 'fields': [{'name': 'notes', 'width': 12}]}], 'list': {'columns': ['notes'], 'page_size': 25, 'sort': 'title'}}
    with sqlite3.connect(tmp_path / 'custom.sqlite3') as connection:
        for kind, value in stored.items():
            connection.execute('INSERT INTO evlet_overrides(kind,key,value,changed_by,changed_at) VALUES (?,?,?,NULL,0)', (kind, 'Lead', json.dumps(value)))
    app = build(tmp_path, *models())
    admin = client(app)
    assert app.business.controls.problems == [] and attention(admin) == []
    assert not [kind for kind, _ in overrides(admin) if kind in stored]
    entry = schema_of(admin, 'lead')
    assert [field['name'] for field in entry['fields'] if field['name'] != 'name'][0] == 'title' and entry['list_fields'] != ['id', 'notes']
    # Other overrides still save beside them.
    assert save(admin, ('field', 'Lead.notes', {'label': 'Remarks'}))[0] == 200
    assert client(app)('GET', '/api/_controls/overrides/export')[0] == 200
    with sqlite3.connect(tmp_path / 'custom.sqlite3') as connection:
        assert connection.execute("SELECT count(*) FROM evlet_overrides WHERE kind IN ('layout', 'list')").fetchone()[0] == 2
    app.database.close()

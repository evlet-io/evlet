"""Discovery (/api/_discovery): a compact catalog and per-model JSON Schemas that follow the caller's permissions and validate real records."""

from copy import deepcopy
import json

import pytest

Validator = pytest.importorskip('jsonschema').Draft202012Validator  # in the mcp extra

from evlet import Child, Database, Integer, Link, Model, Policy, Registry, Rule, State, Table, Text, User, action, identity
from evlet.calc import F
from evlet.discovery import Discovery
from examples.playground.models import Customer, Project, ProjectTask
from finite_fixtures import FiniteMeta
from support import client, http
from support_ai import add_user, start

EVERY = Rule(('read', 'create', 'update', 'delete'))


def set_path(record, path, value):
    target = record
    for name in path[:-1]:
        target = target[name]
    target[path[-1]] = value
    return record


def test_the_catalog_needs_a_session_and_is_compact_and_bounded(secured):
    assert http(secured, 'GET', '/api/_discovery')[0] == 401
    admin = client(secured)
    status, catalog, _ = admin('GET', '/api/_discovery?limit=2')
    assert status == 200 and len(catalog['models']) == 2 and catalog['total'] == 8
    assert all('fields' not in model for model in catalog['models'])
    assert len(json.dumps(catalog)) < len(json.dumps(admin('GET', '/api/schema')[1])) / 2
    assert admin('GET', '/api/_discovery?q=project')[1]['models'][0]['name'] == 'project'
    assert admin('GET', '/api/_discovery?offset=8')[1]['models'] == []
    for query in ('limit=0', 'limit=101', 'offset=-1', 'q=x&q=y', 'unknown=1'):
        assert admin('GET', '/api/_discovery?' + query)[0] == 422, query
    assert admin('GET', '/api/_discovery/missing')[0] == 404
    assert admin('GET', '/api/_discovery/project?unknown=1')[0] == 422


def test_a_description_has_required_fields_defaults_and_the_child_contract(secured):
    admin = client(secured)
    item = admin('GET', '/api/_discovery/project')[1]
    create, update = item['schemas']['create'], item['schemas']['update']
    assert 'title' in create['required'] and 'progress' not in create['required']
    assert update['required'] == [] and 'docstate' not in create['properties']
    assert create['properties']['progress']['default'] == 0
    child = create['properties']['children']['properties']['tasks']['items']['oneOf'][0]
    assert child['required'] == ['title'] and 'project' not in child['properties'] and 'id' not in child['properties']
    assert update['properties']['children']['properties']['tasks']['items']['oneOf'][1]['required'] == ['id']
    assert admin('POST', '/api/project', {'title': 'From discovery', 'children': {'tasks': [{'title': 'Task'}]}})[0] == 201
    viewer = client(secured, 'viewer')
    item = viewer('GET', '/api/_discovery/project')[1]
    assert item['operations'] == ['read'] and set(item['schemas']) == {'read'} and item['actions'] == []
    assert viewer('GET', '/api/_discovery')[1]['capabilities']['operations'] == ['read']


def test_discovery_does_not_leak_denied_models_fields_or_scoped_links(secured):
    secured.business.policy = Policy(secured.registry, rules={
        ('viewer', Customer): Rule(read_fields=('customer_name',), scope=lambda user: {'active': True}),
        ('viewer', Project): Rule(read_fields=('title', 'customer')),
    })
    viewer = client(secured, 'viewer')
    customer = viewer('GET', '/api/_discovery/customer')[1]
    assert [field['name'] for field in customer['fields']] == ['customer_name'] and 'email' not in json.dumps(customer)
    assert 'customer' not in viewer('GET', '/api/_discovery/project')[1]['query']['fields']
    secured.business.policy = Policy(secured.registry, rules={('viewer', Project): Rule(operations=())})
    assert viewer('GET', '/api/_discovery/project')[0] == 404
    assert viewer('GET', '/api/_discovery/projecttask')[0] == 404
    assert 'project' not in [row['name'] for row in viewer('GET', '/api/_discovery')[1]['models']]


def test_child_schemas_allow_only_the_callers_row_operations(secured):
    secured.business.policy = Policy(secured.registry, rules={('editor', ProjectTask): Rule(operations=('read', 'create'))})
    editor = client(secured, 'editor')
    variants = editor('GET', '/api/_discovery/project')[1]['schemas']['update']['properties']['children']['properties']['tasks']['items']['oneOf']
    assert 'title' in variants[0]['properties']
    assert variants[1]['properties'] == {'id': {'type': 'string', 'pattern': identity.PATTERN}, '_key': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{1,64}$'}}
    secured.business.policy = Policy(secured.registry, rules={('editor', ProjectTask): Rule(operations=('read', 'update'))})
    item = editor('GET', '/api/_discovery/project')[1]
    assert 'children' not in item['schemas']['create']['properties']
    variants = item['schemas']['update']['properties']['children']['properties']['tasks']['items']['oneOf']
    assert len(variants) == 1 and variants[0]['required'] == ['id']


def test_describing_does_not_call_defaults_or_reveal_a_link_default(tmp_path):
    calls = []

    class Person(Model):
        full_name = Text(required=True)

    class Note(Model):
        sequence = Integer(default=lambda: calls.append(1) or 9)
        person = Link(Person, default=42)
    app = start(Database(tmp_path / 'discovery.sqlite3', Registry(Person, Note)))
    description = Discovery(app.business, User(1, 'test', 'viewer')).describe('note')
    assert calls == [] and '42' not in json.dumps(description)
    assert description['schemas']['read']['properties']['person']['anyOf'][1] == {'type': 'null'}


def test_the_read_schema_validates_annotated_records_without_loosening_inputs(secured):
    admin = client(secured)
    schemas = admin('GET', '/api/_discovery/project')[1]['schemas']
    for schema in schemas.values():
        Validator.check_schema(schema)
    read = Validator(schemas['read'])
    status, created, _ = admin('POST', '/api/project', {'title': 'Annotated project', 'children': {'tasks': [{'title': 'Task'}]}})
    assert status == 201, created
    assert {'_audit', '_moves', '_actions', '_locked', '_activity', '_row_ids'} <= created.keys()
    assert next(move for move in created['_moves'] if move['key'] == 'start')['primary'] is True
    read.validate(created)
    url = f"/api/project/{created['id']}"
    status, fetched, headers = admin('GET', url)
    read.validate(fetched)
    status, updated, _ = admin('PATCH', url, {'title': 'Updated'}, headers={b'if-match': headers[b'etag']})
    assert status == 200, updated
    read.validate(updated)
    for path, value in ((('unknown_business_field',), True), (('_moves', 0, 'primary'), 'yes'), (('_moves', 0, 'unexpected'), True),
                        (('_activity', 'count'), 'one'), (('_row_ids',), {'temporary-key': 'invalid-id'}),
                        (('children_pages',), {'hidden_collection': {'total': 1, 'limit': 100, 'partial': True}}),
                        (('children', 'tasks', 0, 'unexpected'), True)):
        assert not read.is_valid(set_path(deepcopy(created), path, value)), path
    for operation in ('create', 'update'):
        schema = Validator(schemas[operation])
        assert not schema.is_valid({'title': 'Injected', '_moves': []}) and not schema.is_valid({'title': 'Invalid', 'progress': 101})
    secured.business.policy = Policy(secured.registry, rules={('viewer', ProjectTask): Rule(operations=())})
    restricted = client(secured, 'viewer')('GET', '/api/_discovery/project')[1]['schemas']['read']
    assert 'children' not in restricted['properties'] and 'children_pages' not in restricted['properties']


def test_the_read_schema_covers_approval_release_restore_and_action_metadata(tmp_path):
    class ReportLine(Child):
        label = Text(default='')

    class Report(Model):
        Meta = FiniteMeta
        permissions = {'admin': EVERY}
        title = Text(default='Report')
        amount = Integer(default=2)
        total = Integer(compute=F('amount') * 2)
        lines = Table(ReportLine, max_rows=101)
        docstate = State(State.Step('draft'), State.Step('issued', release=True), rules=(
            State.Move('draft', 'issued', 'Issue', key='issue', primary=True, ask=('title',), remark='optional', self_approve=True,
                       levels=(State.Level(by=('admin',), pending='Waiting for approval'),)),
            State.Move('issued', 'draft', 'Reopen', key='reopen')))

        @action
        def summarize(self):
            return [self.title, self.total]
    admin = client(start(Database(tmp_path / 'report.sqlite3', Registry(Report))))
    schema = admin('GET', '/api/_discovery/report')[1]['schemas']['read']
    Validator.check_schema(schema)
    read = Validator(schema)
    status, paged, _ = admin('POST', '/api/report', {'children': {'lines': [{} for _ in range(101)]}})
    assert status == 201, paged
    assert paged['children_pages']['lines'] == {'total': 101, 'limit': 100, 'partial': True}
    read.validate(paged)
    read.validate(admin('GET', f"/api/report/{paged['id']}")[1])
    created = admin('POST', '/api/report', {})[1]
    assert created['_calculation']['language'] == 'finite-v1'
    assert created['_version'] == {'number': None, 'released': False, 'state': None}
    move = created['_moves'][0]
    assert move['remark'] == {'mode': 'optional', 'label': None, 'required': False} and move['asks'] == ['title']
    assert move['level'] == 1 and move['can_approve'] is True
    read.validate(created)
    url = f"/api/report/{created['id']}"

    def post(suffix, values):
        status, record, _ = admin('POST', url + suffix, values, headers={b'if-match': admin('GET', url)[2][b'etag']})
        assert status == 200, record
        read.validate(record)
        return record
    assert post('/actions/summarize', {})['_outcome'] == ['Report', 4]
    assert post('/moves/issue', {'title': 'Issued report', 'remark': 'Approved'})['_version'] == {'number': 0, 'released': True, 'state': 'issued'}
    post('/moves/reopen', {})
    restored = post('/restore', {'version': 0, 'remark': 'Restore release'})
    assert restored['_restore'] == {'version': 0, 'dropped': [], 'kept': []}
    assert not read.is_valid(set_path(deepcopy(restored), ('_version', 'number'), 'zero'))


def test_nested_sections_validate_on_read_create_and_update_and_keep_permissions(tmp_path):
    class Part(Child):
        permissions = {'admin': EVERY, 'viewer': Rule(('read',), read_fields=('text',))}
        text = Text(default='part')
        secret = Text(default='hidden note')

    class Line(Child):
        text = Text(default='line')
        parts = Table(Part, sections=True)

    class Report(Model):
        Meta = FiniteMeta
        permissions = {'admin': EVERY, 'viewer': Rule(('read',))}
        lines = Table(Line, sections=True)
    app = start(Database(tmp_path / 'nested.sqlite3', Registry(Report)))
    admin = client(app)
    description = admin('GET', '/api/_discovery/report')[1]
    schemas = description['schemas']
    for schema in schemas.values():
        Validator.check_schema(schema)
    values = {'children': {'lines': [{'section': 'Group'}, {'_key': 'line', 'text': 'One', 'children': {
        'parts': [{'section': 'Parts'}, {'_key': 'part', 'text': 'Nested'}]}}]}}
    Validator(schemas['create']).validate(values)
    status, created, _ = admin('POST', '/api/report', values)
    assert status == 201, created
    Validator(schemas['read']).validate(created)
    url = '/api/report/' + created['id']
    response = admin('GET', url)
    Validator(schemas['read']).validate(response[1])
    line = created['children']['lines'][1]
    changes = {'children': {'lines': {'update': [{'id': line['id'], 'children': {'parts': {
        'create': [{'_key': 'next', 'section': 'Extra'}, {'text': 'New part'}],
        'update': [{'id': line['children']['parts'][1]['id'], 'text': 'Changed'}]}}}]}}}
    Validator(schemas['update']).validate(changes)
    result = admin('PATCH', url, changes, headers={b'if-match': response[2][b'etag']})
    assert result[0] == 200, result[1]
    Validator(schemas['read']).validate(result[1])
    line_name = description['children'][0]['model']
    part_name = admin('GET', '/api/_discovery/' + line_name)[1]['children'][0]['model']
    assert admin('GET', '/api/_discovery/' + part_name)[0] == 200
    # Section rows have no row fields.
    assert not Validator(schemas['read']).is_valid(set_path(deepcopy(created), ('children', 'lines', 0, 'text'), 'Text'))
    viewer = add_user(app, 'viewer')
    hidden = viewer('GET', '/api/_discovery/report')[1]
    assert 'secret' not in json.dumps(hidden) and set(hidden['schemas']) == {'read'}
    Validator(hidden['schemas']['read']).validate(viewer('GET', url)[1])
    app.business.policy = Policy(app.registry, rules={**app.business.policy.file_rules, ('viewer', app.registry.models[part_name]): Rule(())})
    assert 'parts' not in json.dumps(viewer('GET', '/api/_discovery/report')[1]['schemas'])
    assert viewer('GET', '/api/_discovery/' + part_name)[0] == 404


def test_a_read_only_row_does_not_advertise_writable_descendants(tmp_path):
    class Part(Child):
        permissions = {'editor': EVERY}
        text = Text(default='part')

    class Line(Child):
        permissions = {'editor': Rule(('read',))}
        text = Text(default='line')
        parts = Table(Part)

    class Report(Model):
        Meta = FiniteMeta
        permissions = {'editor': Rule(('read', 'update'))}
        lines = Table(Line)
    app = start(Database(tmp_path / 'permissions.sqlite3', Registry(Report)))
    admin = client(app)
    created = admin('POST', '/api/report', {'children': {'lines': [{'children': {'parts': [{'text': 'Before'}]}}]}})
    assert created[0] == 201, created[1]
    editor = add_user(app, 'editor')
    url = '/api/report/' + created[1]['id']
    current = editor('GET', url)
    line = current[1]['children']['lines'][0]
    change = {'children': {'lines': {'update': [{'id': line['id'], 'children': {'parts': {'update': [
        {'id': line['children']['parts'][0]['id'], 'text': 'After'}]}}}]}}}
    schema = Validator(editor('GET', '/api/_discovery/report')[1]['schemas']['update'])
    assert not schema.is_valid(change)
    assert editor('PATCH', url, change, headers={b'if-match': current[2][b'etag']})[0] == 403
    assert admin('GET', url)[1]['children']['lines'][0]['children']['parts'][0]['text'] == 'Before'
    echo = {'children': {'lines': [{'id': line['id']}]}}
    schema.validate(echo)
    assert editor('PATCH', url, echo, headers={b'if-match': current[2][b'etag']})[0] == 200

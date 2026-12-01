"""Playground projects over HTTP: child rows, moves, revisions, attachments and row and field rules on documents."""

import base64
from concurrent.futures import ThreadPoolExecutor
import json
from urllib.parse import urlencode

import pytest

from evlet import Policy, Rule
from examples.playground.models import Customer, Invoice, Project, ProjectTask, registry
from support import client, http


def test_the_record_page_saves_full_task_lists(secured):
    c = client(secured, 'editor')
    project = next(m for m in c('GET', '/api/schema')[1]['models'] if m['name'] == 'project')
    assert [(child['name'], child['row_changes']) for child in project['children']] == [('tasks', True)]
    status, created, _ = c('POST', '/api/project', {'title': 'Explore Evlet', 'children': {'tasks': [{'title': 'Read', 'done': False}]}})
    assert status == 201, created
    path, first = f"/api/project/{created['id']}", created['children']['tasks'][0]['id']
    assert c('PATCH', path, {'children': {'tasks': [{'id': first}, {'title': 'Try', 'done': False}]}})[0] == 200
    second = c('GET', path)[1]['children']['tasks'][1]['id']
    status, saved, _ = c('PATCH', path, {'children': {'tasks': [{'id': first, 'done': True}, {'id': second}, {'title': 'Ship', 'done': False}]}})
    assert status == 200, saved
    assert [(task['title'], task['done']) for task in saved['children']['tasks']] == [('Read', True), ('Try', False), ('Ship', False)]


def test_children_are_atomic_owned_and_follow_the_moves(secured):
    c = client(secured, 'editor')
    status, project, _ = c('POST', '/api/project', {'title': 'Work', 'children': {'tasks': [{'title': 'Build'}, {'title': 'Test'}]}})
    assert status == 201, project
    pid, path = project['id'], f"/api/project/{project['id']}"
    assert c('GET', '/api/projecttask')[0] == 404
    assert c('PATCH', path, {'docstate': 'done'})[0] == 422
    assert c('POST', path + '/moves/complete', {})[0] == 409
    assert c('POST', path + '/moves/start', {})[1]['docstate'] == 'active'
    assert c('POST', path + '/moves/start', {})[0] == 409
    assert c('POST', path + '/moves/complete', {})[0] == 422
    before = c('GET', path)[1]
    assert c('PATCH', path, {'title': 'Rollback', 'children': {'tasks': [{'title': ''}]}})[0] == 422
    assert c('GET', path)[1] == before
    other = c('POST', '/api/project', {'title': 'Other', 'children': {'tasks': [{'title': 'Other'}]}})[1]
    assert c('PATCH', path, {'children': {'tasks': [{'id': other['children']['tasks'][0]['id'], 'title': 'Hijack'}]}})[0] == 422
    # The owner link is the engine's: a row sent with another project's id still belongs to this project.
    assert c('PATCH', path, {'children': {'tasks': [{'title': 'Hijack', 'project': other['id']}]}})[0] in (200, 403, 422)
    assert [task['title'] for task in c('GET', f"/api/project/{other['id']}")[1]['children']['tasks']] == ['Other']
    tasks = c('GET', path)[1]['children']['tasks']
    assert c('PATCH', path, {'children': {'tasks': [{**task, 'done': True} for task in tasks]}})[0] == 200
    result = c('POST', path + '/moves/complete', {})[1]
    assert result['docstate'] == 'done' and result['progress'] == 100
    # A done project is locked, so it stays, with its tasks.
    assert c('DELETE', path)[0] == 409 and secured.database.count(ProjectTask, filters={'project': pid}) == len(tasks)


def test_stale_revisions_are_refused_and_a_document_write_needs_one(secured):
    c = client(secured)
    record = c('POST', '/api/project', {'title': 'Original', 'children': {'tasks': [{'title': 'Task'}]}})[1]
    path = f"/api/project/{record['id']}"
    revision = c('GET', path)[2][b'etag']
    assert c('PATCH', path, {'title': 'Changed'}, headers={b'if-match': revision})[0] == 200
    for method, suffix, body in (('PATCH', '', {'title': 'Stale'}), ('DELETE', '', None), ('POST', '/moves/start', {})):
        assert c(method, path + suffix, body, headers={b'if-match': revision})[0] == 409
    _, latest, headers = c('GET', path)
    assert latest['title'] == 'Changed' and latest['docstate'] == 'planned'
    # A change to a child row changes the parent's revision too.
    task = latest['children']['tasks'][0]
    assert c('PATCH', path, {'children': {'tasks': [{**task, 'done': True}]}}, headers={b'if-match': headers[b'etag']})[0] == 200
    assert c('PATCH', path, {'title': 'Child stale'}, headers={b'if-match': headers[b'etag']})[0] == 409
    assert http(secured, 'PATCH', path, {'title': 'No revision'}, cookie=c.cookie, csrf=c.csrf)[0] == 428


def test_concurrent_completion_commits_once(secured):
    with secured.database.transaction() as tx, tx.maintenance():
        project = tx.create(Project, title='Concurrent', docstate='active')
    secured.database.create(ProjectTask, project=project.id, title='Done', done=True)
    c = client(secured, 'editor')
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = sorted(executor.map(lambda _: c('POST', f'/api/project/{project.id}/moves/complete', {})[0], range(2)))
    # One completes; the other sees a changed record (its If-Match is stale) or a project already done.
    assert results[0] == 200 and results[1] in (409, 412)
    assert secured.database.get(Project, project.id).progress == 100


def test_deleting_a_project_removes_its_tasks(secured):
    with secured.database.transaction() as tx:
        project = tx.create(Project, title='Large')
        for index in range(100):
            tx.create(ProjectTask, project=project.id, title=f'Task {index}')
    assert client(secured)('DELETE', f'/api/project/{project.id}')[0] == 204
    assert secured.database.count(ProjectTask, filters={'project': project.id}) == 0


def test_child_and_attachment_limits(secured):
    c = client(secured, 'editor')
    assert c('POST', '/api/project', {'title': 'Too many', 'children': {'tasks': [{'title': str(i)} for i in range(101)]}})[0] == 422
    assert secured.database.count(Project) == 0
    path = f"/api/project/{c('POST', '/api/project', {'title': 'Files'})[1]['id']}/attachments"
    for i in range(10):
        assert c('POST', path, {'name': f'{i}.txt', 'content': 'YQ=='})[0] == 201
    assert c('POST', path, {'name': 'eleventh.txt', 'content': 'YQ=='})[0] == 422


def test_attachments_download_privately_and_go_with_their_record(secured):
    c = client(secured)
    project, other = c('POST', '/api/project', {'title': 'Files'})[1], c('POST', '/api/project', {'title': 'Other'})[1]
    path = f'/api/project/{project["id"]}'
    raw = b'<script>this must download, never render</script>'
    content = base64.b64encode(raw).decode()
    status, file, _ = c('POST', path + '/attachments', {'name': 'notes.html', 'content': content})
    assert status == 201
    download = path + f'/attachments/{file["id"]}'
    assert http(secured, 'GET', download)[0] == 401
    status, data, headers = c('GET', download)
    assert status == 200 and data == raw
    assert headers[b'content-type'] == b'application/octet-stream' and b'attachment' in headers[b'content-disposition']
    assert headers[b'content-security-policy'] == b"default-src 'none'; sandbox" and headers[b'x-content-type-options'] == b'nosniff'
    assert c('GET', f'/api/project/{other["id"]}/attachments/{file["id"]}')[0] == 404
    viewer = client(secured, 'viewer')
    assert viewer('GET', download)[0] == 200 and viewer('DELETE', download)[0] == 403
    for name, data in (('../escape', content), ('line\nname', content), ('bad', '%%%'), ('empty', ''),
                       ('large', base64.b64encode(b'x' * (1024 * 1024 + 1)).decode())):
        assert c('POST', path + '/attachments', {'name': name, 'content': data})[0] == 422
    assert c('DELETE', path)[0] == 204 and c('GET', download)[0] == 404
    with secured.database._connection() as db:
        assert db.execute('SELECT count(*) FROM evlet_attachments').fetchone()[0] == 0


def test_a_viewer_cannot_write_any_business_surface(secured):
    project = secured.database.create(Project, title='Private')
    c = client(secured, 'viewer')
    model = next(m for m in c('GET', '/api/schema')[1]['models'] if m['name'] == 'project')
    assert not any(model['permissions'].values()) and not model['actions']
    for method, path, body in (('POST', '/api/project', {'title': 'No'}), ('PATCH', f'/api/project/{project.id}', {'title': 'No'}),
                               ('DELETE', f'/api/project/{project.id}', {}), ('POST', f'/api/project/{project.id}/actions/start', {}),
                               ('POST', f'/api/project/{project.id}/attachments', {'name': 'a', 'content': 'YQ=='})):
        assert c(method, path, body)[0] == 403
    assert c('GET', f'/api/project/{project.id}')[0] == 200


def test_field_and_row_rules_cover_lists_search_detail_writes_and_links(secured):
    db = secured.database
    visible = db.create(Customer, customer_name='Visible', notes='secretphrase', active=True)
    hidden = db.create(Customer, customer_name='Hidden', active=False)
    invoice = db.create(Invoice, customer=hidden.id, reference='Restricted link', total='5.00')
    rule = Rule(('read', 'create', 'update'), read_fields=('customer_name', 'active'), write_fields=('customer_name', 'active'),
                scope=lambda user: {'active': True})
    secured.business.policy = Policy(registry, rules={('editor', Customer): rule, ('editor', Project): Rule(())})
    c = client(secured, 'editor')
    page = c('GET', '/api/customer?limit=1')[1]
    assert page['total'] == 1 and page['items'] == [{'id': str(visible.id), 'customer_name': 'Visible', 'active': True}]
    assert c('GET', '/api/customer?q=secretphrase')[1]['total'] == 0
    assert c('GET', f'/api/customer/{hidden.id}')[0] == 404
    assert c('GET', '/api/customer?' + urlencode({'filters': json.dumps({'active': False})}))[1]['total'] == 0
    for query in ({'filters': json.dumps({'notes': 'secretphrase'})}, {'order_by': 'notes'}, {'filters': json.dumps({'customer__name': 'Hidden'})}):
        assert c('GET', '/api/customer?' + urlencode(query))[0] == 403
    assert c('GET', f'/api/invoice/{invoice.id}')[1]['customer'] is None
    assert c('POST', '/api/invoice', {'customer': str(hidden.id), 'reference': 'Forbidden', 'total': '1.00'})[0] == 404
    etag = {b'if-match': c('GET', f'/api/customer/{visible.id}')[2][b'etag']}
    assert c('PATCH', f'/api/customer/{visible.id}', {'notes': 'override'}, headers=etag)[0] == 403
    assert c('PATCH', f'/api/customer/{visible.id}', {'active': False}, headers=etag)[0] == 404
    assert db.get(Customer, visible.id).active is True
    assert c('POST', '/api/customer', {'customer_name': 'Outside scope', 'active': False})[0] == 404
    assert db.count(Customer) == 2
    schema = c('GET', '/api/schema')[1]
    assert 'project' not in [m['name'] for m in schema['models']]
    assert [f['name'] for f in schema['models'][0]['fields']] == ['customer_name', 'active']


def test_scope_covers_moves_and_attachment_downloads(secured):
    c = client(secured, 'editor')
    path = f"/api/project/{c('POST', '/api/project', {'title': 'Scoped'})[1]['id']}"
    file = c('POST', path + '/attachments', {'name': 'a.txt', 'content': 'YQ=='})[1]
    secured.business.policy = Policy(registry, rules={('editor', Project): Rule(('read', 'create', 'update', 'delete'),
                                                                                scope=lambda user: {'title': 'Different'})})
    assert c('POST', path + '/moves/start', {})[0] == 404
    assert c('GET', path + '/attachments')[0] == 404
    assert c('GET', path + f'/attachments/{file["id"]}')[0] == 404
    assert c('DELETE', path + f'/attachments/{file["id"]}')[0] == 404


def test_hidden_child_rows_are_kept_and_the_parent_still_saves(secured):
    c = client(secured, 'editor')
    project = c('POST', '/api/project', {'title': 'Original', 'children': {'tasks': [{'title': 'Hidden'}]}})[1]
    secured.business.policy = Policy(registry, rules={('editor', ProjectTask): Rule(('read', 'create', 'update', 'delete'),
                                                                                    scope=lambda user: {'done': True})})
    path = f'/api/project/{project["id"]}'
    assert c('GET', path)[1]['children']['tasks'] == []
    assert c('PATCH', path, {'title': 'Attempt', 'children': {'tasks': []}})[0] == 200
    assert secured.database.get(Project, project['id']).title == 'Attempt' and secured.database.count(ProjectTask) == 1
    assert c('DELETE', path)[0] == 404


@pytest.mark.parametrize('value', ['not-an-id', 0, True, 2**63])
def test_an_invalid_link_is_a_field_error_and_changes_nothing(secured, value):
    customer = secured.database.create(Customer, customer_name='Review')
    invoice = secured.database.create(Invoice, customer=customer.id, reference='ORIGINAL', total='1.00')
    call = client(secured, 'editor')
    status, data, _ = call('POST', '/api/invoice', {'customer': value, 'reference': 'REVIEW', 'total': '1.00'})
    assert status == 422 and 'customer' in data['fields']
    url = f'/api/invoice/{invoice.id}'
    status, data, _ = call('PATCH', url, {'customer': value, 'reference': 'CHANGED'}, headers={b'if-match': call('GET', url)[2][b'etag']})
    assert status == 422 and 'customer' in data['fields']
    saved = secured.database.get(Invoice, invoice.id)
    assert (saved.reference, saved.customer) == ('ORIGINAL', customer.id)


@pytest.mark.parametrize('operation', ['create', 'delete'])
def test_child_rows_can_be_added_or_removed_without_update_permission(secured, operation):
    project = secured.database.create(Project, title='Keep parent')
    first = secured.database.create(ProjectTask, project=project.id, title='Keep first')
    second = secured.database.create(ProjectTask, project=project.id, title='Keep second')
    secured.business.policy = Policy(registry, rules={('editor', ProjectTask): Rule(('read', operation))})
    call = client(secured, 'editor')
    child = next(model for model in call('GET', '/api/schema')[1]['models'] if model['name'] == 'projecttask')
    assert child['permissions'] == {'create': operation == 'create', 'update': False, 'delete': operation == 'delete'}
    rows = [{'id': first.id}, {'id': second.id}, {'title': 'New child'}] if operation == 'create' else [{'id': second.id}]
    status, data, _ = call('PATCH', f'/api/project/{project.id}', {'children': {'tasks': rows}})
    assert status == 200, data
    assert [row['title'] for row in data['children']['tasks']] == (['Keep first', 'Keep second', 'New child'] if operation == 'create' else ['Keep second'])
    retained = [{'id': row['id']} for row in data['children']['tasks']]
    retained[0]['title'] = 'Forbidden update'
    assert call('PATCH', f'/api/project/{project.id}', {'title': 'Rollback parent', 'children': {'tasks': retained}})[0] == 403
    assert secured.database.get(Project, project.id).title == 'Keep parent'
    assert call('GET', f'/api/project/{project.id}')[1] == {key: value for key, value in data.items() if key != '_row_ids'}


def test_a_create_only_role_adds_rows_to_a_new_document(secured):
    secured.business.policy = Policy(registry, rules={('editor', ProjectTask): Rule(('read', 'create'))})
    status, data, _ = client(secured, 'editor')('POST', '/api/project', {'title': 'Can create', 'children': {'tasks': [{'title': 'New task'}]}})
    assert status == 201 and data['children']['tasks'][0]['title'] == 'New task'


def test_kept_rows_must_belong_to_the_record_and_its_scope(secured):
    project = secured.database.create(Project, title='Owned')
    other = secured.database.create(Project, title='Other')
    hidden = secured.database.create(ProjectTask, project=project.id, title='Hidden', done=False)
    foreign = secured.database.create(ProjectTask, project=other.id, title='Foreign', done=True)
    secured.business.policy = Policy(registry, rules={('editor', ProjectTask): Rule(('read', 'create'), scope=lambda user: {'done': True})})
    call = client(secured, 'editor')
    # A row outside the scope answers like a row of another record: neither is revealed.
    for row in (hidden, foreign):
        assert call('PATCH', f'/api/project/{project.id}', {'children': {'tasks': [{'id': row.id}]}})[0] == 422
    assert secured.database.count(ProjectTask) == 2

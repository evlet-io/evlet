"""instance_provision and instance_signin_link: Evlet Cloud makes a customer's instance on a production project with
signed requests, publishes its first website and signs the owner in once. The instance is a real `evlet serve`."""

import base64
from http.client import HTTPConnection
import json
from sqlite3 import connect
from urllib.parse import urlencode

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from evlet import qb
from evlet.cli import endpoint, oplog, signing
from evlet.cli.channel import ChannelError
from evlet.cli.project import set_project_hosting, set_project_mode
from evlet.controls import set_password_from_shell
from evlet.instances import read_instance, read_project
from support import PASSWORD, http
from support_cli import free_port

pytestmark = pytest.mark.slow
HOST = 'project.example.com'
PHOTO = bytes(range(256)) * 3000  # a picture larger than an ordinary request may be
CALL = {'name': 'blue_shop', 'apps': 'notes', 'host': 'blue-shop.example.com', 'email': 'owner@example.com',
        'site_host': 'blue-shop.example.org', 'files': json.dumps({'index.html': '<h1>Blue Shop</h1>', 'style.css': 'h1{color:blue}',
                                                                     'photo.jpg': {'base64': base64.b64encode(PHOTO).decode()}})}


@pytest.fixture
def cloud(flat):
    """call(method, tool, arguments): a signed request to the production endpoint of flat, its approval given."""
    private = Ed25519PrivateKey.generate()
    key = signing.key_text(private)
    endpoint.create(flat, host=HOST, port=8000)
    with pytest.raises(ValueError, match='two-step'):
        set_project_mode(flat, 'production')
    endpoint.save_settings(flat, {**endpoint.read_settings(flat), 'instances': {'acme': free_port()},
                                  'trusted_keys': [{'id': signing.key_id(key), 'key': key, 'label': 'Evlet Cloud'}]})
    assert set_project_mode(flat, 'production')
    set_project_hosting(flat, 'shared')
    served, runtime = endpoint.application(flat)
    runtime.app.initialize()

    def send(method, path, body=None):
        data = b'' if body is None else json.dumps(body).encode()
        header = signing.sign(private, kid=signing.key_id(key), aud=read_project(flat)['id'], method=method,
                              url=f'https://{HOST}{path}', body=data)
        return http(served, method, path, body=data, headers={b'authorization': header.encode(), b'host': HOST.encode()})[:2]

    def call(method, tool, arguments=None):
        path = '/api/_services/' + tool
        status, answer = send(method, path, None if method == 'GET' else arguments)
        if status == 202:
            assert send('POST', f'/api/_tools/approvals/{answer["approval"]["id"]}', {'approve': True})[0] == 200
            status, answer = send(method, path, arguments)
        return status, answer
    call.runtime, call.root = runtime, flat
    yield call
    runtime.wait()
    runtime.supervisor.stop_all()
    runtime.app.database.close()


def visit(port, path, host='blue-shop.example.com'):
    """(status, body, cookies) of a page as Caddy asks for it."""
    connection = HTTPConnection('127.0.0.1', port, timeout=30)
    connection.request('GET', path, headers={'Host': host, 'X-Forwarded-For': '203.0.113.9', 'X-Forwarded-Proto': 'https'})
    answer = connection.getresponse()
    try:
        return answer.status, answer.read().decode(), answer.headers.get('Set-Cookie', '')
    finally:
        connection.close()


def test_a_customers_instance_is_made_served_and_handed_over_once(cloud):
    # The app offers its contact form to websites; the first website may call it at once.
    (cloud.root / 'apps/notes/services').mkdir(exist_ok=True)
    (cloud.root / 'apps/notes/services/__init__.py').write_text('')
    (cloud.root / 'apps/notes/services/contact.py').write_text(
        "from evlet import api\nfrom ..models.item import NotesItem\n\n"
        "@api(permission=(NotesItem, 'read'), name='contact', public=True)\ndef contact(context, message: str):\n    return {'sent': True}\n")
    (cloud.root / 'apps/notes/frontends.py').write_text("from evlet import ApiScope\nsite = ApiScope('site', endpoints=('notes.contact',))\n")
    item = cloud.root / 'apps/notes/models/item.py'
    item.write_text(item.read_text().replace("permissions = {", "permissions = {'public': Rule(('read',)),", 1))
    status, started = cloud('POST', 'instance_provision', CALL)
    assert status == 200, started
    cloud.runtime.wait()
    found = oplog.operation(cloud.root, started['operation'])
    assert found['result'] == 'ok' and found['origin'] == 'cloud', (found.get('error') or '')[:3000]
    port = endpoint.instance_ports(cloud.root)['blue_shop']
    config = read_instance(cloud.root / 'instances/blue_shop')
    assert config.domain == 'blue-shop.example.com' and [str(item) for item in config.trusted_proxies] == ['127.0.0.1/32', '::1/128']

    status, answer = cloud('POST', 'instance_signin_link', {'instance': 'blue_shop'})
    assert status == 200 and answer['link'].startswith('https://blue-shop.example.com/_/signin?token='), answer
    token = answer['link'].split('token=')[1]
    assert token not in json.dumps(oplog.operation(cloud.root, answer['operation']))
    assert visit(port, '/_/signin?token=wrong')[0] == 403
    assert visit(port, '/_/signin?token=' + token, host='blue-shop.example.org')[0] in (403, 404)
    status, _, cookies = visit(port, '/_/signin?token=' + token)
    assert status == 302 and '__Host-evlet_session=' in cookies
    assert visit(port, '/_/signin?token=' + token)[0] == 403  # once

    # The website is published and waits for its DNS; the owner's address is kept.
    folder = cloud.root / 'instances/blue_shop'
    assert [path.read_text() for path in folder.glob('sites/website/releases/*/files/index.html')] == ['<h1>Blue Shop</h1>']
    assert [path.read_bytes() for path in folder.glob('sites/website/releases/*/files/photo.jpg')] == [PHOTO]
    with cloud.runtime.app.database._connection() as connection:  # the approval was for the whole call and keeps no copy of it
        kept = connection.run(qb.select('evlet_tool_approvals').order_by('id').limit(1)).one()
    assert len(kept['arguments']) < 1000 and 'characters)' in kept['arguments'] and len(kept['summary']) < 1000
    assert cloud.runtime.manage('blue_shop', 'GET', 'hosts')['hosts'][0]['host'] == 'blue-shop.example.org'
    assert cloud.runtime.manage('blue_shop', 'GET', 'sites')['sites'][0]['api'] == ['notes.site']
    # Once the owner has a password, Cloud can sign nobody in.
    set_password_from_shell(folder / 'data/database.sqlite3', 'admin', PASSWORD)
    _, refused = cloud('POST', 'instance_signin_link', {'instance': 'blue_shop'})
    assert refused['result'] == 'failed' and 'already chosen' in refused['error']
    with pytest.raises(ChannelError, match='already chosen'):
        cloud.runtime.manage('blue_shop', 'POST', 'provision', {'email': 'other@example.com'})

    # Cloud still changes the website for its customer, until the owner turns that off.
    of = {'instance': 'blue_shop', 'site': 'website'}
    by = {**of, 'by': 'owner@example.com'}
    read = lambda **more: cloud('GET', 'hosted_site_read?' + urlencode({**of, **more}))
    status, answer = read()
    assert status == 200 and [item['path'] for item in answer['files']] == ['index.html', 'photo.jpg', 'style.css'] and len(answer['releases']) == 1
    assert read(path='index.html')[1]['text'] == '<h1>Blue Shop</h1>' and read(path='photo.jpg')[1]['text'] is None
    assert read(path='../config.py')[0] == 422
    files = json.dumps({'index.html': '<h1>New</h1>', 'dot.png': {'base64': 'iVBORw0KGgo='}})
    assert cloud('POST', 'hosted_site_write', {**by, 'files': files, 'delete': '["photo.jpg"]'})[1]['result'] == 'ok'
    first = answer['releases'][0]['release']
    _, published = cloud('POST', 'hosted_site_publish', {**by, 'note': 'A new heading'})
    assert published['result'] == 'ok' and published['published_by'] == 'project (owner@example.com)' and published['release'] != first, published
    assert cloud('POST', 'hosted_site_rollback', by)[1]['release'] == first
    assert cloud('POST', 'site_publish', of)[0] == 403  # the develop tools stay closed in production
    with connect(folder / 'data/database.sqlite3') as connection:
        connection.execute("DELETE FROM evlet_overrides WHERE key='sites.hosting'")
        connection.execute("UPDATE evlet_config SET version=version+1")
    status, answer = read(path='index.html')
    assert status == 403 and 'sites.hosting' in answer['error']
    _, refused = cloud('POST', 'hosted_site_publish', by)
    assert refused['result'] == 'failed' and 'sites.hosting' in refused['error']


def test_wrong_requests_are_refused_and_an_unfinished_instance_is_taken_away(cloud, monkeypatch):
    for change, field in (({'name': 'acme'}, 'name'), ({'name': '../x'}, 'name'), ({'apps': 'nothing'}, 'apps'), ({'apps': ''}, 'apps'),
                          ({'host': ''}, 'host'), ({'files': '{}'}, 'files'),
                          ({'files': '{"index.html": {"base64": "?"}}'}, 'files'), ({'files': '{"index.html": 5}'}, 'files')):
        status, answer = cloud('POST', 'instance_provision', {**CALL, **change})
        assert status == 422 and field in json.dumps(answer), (change, answer)
    monkeypatch.setattr(cloud.runtime, 'healthy', lambda name: False)
    _, started = cloud('POST', 'instance_provision', CALL)
    cloud.runtime.wait()
    found = oplog.operation(cloud.root, started['operation'])
    assert found['result'] == 'failed' and 'did not answer' in found['error']
    assert not (cloud.root / 'instances/blue_shop').exists() and 'blue_shop' not in cloud.runtime.supervisor.children

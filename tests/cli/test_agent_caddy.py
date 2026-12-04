"""Caddy under the server agent (evlet/cli/agent_caddy.py, docs/operations/server-agent.md#caddy).

The agent is Caddy's only writer, through the admin API on a Unix socket: the fake admin API of tests/caddy_fake.py
listens on one. The last test runs `evlet agent` with two public projects, each with two instances, all real
processes: both projects' routes reach Caddy through the agent, its one TLS ask answers for both, and the agent refuses
a project that claims the other's host, an upstream outside its port range, or a handler it does not push.
"""

import functools
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from caddy_fake import FakeCaddy, caddyfile_config
from evlet.cli import agent, agent_caddy, caddy, core, endpoint, proxy
from evlet.cli.instance import create_instance, set_domain
from evlet.cli.project import atomic_json
from evlet.instances import read_project
from support import PASSWORD
from support_cli import SUBPROCESS_ENV, copy_project, free_port, healthy, stop_process, template, until, write_site

AGENT_HOST = 'agent.example.com'
HERE = [(2, 1, 6, '', ('203.0.113.7', 0))]


def objects(project_id, ports=(10000, 10099), hosts=('erp.acme.com',), port=10001):
    return caddy.objects(project_id, {'acme': (port, [{'host': host, 'sub': False, 'public': True} for host in hosts])})


def test_the_agent_pushes_only_what_belongs_to_the_project():
    route, policy = objects('01abc')
    assert agent_caddy.check('01abc', [10000, 10099], route, policy, taken={}) == {'erp.acme.com'}
    refusals = {
        'another project': (route, policy, {'erp.acme.com': 'books'}),
        'out of range': (*objects('01abc', port=10100), {}),
        'other id': (*objects('01xyz'), {}),
    }
    for reason, (sent_route, sent_policy, taken) in refusals.items():
        with pytest.raises(agent_caddy.Refused):
            agent_caddy.check('01abc', [10000, 10099], sent_route, sent_policy, taken=taken)
    files = json.loads(json.dumps(route).replace('"reverse_proxy"', '"file_server"'))
    with pytest.raises(agent_caddy.Refused, match='file_server'):
        agent_caddy.check('01abc', [10000, 10099], files, policy, taken={})
    elsewhere = json.loads(json.dumps(route).replace('"upstreams"', '"transport": {"protocol": "http"}, "upstreams"'))
    with pytest.raises(agent_caddy.Refused, match='with options'):
        agent_caddy.check('01abc', [10000, 10099], elsewhere, policy, taken={})
    sneaky = json.loads(json.dumps(route))
    sneaky['handle'][0]['routes'][0]['match'][0]['host'].append('bank.example.com')
    with pytest.raises(agent_caddy.Refused, match='bank.example.com'):
        agent_caddy.check('01abc', [10000, 10099], sneaky, policy, taken={})
    with pytest.raises(agent_caddy.Refused, match='exactly'):
        agent_caddy.check('01abc', [10000, 10099], route, {**policy, 'subjects': ['erp.acme.com', 'more.example.com']}, taken={})
    assert agent_caddy.check('01abc', [10000, 10099], None, None, taken={}) == set()


@pytest.fixture
def short():
    """A short folder for Unix sockets (macOS allows 104 bytes in a socket path)."""
    folder = Path(tempfile.mkdtemp(prefix='ev', dir='/tmp'))
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def test_the_admin_client_speaks_over_a_unix_socket(short):
    fake = FakeCaddy(caddyfile_config(AGENT_HOST), unix=short / 'admin.sock')
    try:
        assert caddy.admin_address({'caddy_admin': fake.url}, sockets=True) == fake.url
        admin = caddy.Admin(fake.url)
        route, policy = objects('01abc')
        caddy.push(admin, '01abc', route, policy)
        assert fake.object('evlet-01abc')['match'] == [{'host': ['erp.acme.com']}] and admin.has('evlet-01abc')
    finally:
        fake.close()
    with pytest.raises(ValueError, match='ABSOLUTE'):
        caddy.admin_address({'caddy_admin': 'unix//'}, sockets=True)


def test_setup_on_a_server_points_the_ask_and_the_admin_socket_at_the_agent(tmp_path):
    root = tmp_path / 'agent'
    lines = []
    agent.setup(root, host=AGENT_HOST, password=PASSWORD, account='evlet', out=lines.append)
    options = (root / 'deploy/evlet-global.caddy').read_text()
    assert 'admin unix//run/evlet/caddy-admin.sock|0660' in options and 'ask http://127.0.0.1:7990/_/tls-allowed' in options
    assert (root / 'deploy/evlet-agent.tmpfiles').read_text() == 'd /run/evlet 2750 caddy evlet -\n'
    assert any('systemd-tmpfiles --create' in line for line in lines)
    assert agent.caddy_address(agent.read_settings(root)) == agent_caddy.DEFAULT_ADMIN


def renamed(root):
    """The sites of test_caddy.py under other names, for a second project on the same server."""
    for name, old, new in (('acme', 'erp.acme.com', 'erp.books.com'), ('beta', 'beta.example.com', 'beta.books.com')):
        config = root / 'instances' / name / 'config.py'
        config.write_text(config.read_text().replace(f"domain='{old}'", f"domain='{new}'"))
    (root / 'instances/acme/routes.py').write_text('from evlet import Host\n\nhosts = (\n    Host("www.erp.books.com", root="notes.www"),\n)\n')


def two_sites(root):
    write_site(root)
    set_domain(root, 'acme', 'erp.acme.com')
    core.install_app(root, 'acme', 'notes', trust=True)
    (root / 'instances/acme/routes.py').write_text('from evlet import Host\n\nhosts = (\n    Host("www.erp.acme.com", root="notes.www"),\n)\n')
    create_instance(root, 'beta')
    set_domain(root, 'beta', 'beta.example.com')
    core.install_app(root, 'beta', 'notes', trust=True)


@pytest.fixture(scope='module')
def _sites(tmp_path_factory):
    return template(tmp_path_factory, 'agent-sites', prepare=two_sites)


def public_project(root, source, name, host):
    from evlet.identity import new_id
    path = copy_project(source, root / 'projects' / name)
    atomic_json(path / 'project.json', {**json.loads((path / 'project.json').read_text()), 'id': str(new_id())})
    endpoint.create(path, host=host)
    endpoint.set_owner_password(path, PASSWORD)
    atomic_json(path / 'project.json', {**read_project(path), 'mode': 'production'})
    return path


def routed(fake, object_id):
    route = fake.object(object_id)
    return route and {item['handle'][0]['routes'][-1]['handle'][0]['upstreams'][0]['dial']: item['match'][0]['host']
                      for item in route['handle'][0]['routes']}


def ask(port, domain):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f'http://127.0.0.1:{port}/_/tls-allowed?domain={domain}', timeout=30) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def relay(port, project, body, token=None):
    """POST a project's Caddy objects to the agent, as the project's endpoint does."""
    token = token or endpoint.control_token(project)
    request = urllib.request.Request(f'http://127.0.0.1:{port}/_/agent/project/caddy', method='POST',
                                     data=json.dumps({'project': project.name, **body}).encode(),
                                     headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=30) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b'{}')


@pytest.mark.slow
def test_two_public_projects_on_one_server_through_the_agent(tmp_path, short, _sites, monkeypatch):
    monkeypatch.setattr(proxy, 'check', functools.partial(proxy.check, resolve=lambda host, port, proto: HERE))
    port = free_port()
    fake = FakeCaddy(caddyfile_config(AGENT_HOST, port), unix=short / 'admin.sock')
    root = tmp_path / 'agent'
    agent.setup(root, host=AGENT_HOST, password=PASSWORD, out=lambda line: None)
    first = 20000 + free_port() % 400 * 100
    agent.save_settings(root, {**agent.read_settings(root), 'port': port, 'caddy_admin': fake.url, 'first_project_port': first})
    shop = public_project(root, _sites, 'shop', 'shop.p.example.com')
    books = public_project(root, _sites, 'books', 'books.p.example.com')
    renamed(books)
    shop_id, books_id = read_project(shop)['id'], read_project(books)['id']
    agent_id = agent.read_settings(root)['id']
    process = subprocess.Popen([sys.executable, '-m', 'evlet', 'agent', '--root', str(root)], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, env=SUBPROCESS_ENV, start_new_session=True)
    try:
        until(lambda: healthy(port, AGENT_HOST), 60)
        shop_routes = until(lambda: (found := routed(fake, f'evlet-{shop_id}')) and len(found) == 2 and found, 120)
        books_routes = until(lambda: (found := routed(fake, f'evlet-{books_id}')) and len(found) == 2 and found, 120)
        ranges = {path.name: endpoint.read_settings(path)["ports"] for path in (shop, books)}
        assert sorted(hosts for value in shop_routes.values() for hosts in value) == ['beta.example.com', 'erp.acme.com', 'www.erp.acme.com']
        assert sorted(hosts for value in books_routes.values() for hosts in value) == ['beta.books.com', 'erp.books.com', 'www.erp.books.com']
        for name, found in (('shop', shop_routes), ('books', books_routes)):
            assert all(ranges[name][0] < int(dial.split(':')[1]) <= ranges[name][1] for dial in found)
        # The agent's own route: each project's endpoint host to its endpoint.
        endpoints = until(lambda: (found := routed(fake, f'evlet-agent-{agent_id}')) and len(found) == 2 and found, 60)
        assert endpoints == {f'127.0.0.1:{ranges["shop"][0]}': ['shop.p.example.com'],
                             f'127.0.0.1:{ranges["books"][0]}': ['books.p.example.com']}
        # The one ask, for the whole server.
        for domain in (AGENT_HOST, 'shop.p.example.com', 'books.p.example.com', 'erp.acme.com', 'www.erp.books.com', 'beta.books.com'):
            assert ask(port, domain) == 200, domain
        for domain in ('evil.example.com', 'books.example.com', ''):
            assert ask(port, domain) == 404, domain
        # A project may push only its own hosts, its own ports and the handlers the agent knows.
        books_route, books_policy = fake.object(f'evlet-{books_id}'), fake.object(f'evlet-{books_id}-tls')
        stolen = json.loads(json.dumps(books_route).replace('erp.books.com', 'erp.acme.com'))
        stolen_policy = {**books_policy, 'subjects': sorted(json.loads(json.dumps(books_policy['subjects']).replace('erp.books.com', 'erp.acme.com')))}
        status, answer = relay(port, books, {'route': stolen, 'policy': stolen_policy})
        assert status == 409 and 'erp.acme.com (shop)' in answer['error']
        status, answer = relay(port, books, {'route': {**books_route, 'match': [{'host': ['shop.p.example.com']}]},
                                             'policy': {**books_policy, 'subjects': ['shop.p.example.com']}})
        assert status == 409
        outside = json.loads(json.dumps(books_route).replace(f'127.0.0.1:{ranges["books"][0] + 1}', f'127.0.0.1:{ranges["shop"][0] + 1}'))
        status, answer = relay(port, books, {'route': outside, 'policy': books_policy})
        assert status == 409 and 'not in this project' in answer['error']
        assert relay(port, books, {'route': books_route, 'policy': books_policy}, token=endpoint.control_token(shop))[0] == 404
        assert fake.object(f'evlet-{books_id}') == books_route  # nothing refused reached Caddy
        status = agent.ask_running(root, '/_/agent/control/status')
        assert status['caddy']['state'] == 'ok' and status['caddy']['projects'] == {'books': 3, 'shop': 3}
        for path in (shop, books):
            assert agent.project_call(path, 'GET', 'status')['caddy']['state'] == 'ok'
    finally:
        output = stop_process(process)
        fake.close()
    assert 'Refused the Caddy routes of project books' in output

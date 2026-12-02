"""Caddy through its admin API for a project endpoint (evlet/cli/caddy.py, docs/operations/project-endpoint.md#caddy).

The admin API is a fake (tests/caddy_fake.py): a real HTTP server holding a config tree with Caddy's traversal rules.
The last test runs the endpoint's supervisor and Caddy push in this process, with short intervals, over two instances
that are real `evlet serve` processes answering from their own route tables.
"""

import functools
import json
import logging
import socket

import pytest

from caddy_fake import FakeCaddy, caddyfile_config
from evlet.cli import caddy, core, endpoint, proxy
from evlet.cli.instance import create_instance, set_domain
from evlet.cli.main import main
from evlet.cli.project import atomic_json
from evlet.instances import read_project
from support import http
from support_cli import copy_project, free_port, runtime, template, until, write_site

ENDPOINT_HOST = 'project.example.com'
HERE = [(2, 1, 6, '', ('203.0.113.7', 0))]


@pytest.fixture
def fake():
    server = FakeCaddy(caddyfile_config(ENDPOINT_HOST))
    yield server
    server.close()


def two_sites(root):
    """acme with a routes.py sub-host and beta with its primary host only, both serving the notes app."""
    write_site(root)
    set_domain(root, 'acme', 'erp.acme.com')
    core.install_app(root, 'acme', 'notes', trust=True)
    (root / 'instances/acme/routes.py').write_text('from evlet import Host\n\nhosts = (\n    Host("www.erp.acme.com", root="notes.www"),\n)\n')
    create_instance(root, 'beta')
    set_domain(root, 'beta', 'beta.example.com')
    core.install_app(root, 'beta', 'notes', trust=True)


@pytest.fixture(scope='module')
def _sites(tmp_path_factory):
    return template(tmp_path_factory, 'sites', prepare=two_sites)


@pytest.fixture
def sites(tmp_path, monkeypatch, _sites):
    monkeypatch.setattr(proxy, 'check', functools.partial(proxy.check, resolve=lambda host, port, proto: HERE))
    return copy_project(_sites, tmp_path / 'project')


def managed(root, name='acme'):
    from evlet.cli.channel import token
    return {b'authorization': f'Bearer {token(root, name)}'.encode()}


def add_live_host(root, monkeypatch, answers):
    with monkeypatch.context() as dns:
        dns.setattr(socket, 'getaddrinfo', lambda host, port, *options, **named: answers)
        main(['host', 'add', 'acme', 'shop.acme.com', '--root', 'notes.www', '--live', '--ip', '203.0.113.7', '--project', str(root)])


# ---------- the objects pushed ----------

def test_the_route_sends_each_instance_its_hosts_with_the_proxy_file_refusals():
    route, policy = caddy.objects('01hc1sd9vc1ye', {
        'beta': (8001, [{'host': 'beta.example.com', 'sub': False, 'public': False}]),
        'acme': (8000, [{'host': 'erp.acme.com', 'sub': False, 'public': False},
                        {'host': 'www.erp.acme.com', 'sub': True, 'public': True},
                        {'host': 'portal.acme.com', 'sub': True, 'public': False}]),
        'empty': (8002, []),
    })
    assert route['@id'] == 'evlet-01hc1sd9vc1ye' and policy == {
        '@id': 'evlet-01hc1sd9vc1ye-tls', 'on_demand': True,
        'subjects': ['beta.example.com', 'erp.acme.com', 'portal.acme.com', 'www.erp.acme.com']}
    assert route['match'] == [{'host': policy['subjects']}]
    acme, beta = route['handle'][0]['routes']
    assert acme['match'] == [{'host': ['erp.acme.com', 'www.erp.acme.com', 'portal.acme.com']}]
    inner = acme['handle'][0]['routes']
    assert inner[0]['handle'][0]['response']['set']['Strict-Transport-Security'] == ['max-age=31536000']
    # /_/ is refused but for the public framework paths, as in the evlet proxy Caddy file.
    assert inner[1]['match'][0]['path'] == ['/_/*'] and '/_/mcp' in inner[1]['match'][0]['not'][0]['path']
    # Controls and Docs only on the primary host; a public sub-host has nothing to refuse (Evlet 404s every path).
    assert inner[2]['match'][0]['host'] == ['portal.acme.com'] and 'controls|docs' in inner[2]['match'][0]['path_regexp']['pattern']
    assert inner[-1]['handle'] == [{'handler': 'reverse_proxy', 'upstreams': [{'dial': '127.0.0.1:8000'}]}]
    assert beta['handle'][0]['routes'][-1]['handle'][0]['upstreams'] == [{'dial': '127.0.0.1:8001'}]
    assert caddy.objects('x', {'empty': (8002, [])}) == (None, None)


@pytest.mark.parametrize('value', ['https://localhost:2019', 'http://10.0.0.5:2019', 'http://localhost:2019/config', 'unix//run/caddy.sock', 7])
def test_the_admin_api_must_be_on_loopback(value):
    with pytest.raises(ValueError, match='on this machine'):
        caddy.admin_address({'host': ENDPOINT_HOST, 'caddy_admin': value})


def test_the_admin_address_defaults_to_localhost_with_a_public_host_only():
    assert caddy.admin_address({'host': ENDPOINT_HOST}) == 'http://localhost:2019'
    assert caddy.admin_address({'host': None}) is None
    assert caddy.admin_address({'host': ENDPOINT_HOST, 'caddy_admin': None}) is None
    assert caddy.admin_address({'host': None, 'caddy_admin': 'http://127.0.0.1:2020/'}) == 'http://127.0.0.1:2020'


def test_push_touches_only_its_own_objects(fake):
    before = json.loads(json.dumps(fake.config))
    route, policy = caddy.objects('p1', {'acme': (8000, [{'host': 'erp.acme.com', 'sub': False, 'public': False}])})
    admin = caddy.Admin(fake.url)
    caddy.push(admin, 'p1', route, policy)
    routes = fake.config['apps']['http']['servers']['srv0']['routes']
    assert routes[0]['@id'] == 'evlet-p1' and routes[1:] == before['apps']['http']['servers']['srv0']['routes']
    assert fake.config['apps']['tls']['automation']['policies'] == [policy]
    assert fake.config['apps']['tls']['automation']['on_demand'] == before['apps']['tls']['automation']['on_demand']
    # Again with another host: replaced in place, through its @id.
    route2, policy2 = caddy.objects('p1', {'acme': (8000, [{'host': 'erp2.acme.com', 'sub': False, 'public': False}])})
    caddy.push(admin, 'p1', route2, policy2, previous=policy)
    assert [request[:2] for request in fake.writes()[-3:]] == [('PATCH', '/id/evlet-p1-tls'), ('PATCH', '/id/evlet-p1'), ('PATCH', '/id/evlet-p1-tls')]
    # While the route moves, the policy covers the old and the new hosts, so neither is managed outside the ask.
    assert fake.writes()[-3][2]['subjects'] == ['erp.acme.com', 'erp2.acme.com']
    assert fake.object('evlet-p1') == route2 and fake.object('evlet-p1-tls') == policy2
    # No hosts: both objects go, the rest stays.
    caddy.push(admin, 'p1', None, None)
    assert fake.object('evlet-p1') is None and fake.object('evlet-p1-tls') is None
    assert fake.config['apps']['http']['servers']['srv0']['routes'] == before['apps']['http']['servers']['srv0']['routes']
    writes = len(fake.writes())
    caddy.push(admin, 'p1', None, None)
    assert len(fake.writes()) == writes  # nothing of its own left: nothing to delete
    assert all(path.startswith('/id/evlet-p1') or path.startswith(('/config/apps/tls/automation', '/config/apps/http/servers'))
               for _, path, _ in fake.requests)



def test_a_host_that_moved_goes_to_the_running_instance_not_the_restarting_ones_last_list(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from evlet.cli.supervisor import Child
    alpha, beta = Child('alpha', 8001), Child('beta', 8002)
    alpha.wanted = beta.wanted = True
    beta.process = SimpleNamespace(poll=lambda: None)  # running; alpha restarts and keeps its last list
    sync = caddy.CaddySync(SimpleNamespace(root=Path('.'), children={'alpha': alpha, 'beta': beta}), 'p', 'http://127.0.0.1:2019')
    entry = {'host': 'shop.acme.com', 'sub': True, 'public': True}
    sync.known['alpha'] = [entry, {**entry, 'host': 'alpha.acme.com'}]
    monkeypatch.setattr(caddy, 'served_hosts', lambda root, name, port: [entry])
    collected = sync.collect()
    assert [item['host'] for item in collected['alpha'][1]] == ['alpha.acme.com']
    assert [item['host'] for item in collected['beta'][1]] == ['shop.acme.com']

def test_push_says_what_to_do_when_caddy_has_no_https_server_or_does_not_answer():
    server = FakeCaddy({'apps': {}})
    try:
        route, policy = caddy.objects('p1', {'acme': (8000, [{'host': 'erp.acme.com', 'sub': False, 'public': False}])})
        with pytest.raises(caddy.AdminError, match='no HTTP server. Load the base config first'):
            caddy.push(caddy.Admin(server.url), 'p1', route, policy)
    finally:
        server.close()
    server = FakeCaddy({'apps': {'http': {'servers': {'srv0': {'listen': [':80'], 'routes': []}}}}})
    try:
        with pytest.raises(caddy.AdminError, match='no server that listens on :443'):
            caddy.push(caddy.Admin(server.url), 'p1', route, policy)
    finally:
        server.close()
    with pytest.raises(caddy.AdminError, match='does not answer'):
        caddy.Admin(f'http://127.0.0.1:{free_port()}', timeout=1).get('/config/')


def test_the_ask_answers_the_endpoint_host_without_asking_an_instance():
    class Nobody:
        children = {}
    assert caddy.allowed(Nobody, ENDPOINT_HOST, ENDPOINT_HOST)
    assert not caddy.allowed(Nobody, ENDPOINT_HOST, 'other.example.com') and not caddy.allowed(Nobody, ENDPOINT_HOST, '')


# ---------- the base config and a project without an endpoint ----------

def test_evlet_proxy_endpoint_prints_the_one_time_global_options(sites, capsys):
    with pytest.raises(SystemExit):
        main(['--project', str(sites), 'proxy', '--endpoint', '--caddy'])
    assert 'This project has no endpoint' in capsys.readouterr().err
    endpoint.create(sites, host=ENDPOINT_HOST, port=7999)
    main(['--project', str(sites), 'proxy', '--endpoint', '--caddy'])
    text = capsys.readouterr().out
    assert '\tadmin localhost:2019\n' in text and 'ask http://127.0.0.1:7999/_/tls-allowed' in text and 'strict_sni_host on' in text
    # An instance's own file still prints, with a note that the endpoint routes it.
    main(['--project', str(sites), 'proxy', 'acme', '--caddy'])
    assert 'evlet proxy --endpoint --caddy' in capsys.readouterr().err
    # The global options file of evlet setup --host and evlet host add --apply is the same base config.
    assert caddy.global_options(sites) == text


def test_without_an_endpoint_nothing_talks_to_the_admin_api_and_hosts_are_listed_on_loopback(sites, fake, monkeypatch, capsys):
    monkeypatch.setattr(caddy, 'DEFAULT_ADMIN', fake.url)
    add_live_host(sites, monkeypatch, HERE)
    main(['proxy', 'acme', '--caddy', '--project', str(sites)])
    out = capsys.readouterr()
    assert 'shop.acme.com {' in out.out and 'admin' not in out.out and 'evlet proxy --endpoint' not in out.err
    assert caddy.global_options(sites) == proxy.GLOBAL_OPTIONS
    app = runtime(sites)
    try:
        status, body, _ = http(app, 'GET', '/_/manage/hosts/served', headers=managed(sites))
        assert status == 200 and body['hosts'] == [{'host': 'erp.acme.com', 'sub': False, 'public': False},
                                                   {'host': 'www.erp.acme.com', 'sub': True, 'public': True},
                                                   {'host': 'shop.acme.com', 'sub': True, 'public': True}]
        assert http(app, 'GET', '/_/tls-allowed?domain=shop.acme.com')[0] == 200
        assert http(app, 'GET', '/_/manage/hosts/served', headers=managed(sites), client='203.0.113.9')[0] == 404
        assert http(app, 'GET', '/_/manage/hosts/served')[0] == 404  # no token
        assert http(app, 'GET', '/_/hosts')[0] == 404  # folded into the management channel
    finally:
        app.database.close()
    assert fake.requests == []


# ---------- the endpoint, two instances and Caddy ----------

def routed(fake, project_id):
    """{upstream: hosts} of the route Caddy holds for the project."""
    route = fake.object(f'evlet-{project_id}')
    return route and {item['handle'][0]['routes'][-1]['handle'][0]['upstreams'][0]['dial']: item['match'][0]['host']
                      for item in route['handle'][0]['routes']}


@pytest.fixture
def production(sites, fake):
    """The endpoint of sites in production, in this process, pushing to the fake admin API every 50 ms; its
    instances are real evlet serve processes."""
    ports = {'acme': free_port(), 'beta': free_port()}
    endpoint.create(sites, host=ENDPOINT_HOST, port=free_port())
    endpoint.save_settings(sites, {**endpoint.read_settings(sites), 'instances': ports, 'caddy_admin': fake.url})
    atomic_json(sites / 'project.json', {**read_project(sites), 'mode': 'production'})
    served, runtime = endpoint.application(sites)
    runtime.supervisor.poll = 0.05
    runtime.caddy.poll, runtime.caddy.verify, runtime.caddy.backoff = 0.05, 0.2, (0.2,)
    runtime.supervisor.start_all()
    runtime.caddy.start()
    yield served, runtime, ports
    runtime.caddy.stop()
    runtime.supervisor.stop_all()
    runtime.app.database.close()


@pytest.mark.slow
def test_the_endpoint_pushes_both_instances_follows_a_host_and_answers_the_one_ask(sites, fake, production, monkeypatch, capsys, caplog):
    served, runtime, ports = production
    project_id = read_project(sites)['id']
    acme, beta = (f'127.0.0.1:{ports[name]}' for name in ('acme', 'beta'))

    def ask(domain):
        return http(served, 'GET', '/_/tls-allowed?domain=' + domain)[0]
    # A host from data, pending: not served, so neither routed nor allowed.
    add_live_host(sites, monkeypatch, [])
    hosts = until(lambda: (found := routed(fake, project_id)) and len(found) == 2 and found, seconds=60)
    assert hosts == {acme: ['erp.acme.com', 'www.erp.acme.com'], beta: ['beta.example.com']}
    policy = fake.object(f'evlet-{project_id}-tls')
    assert policy['on_demand'] and policy['subjects'] == ['beta.example.com', 'erp.acme.com', 'www.erp.acme.com']
    until(lambda: runtime.caddy.status()['state'] == 'ok' and runtime.caddy.status()['hosts'] == 3)
    # Caddy's own route for the endpoint's site is still there, after Evlet's.
    assert fake.config['apps']['http']['servers']['srv0']['routes'][1]['match'] == [{'host': [ENDPOINT_HOST]}]
    # The one ask: the endpoint's host and every host of every instance; nothing else, nor the pending host.
    for domain in (ENDPOINT_HOST, 'erp.acme.com', 'www.erp.acme.com', 'beta.example.com'):
        assert ask(domain) == 200, domain
    for domain in ('shop.acme.com', 'evil.example.com', ''):
        assert ask(domain) == 404, domain
    assert http(served, 'GET', '/_/tls-allowed?domain=erp.acme.com', client='203.0.113.9')[0] == 404
    # The host becomes active: the running instance serves it, the endpoint routes and allows it.
    with monkeypatch.context() as dns:
        dns.setattr(socket, 'getaddrinfo', lambda host, port, *options, **named: HERE)
        main(['host', 'check', 'acme', '--ip', '203.0.113.7', '--project', str(sites)])
    assert 'active' in capsys.readouterr().out
    until(lambda: 'shop.acme.com' in (routed(fake, project_id) or {}).get(acme, ()))
    assert ask('shop.acme.com') == 200 and 'shop.acme.com' in fake.object(f'evlet-{project_id}-tls')['subjects']
    # Caddy reloads its Caddyfile and drops the route: the endpoint puts it back.
    with fake.lock:
        fake.config['apps']['http']['servers']['srv0']['routes'].pop(0)
    until(lambda: routed(fake, project_id))
    # Caddy refuses loads: the endpoint keeps the last good config, says so and tries again.
    fake.refusing, before = True, len(fake.writes())
    with caplog.at_level(logging.WARNING, logger='evlet.caddy'):
        main(['host', 'disable', 'acme', 'shop.acme.com', '--project', str(sites)])
        until(lambda: len(fake.writes()) > before + 1)
        # The status changes once the endpoint has handled the refusal, just after Caddy answered.
        until(lambda: 'trying again in' in (runtime.caddy.status()['error'] or ''))
    assert 'trying again in' in caplog.text
    assert ask('erp.acme.com') == 200 and 'shop.acme.com' in routed(fake, project_id)[acme]
    fake.refusing = False
    until(lambda: 'shop.acme.com' not in routed(fake, project_id)[acme])
    until(lambda: runtime.caddy.status()['state'] == 'ok')

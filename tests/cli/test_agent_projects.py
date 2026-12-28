"""The agent's project tools (evlet/cli/agent_tools.py, docs/operations/server-agent.md#the-agents-tools): create, start,
stop and restart projects, versions and the agent upgrade, with approvals, all called the way Evlet Cloud calls them:
signed requests. The project endpoints and their instances are real processes; the agent's Application runs in this
process. Run with -s to see the session as Cloud sees it."""

import json
import random
import time
import urllib.error
import urllib.request

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from evlet.cli import agent, agent_tools, signing
from support import http
from support_cli import healthy, until

pytestmark = pytest.mark.slow

HOST = b'127.0.0.1:8000'


@pytest.fixture
def cloud():
    return Ed25519PrivateKey.generate()


@pytest.fixture
def served(tmp_path, cloud):
    root = tmp_path / 'agent'
    agent.setup(root, pub_key=signing.key_text(cloud), out=lambda line: None)
    agent.save_settings(root, {**agent.read_settings(root), 'port': 8000, 'first_project_port': random.randrange(20000, 60000, 1000),
                               'sources': ['https://git.example.com/acme/']})
    app, runtime = agent.application(root, link=False)
    runtime.app.initialize()
    runtime.supervisor.poll = 0.05
    runtime.started()
    yield app, runtime
    runtime.wait()
    runtime.stopping()
    runtime.app.database.close()


class Cloud:
    """Evlet Cloud's side: every call signed, approvals answered after 'the person in Cloud' confirmed."""

    def __init__(self, private, app, audience):
        self.private, self.app, self.audience = private, app, audience
        self.kid = signing.key_id(signing.key_text(private))

    def call(self, method, path, body=None):
        data = b'' if body is None else json.dumps(body).encode()
        header = signing.sign(self.private, kid=self.kid, aud=self.audience, method=method, url='http://127.0.0.1:8000' + path, body=data)
        status, answer, _ = http(self.app, method, path, body=data, headers={b'authorization': header.encode(), b'host': HOST})
        return status, answer

    def tool(self, name, arguments=None, *, method='POST', approve=True):
        """A tool, answering its approval when one is asked (the Cloud user confirmed it)."""
        path = f'/api/_services/{name}'
        if method == 'GET' and arguments:
            from urllib.parse import urlencode
            path += '?' + urlencode(arguments)
        status, answer = self.call(method, path, None if method == 'GET' else arguments or {})
        if status == 202 and approve:
            say(f'  approval asked: {answer["approval"]["summary"]}')
            decided = self.call('POST', f'/api/_tools/approvals/{answer["approval"]["id"]}', {'approve': True})
            assert decided[0] == 200, decided
            status, answer = self.call(method, path, None if method == 'GET' else arguments or {})
        return status, answer

    def finished(self, started):
        operation = started['operation']
        found = until(lambda: (row := self.tool('operation_status', {'operation': operation}, method='GET')[1])['result'] in ('ok', 'failed') and row, 180)
        for line in found['output']:
            say('    ' + line)
        assert found['result'] == 'ok', found
        return found


class Remote:
    """Cloud calling a project endpoint directly over HTTP, signed with aud = the project id."""

    def __init__(self, private, port, project_id):
        self.private, self.port, self.audience = private, port, project_id
        self.kid = signing.key_id(signing.key_text(private))

    def call(self, method, path, body=None):
        data = b'' if body is None else json.dumps(body).encode()
        url = f'http://127.0.0.1:{self.port}{path}'
        header = signing.sign(self.private, kid=self.kid, aud=self.audience, method=method, url=url, body=data)
        request = urllib.request.Request(url, method=method, data=data or None,
                                         headers={'Authorization': header, 'Content-Type': 'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=60) as response:
                return response.status, json.loads(response.read() or b'null')
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b'null')

    def tool(self, name, arguments=None):
        status, answer = self.call('POST', f'/api/_services/{name}', arguments or {})
        if status == 202:
            say(f'  project approval asked: {answer["approval"]["summary"]}')
            decided = self.call('POST', f'/api/_tools/approvals/{answer["approval"]["id"]}', {'approve': True})
            assert decided[0] == 200, decided
            status, answer = self.call('POST', f'/api/_services/{name}', arguments or {})
        return status, answer

    def finished(self, started):
        operation = started['operation']
        found = until(lambda: (row := self.call('GET', f'/api/_services/operation_status?operation={operation}')[1])['result']
                      in ('ok', 'failed') and row, 180)
        for line in found['output']:
            say('    ' + line)
        assert found['result'] == 'ok', found
        return found


def say(line):
    print(line, flush=True)


def test_cloud_creates_starts_and_stops_a_project_and_installs_an_app_through_its_endpoint(served, cloud):
    app, runtime = served
    settings = agent.read_settings(runtime.root)
    cloud_api = Cloud(cloud, app, settings['id'])
    say(f'Cloud -> agent {settings["id"]}: agent_status')
    status, found = cloud_api.tool('agent_status', method='GET')
    assert status == 200 and found['projects'] == []

    say('Cloud -> agent: project_create shop (blank, instance acme)')
    status, started = cloud_api.tool('project_create', {'name': 'shop', 'instance': 'acme'})
    assert status == 200, started
    cloud_api.finished(started)
    shop = next(item for item in cloud_api.tool('agent_status', method='GET')[1]['projects'] if item['name'] == 'shop')
    assert shop['state'] == 'running' and shop['health'] and shop['ports'][0] == shop['port']
    project_id = shop['id']
    say(f'  shop is {project_id}, endpoint on 127.0.0.1:{shop["port"]}')
    assert json.loads((runtime.root / 'projects/shop/project.json').read_text())['sources'] == ['https://git.example.com/acme/']

    say('Cloud -> project shop directly (aud = project id): project_status, then app_create and app_install')
    project = Remote(cloud, shop['port'], project_id)
    status, answer = project.call('GET', '/api/_services/project_status')
    assert status == 200 and answer['id'] == project_id and [item['name'] for item in answer['instances']] == ['acme']
    status, answer = project.tool('app_create', {'name': 'notes'})
    assert status == 200, answer
    project.finished(answer)
    status, started = project.tool('app_install', {'instance': 'acme', 'source': 'notes'})
    assert status == 200, started
    project.finished(started)
    status, started = project.tool('instance_start', {'instance': 'acme'})
    project.finished(started)
    instance = until(lambda: (item := project.call('GET', '/api/_services/project_status')[1]['instances'][0])['health'] and item, 60)
    acme_id = instance['id']
    assert list(instance['apps']) == ['notes'] and acme_id
    # A signature for the agent is not one for the project.
    assert Remote(cloud, shop['port'], settings['id']).call('GET', '/api/_services/project_status')[0] == 401

    say('Cloud -> agent: project_stop shop')
    status, started = cloud_api.tool('project_stop', {'project': 'shop'})
    cloud_api.finished(started)
    assert not healthy(shop['port']) and not healthy(instance['port'])
    # It stays stopped when the agent starts its projects again.
    runtime.supervisor.start_all()
    time.sleep(0.5)
    assert not healthy(shop['port'])

    say('Cloud -> agent: project_start shop')
    status, started = cloud_api.tool('project_start', {'project': 'shop'})
    cloud_api.finished(started)
    until(lambda: healthy(instance['port']), 60)
    status, answer = project.call('GET', '/api/_services/project_status')
    assert answer['id'] == project_id and answer['instances'][0]['id'] == acme_id  # the same ids
    say(f'  serving again: project {answer["id"]}, instance acme {answer["instances"][0]["id"]}')

    say('Cloud -> agent: project_restart shop')
    status, started = cloud_api.tool('project_restart', {'project': 'shop'})
    cloud_api.finished(started)

    say('Cloud -> agent: project_archive shop (always asks)')
    status, answer = cloud_api.tool('project_archive', {'project': 'shop', 'reason': 'customer left'}, approve=False)
    assert status == 202 and 'Nothing is deleted' in json.dumps(answer['approval'])
    status, started = cloud_api.tool('project_archive', {'project': 'shop', 'reason': 'customer left'})
    cloud_api.finished(started)
    assert not (runtime.root / 'projects/shop').exists() and not healthy(shop['port']) and not healthy(instance['port'])
    listed = cloud_api.tool('archives_list', method='GET')[1]['archives']
    assert [(item['kind'], item['id'], item['by'], item['reason']) for item in listed] == [('project', project_id, 'cloud', 'customer left')]
    assert cloud_api.tool('agent_status', method='GET')[1]['projects'] == []

    say('Cloud -> agent: project_unarchive (always asks)')
    status, started = cloud_api.tool('project_unarchive', {'archive': project_id[:6]})
    cloud_api.finished(started)
    until(lambda: healthy(shop['port']), 60)
    status, started = project.tool('instance_start', {'instance': 'acme'})
    project.finished(started)
    answer = until(lambda: (found := project.call('GET', '/api/_services/project_status')[1])['instances'][0]['health'] and found, 60)
    assert answer['id'] == project_id and answer['instances'][0]['id'] == acme_id and list(answer['instances'][0]['apps']) == ['notes']
    say(f'  serves again with the same ids: project {answer["id"]}, instance acme {answer["instances"][0]["id"]}')
    assert cloud_api.tool('archives_list', method='GET')[1]['archives'] == []

    log = cloud_api.tool('operation_log', method='GET')[1]['operations']
    assert [(row['kind'], row['origin'], row['result']) for row in log] == [
        ('project_unarchive', 'cloud', 'ok'), ('project_archive', 'cloud', 'ok'), ('project_restart', 'cloud', 'ok'),
        ('project_start', 'cloud', 'ok'), ('project_stop', 'cloud', 'ok'), ('project_create', 'cloud', 'ok')]


def test_a_shared_hosting_server_puts_every_project_in_the_mode(served):
    from evlet.cli import endpoint
    from support_cli import copy_project, template
    _, runtime = served
    agent.save_settings(runtime.root, {**agent.read_settings(runtime.root), 'hosting': 'shared'})
    path, _ = agent.create_project(runtime.root, 'shop', out=lambda line: None)
    assert json.loads((path / 'project.json').read_text())['hosting'] == 'shared'
    child = runtime.endpoint_child('shop')
    assert runtime.supervisor.environment(child)['EVLET_SHARED_HOSTING'] == '1'
    assert agent.status(runtime.root, runtime.supervisor)['projects'][0]['hosting'] == 'shared'


def test_create_refuses_sources_the_server_does_not_allow_and_upgrades_always_ask(served, cloud):
    app, runtime = served
    cloud_api = Cloud(cloud, app, agent.read_settings(runtime.root)['id'])
    for arguments, field in (({'name': 'Shop'}, 'name'), ({'name': 'shop', 'source': 'https://github.com/someone/app'}, 'source'),
                             ({'name': 'shop', 'apps': 'https://git.example.com/acme/a,https://evil.example.com/b'}, 'source')):
        status, answer = cloud_api.tool('project_create', arguments)
        assert status == 422 and field in answer['fields'], answer
    status, answer = cloud_api.tool('project_create', {'name': 'shop', 'source': 'template:shop'})
    assert status == 200
    found = until(lambda: (row := cloud_api.tool('operation_status', {'operation': answer['operation']}, method='GET')[1])['result'] != 'running' and row)
    assert found['result'] == 'failed' and 'templates are not available' in found['error']
    # The upgrade always asks, even with never_ask in agent.json.
    agent.save_settings(runtime.root, {**agent.read_settings(runtime.root), 'never_ask': ['agent_upgrade', 'agent_upgrade_plan']})
    status, answer = cloud_api.tool('agent_upgrade', {}, approve=False)
    assert status == 202 and 'restarts it' in json.dumps(answer['approval']['summary'])
    assert {'project_archive', 'project_unarchive', 'agent_upgrade', 'agent_upgrade_plan'} <= agent_tools.ALWAYS_ASK


def test_versions_and_a_source_checkout_refuses_the_upgrade(served, monkeypatch):
    _, runtime = served
    monkeypatch.setattr(agent, 'newest_allowed', lambda current: current)
    found = agent.evlet_versions(runtime.root)
    assert found['agent'] == found['available'] and found['projects'] == {}
    with pytest.raises(ValueError, match='source checkout'):
        agent.upgrade_agent(out=lambda line: None)

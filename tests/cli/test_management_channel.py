"""The management channel of an instance (evlet/manage.py, evlet/cli/channel.py): the token opens only /_/manage/ on
loopback, its reads and writes are audited as the project, production refuses its development writes, and sites
publish through it. In this process, on real SQLite."""

import base64
import json
from pathlib import Path
import re

import pytest

from evlet import qb, sites
from evlet.cli import channel
from evlet.cli.project import atomic_json
from evlet.cli.project_tools import PRODUCTION_REFUSAL
from evlet.instances import read_project
from evlet.manage import ROUTES
from support import ROOT, http
from support_cli import runtime


@pytest.fixture
def managed(flat):
    """The instance acme and the management channel's header."""
    token = channel.token(flat, 'acme')
    app = runtime(flat)
    yield app, {b'authorization': f'Bearer {token}'.encode()}
    app.database.close()


def literal_routes():
    """Every route path written in Evlet's source: /api/..., /_/..., /.well-known/..., and the pages."""
    found = set()
    for path in (ROOT / 'evlet').rglob('*.py'):
        found |= set(re.findall(r"""['"](/(?:api|_|\.well-known)/[A-Za-z0-9_./-]*)['"]""", path.read_text(encoding='utf-8')))
    return sorted(found | {'/', '/app', '/controls', '/settings', '/docs', '/health', '/api', '/api/notesitem', '/api/notesitem/1'})


def test_the_token_is_kept_hashed_and_opens_only_the_management_routes(flat, managed):
    app, bearer = managed
    key = flat / 'instances/acme/control.key'
    assert oct(key.stat().st_mode & 0o777) == '0o600'
    assert bearer[b'authorization'][7:].decode() not in key.read_text()  # the instance keeps the hash only
    walked = 0
    for path in literal_routes():
        if path.startswith('/_/manage/'):
            continue
        for method in ('GET', 'POST'):
            plain = http(app, method, path)
            # The token reads as a wrong API key: forget those failures, so no 429 hides what the route answers.
            app.business.auth._key_counts.clear()
            sent = http(app, method, path, headers=bearer)
            # The token opens nothing: a route either refuses it or answers exactly as it does without it.
            assert sent[0] in (401, 404, 405, 415) or sent[0] == plain[0] and sent[1] == plain[1], (method, path, plain[0], sent[0])
            walked += 1
    assert walked > 150
    app.business.auth._key_counts.clear()
    for method, route in ROUTES:
        path = '/_/manage/' + route
        assert http(app, method, path)[0] == 404, path  # no token: as if it were not there
        assert http(app, method, path, headers={b'authorization': b'Bearer ' + b'x' * 43})[0] == 404, path
        assert http(app, method, path, headers=bearer, client='10.0.0.7')[0] == 404, path
        assert http(app, method, path, headers={**bearer, b'x-forwarded-for': b'203.0.113.9'})[0] == 404, path
        assert http(app, method, path, headers=bearer)[0] != 404 or route.startswith('sites/') and method == 'GET', path
    assert http(app, 'GET', '/_/manage/other', headers=bearer)[0] == 404
    # The token is no session or key: /api, /_/mcp and Controls do not take it.
    assert http(app, 'GET', '/api/notesitem', headers=bearer)[0] == 401
    assert http(app, 'POST', '/_/mcp', headers=bearer)[0] == 401
    assert http(app, 'GET', '/api/_controls/overrides', headers=bearer)[0] == 401


def test_reads_and_writes_are_audited_as_the_project_and_production_refuses_the_development_writes(flat, managed):
    app, bearer = managed
    status, data, _ = http(app, 'GET', '/_/manage/id', headers=bearer)
    assert status == 200 and data['project'] == read_project(flat)['id'] and len(data['id']) == 13
    assert http(app, 'GET', '/_/manage/lock', headers=bearer)[1]['apps']['notes']['version'] == '0.1.0'
    assert http(app, 'GET', '/_/manage/version', headers=bearer)[1]['schema']
    change = {'changes': [{'kind': 'setting', 'key': 'mcp.allow_writes', 'value': True}]}
    status, data, _ = http(app, 'POST', '/_/manage/overrides', change, headers=bearer)
    assert status == 200, data
    status, data, _ = http(app, 'POST', '/_/manage/hosts/add', {'host': 'shop.example.com', 'target': 'notes.web'}, headers=bearer)
    assert status == 422 and data, data
    atomic_json(flat / 'project.json', {**read_project(flat), 'mode': 'production'})
    status, data, _ = http(app, 'POST', '/_/manage/overrides', change, headers=bearer)
    assert status == 403 and data['error'] == PRODUCTION_REFUSAL
    assert http(app, 'POST', '/_/manage/sites/publish', {'site': 'www'}, headers=bearer)[0] == 403
    assert http(app, 'GET', '/_/manage/overrides', headers=bearer)[0] == 200  # reads stay
    with app.database._connection() as connection:
        actors = {row['actor'] for row in connection.run(qb.select('evlet_audit', 'actor'))}
    assert 'project' in actors
    # Never records: there is no route for them.
    assert http(app, 'GET', '/_/manage/records', headers=bearer)[0] == 404


def test_site_publishing_renders_collections_as_the_public_role(managed):
    app, bearer = managed

    def encode(text):
        return base64.b64encode(text.encode()).decode()
    sites.create_site(app.business, 'www', actor='admin')
    declaration = json.dumps({'collections': [{'name': 'notes', 'model': 'notesitem', 'json': '/data/notes.json'}]})
    files = {'index.html': encode('<!doctype html><title>Home</title>'), '_site/collections.json': encode(declaration)}
    status, data, _ = http(app, 'POST', '/_/manage/sites/files', {'site': 'www', 'files': files}, headers=bearer)
    assert status == 200, data
    # The instance's public role has no Rule for notesitem, so the collection refuses the publish and says why.
    status, data, _ = http(app, 'POST', '/_/manage/sites/publish', {'site': 'www'}, headers=bearer)
    assert status != 200 and 'the public role cannot read notesitem' in data['error'], data
    assert sites.list_releases(app.business, 'www') == []
    files = {'_site/collections.json': encode('{"collections": []}')}
    assert http(app, 'POST', '/_/manage/sites/files', {'site': 'www', 'files': files}, headers=bearer)[0] == 200
    status, data, _ = http(app, 'POST', '/_/manage/sites/publish', {'site': 'www', 'note': 'From the project'}, headers=bearer)
    assert status == 200 and data['current'] and data['generated'] == 0 and data['published_by'] == 'project', data
    status, data, _ = http(app, 'POST', '/_/manage/sites/rollback', {'site': 'www', 'release': data['release']}, headers=bearer)
    assert status == 200 and data['current'], data


def test_the_channel_client_reports_an_instance_that_does_not_answer(flat):
    from support_cli import free_port
    with pytest.raises(channel.ChannelError):
        channel.call(flat, 'acme', free_port(), 'GET', 'id', timeout=1)
    assert Path(flat / 'instances/acme/control.key').is_file()

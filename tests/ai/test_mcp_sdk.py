"""The official MCP client (the mcp package) against Evlet: evlet mcp over stdio in a real subprocess, and remote MCP with OAuth."""

import asyncio
from datetime import timedelta
import json
import sys
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip('mcp')
from jsonschema import Draft202012Validator as Validator  # noqa: E402
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from evlet import Database, HTTPClient, LocalAuth  # noqa: E402
from support import PASSWORD, ROOT  # noqa: E402
from support_ai import free_port, serve_asgi  # noqa: E402

pytestmark = pytest.mark.slow


def test_evlet_mcp_over_stdio_discovers_reads_writes_and_reports_validation(live, tmp_path):
    username = live.add_person('admin')
    file = tmp_path / 'session.json'
    live.signed(username=username).save(file)

    async def run():
        parameters = StdioServerParameters(command=sys.executable, args=['-m', 'evlet', 'mcp', '--session', str(file), '--allow-writes'], cwd=ROOT)
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=10)) as session:
                assert (await session.initialize()).protocolVersion == '2025-11-25'
                tools = (await session.list_tools()).tools
                assert {'discover_models', 'describe_model', 'get_record', 'list_records', 'create_record', 'update_record', 'delete_record',
                        'run_action', 'job_status', 'aggregate_records', 'change_state'} <= {tool.name for tool in tools}
                for tool in tools:
                    Validator.check_schema(tool.inputSchema)
                metadata = (await session.call_tool('describe_model', {'model': 'project'})).structuredContent
                for schema in metadata['schemas'].values():
                    Validator.check_schema(schema)
                values = {'title': 'Official client', 'children': {'tasks': [{'title': 'Done', 'done': True}]}}
                Validator(metadata['schemas']['create']).validate(values)
                created = await session.call_tool('create_record', {'model': 'project', 'values': values})
                assert not created.isError
                record = created.structuredContent
                Validator(metadata['schemas']['read']).validate(record)
                assert next(move for move in record['_moves'] if move['key'] == 'start')['primary'] is True
                assert json.loads(created.content[0].text) == record
                read = await session.call_tool('get_record', {'model': 'project', 'id': record['id']})
                Validator(metadata['schemas']['read']).validate(read.structuredContent)
                assert read.structuredContent['children']['tasks'][0]['title'] == 'Done'
                invalid = await session.call_tool('update_record', {'model': 'project', 'id': record['id'], 'values': {'progress': 101}})
                assert invalid.isError and invalid.structuredContent['status'] == 422 and 'progress' in invalid.structuredContent['fields']
                # State moves and deletes wait for the person's approval in Evlet; the same call then runs.
                waiting = await session.call_tool('change_state', {'model': 'project', 'id': record['id'], 'rule': 'start'})
                assert waiting.isError and 'approval' in waiting.structuredContent['error']
                live.approve(username=username)
                moved = await session.call_tool('change_state', {'model': 'project', 'id': record['id'], 'rule': 'start'})
                assert not moved.isError and moved.structuredContent['docstate'] == 'active'
                Validator(metadata['schemas']['read']).validate(moved.structuredContent)
                selected = await session.call_tool('list_records', {'model': 'project', 'filters': {'id': record['id']}})
                assert selected.structuredContent['total'] == 1
                assert (await session.call_tool('delete_record', {'model': 'project', 'id': record['id']})).isError
                live.approve(username=username)
                assert (await session.call_tool('delete_record', {'model': 'project', 'id': record['id']})).structuredContent == {'deleted': True}
                # Ending this session is seen on the next tool call.
                HTTPClient.load(file).request('POST', '/api/auth/logout', {})
                denied = await session.call_tool('get_record', {'model': 'project', 'id': 1})
                assert denied.isError and denied.structuredContent['status'] == 401
    asyncio.run(run())


@pytest.fixture
def remote(tmp_path, hashed):
    """The Playground served on a loopback port in this process, with an editor who may use MCP."""
    from examples.playground.app import build_app
    from examples.playground.migrate import migrations
    from examples.playground.models import registry
    port = free_port()
    database = Database(tmp_path / 'remote.sqlite3', registry, migrations=migrations)
    app = build_app(database, LocalAuth(database, origins=(f'http://127.0.0.1:{port}',), secure_cookies=False))
    app.initialize()
    with database.transaction() as tx:
        tx.connection.execute("INSERT INTO evlet_users(username,password,role,allow_mcp) VALUES ('editor',?,'editor',1)", (hashed,))
    stop = serve_asgi(app, port)
    yield f'http://127.0.0.1:{port}'
    stop()
    database.close()


def test_the_official_client_signs_in_with_oauth_and_calls_tools_over_http(remote):
    from mcp.client.auth import OAuthClientProvider
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
    from mcp.shared.auth import OAuthClientMetadata

    class Memory:
        tokens = client = None

        async def get_tokens(self):
            return self.tokens

        async def set_tokens(self, tokens):
            self.tokens = tokens

        async def get_client_info(self):
            return self.client

        async def set_client_info(self, client):
            self.client = client
    seen = {}

    async def redirect(url):
        seen['url'] = url

    async def callback():
        # The person signs in, reads the consent page's request and approves.
        query = urlsplit(seen['url']).query
        person = HTTPClient(remote).login('editor', PASSWORD)
        assert person.get('/api/_oauth/authorize?' + query)['client'] == 'Official client'
        answer, _ = person.request('POST', '/api/_oauth/authorize', {'query': query, 'approve': True, 'allow_changes': True})
        params = parse_qs(urlsplit(answer['redirect']).query)
        return params['code'][0], params.get('state', [None])[0]
    storage = Memory()
    metadata = OAuthClientMetadata(client_name='Official client', redirect_uris=['http://127.0.0.1:33418/callback'],
                                   grant_types=['authorization_code', 'refresh_token'], response_types=['code'])
    provider = OAuthClientProvider(server_url=remote + '/_/mcp', storage=storage, redirect_handler=redirect, callback_handler=callback,
                                   client_metadata=metadata)

    async def run():
        async with create_mcp_http_client(auth=provider) as http, streamable_http_client(remote + '/_/mcp', http_client=http) as (read, write, _):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=10)) as session:
                await session.initialize()
                tools = {tool.name for tool in (await session.list_tools()).tools}
                # mcp.allow_writes is off in this workspace.
                assert 'discover_models' in tools and 'create_record' not in tools
                found = await session.call_tool('discover_models', {})
                assert not found.isError and 'project' in [item['name'] for item in found.structuredContent['models']]
                blocked = await session.call_tool('create_record', {'model': 'project', 'values': {'title': 'No'}})
                assert blocked.isError and blocked.structuredContent['status'] == 403
    asyncio.run(run())
    assert storage.tokens.access_token.startswith('evm_') and storage.tokens.refresh_token.startswith('evr_')

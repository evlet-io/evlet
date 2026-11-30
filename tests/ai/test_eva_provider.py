"""Eva's OpenAI client: safe provider addresses, no redirects, and Stop between streamed fragments, against loopback fakes."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from types import SimpleNamespace

import pytest

from evlet.connectors import ConnectionFailed
from evlet.eva import OpenAI, ProviderError, RunStopped, provider_test, safe_address
from evlet.tools import BY_NAME
from support import client
from support_ai import make_eva, run_row, send, serve


@pytest.mark.parametrize('address,safe', [
    ('https://api.openai.com/v1', True), ('http://127.0.0.1:9000/v1', True), ('http://api.example.test/v1', False),
    ('https://user:secret@example.test/v1', False), ('ftp://example.test', False), ('https://example.test/v1?x=1', False)])
def test_provider_addresses_are_https_or_loopback_without_credentials(address, safe):
    assert bool(safe_address(address)) is safe


def test_eva_has_its_own_file_tool(eva):
    app, _ = eva
    assert app.business.tools.definition('create_file').kind == 'write' and 'create_file' not in BY_NAME


def test_the_provider_client_never_follows_a_redirect():
    reached = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            reached.append(dict(self.headers))
            self.send_response(200)
            self.end_headers()
        do_POST = do_GET

        def log_message(self, *args):
            pass
    target = serve(Target, ThreadingHTTPServer)

    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header('Location', f'http://127.0.0.1:{target.port}/stolen')
            self.send_header('Content-Length', '0')
            self.end_headers()
        do_POST = do_GET

        def log_message(self, *args):
            pass
    provider = serve(Redirect, ThreadingHTTPServer)
    try:
        base_url = f'http://127.0.0.1:{provider.port}/v1'
        request = {'model': 'gpt-test', 'messages': [{'role': 'user', 'content': 'Hello'}], 'max_output_tokens': 10}
        with pytest.raises(ProviderError, match='redirect') as raised:
            list(OpenAI(base_url, 'sk-secret-key', timeout=5).stream(request))
        assert raised.value.retry is False
        with pytest.raises(ConnectionFailed, match='redirect'):
            provider_test({'base_url': base_url, 'api_key': 'sk-secret-key'})
        assert reached == []
    finally:
        target.stop()
        provider.stop()


def test_stop_is_checked_between_tool_argument_fragments():
    closed = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            closed.append(True)

        def __iter__(self):
            yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{"}}]}}]}\n'
            yield b'data: {"choices":[]}\n'
    provider = OpenAI('http://127.0.0.1:1', 'test-unused')
    provider.opener = SimpleNamespace(open=lambda *args, **kwargs: Response())
    calls = []

    def checkpoint():
        calls.append(True)
        if len(calls) == 2:
            raise RunStopped()
    with pytest.raises(RunStopped):
        list(provider.stream({'model': 'test', 'messages': [], 'max_output_tokens': 256}, checkpoint=checkpoint))
    assert closed == [True] and len(calls) == 2


def test_stop_mid_stream_closes_the_real_response_and_runs_no_tool(tmp_path, monkeypatch, hashed):
    fragment_sent, carry_on = threading.Event(), threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length', '0')))
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            try:
                self.wfile.write(b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"pending","function":'
                                 b'{"name":"create_record","arguments":"{"}}]}}]}\n\n')
                self.wfile.flush()
                fragment_sent.set()
                assert carry_on.wait(10)
                self.wfile.write(b'data: {"choices":[]}\n\ndata: [DONE]\n\n')
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
    server = serve(Handler, ThreadingHTTPServer)
    provider = OpenAI(f'http://127.0.0.1:{server.port}', 'unused-local-test-key', timeout=5)
    opened, original = [], provider.opener.open

    def open_response(*args, **kwargs):
        response = original(*args, **kwargs)
        opened.append(response)
        return response
    monkeypatch.setattr(provider.opener, 'open', open_response)
    app = make_eva(tmp_path, monkeypatch, hashed, provider)
    worker = app.business.eva
    person = client(app, 'editor')
    run = send(person, 'Hello')[1][1]['run']['id']
    try:
        assert fragment_sent.wait(5)
        assert person('POST', f'/api/_eva/runs/{run}/cancel', {})[1]['status'] == 'stopping'
        carry_on.set()
        worker.wait(run, 10)
        assert not worker.alive(run) and run_row(app, run)['status'] == 'cancelled'
        assert opened and all(response.closed for response in opened)
        assert person('GET', '/api/project')[1]['total'] == 0
    finally:
        carry_on.set()
        worker.wait(run, 10)
        server.stop()

"""evlet serve logs, and CLI errors, name the app's own files instead of the build copies the server imports (DX-12)."""

import importlib
import io
import logging
from pathlib import Path

import pytest

from evlet.builds import SOURCES
from evlet.cli import serve as serving
from evlet.cli.install import install

from test_cli_lifecycle import environment_stub, project, runtime  # noqa: F401


@pytest.fixture
def record_factory():
    previous = logging.getLogRecordFactory()
    yield
    logging.setLogRecordFactory(previous)


def logged(logger, call):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger.addHandler(handler)
    try:
        call()
    finally:
        logger.removeHandler(handler)
    return stream.getvalue()


def test_serve_logs_tracebacks_with_the_app_source_path(project, monkeypatch, record_factory):  # noqa: F811
    install(project, 'acme', app_name='notes', trust=True)
    monkeypatch.setattr(serving, 'run_server', lambda application, **options: None)
    serving.serve(project, 'acme')
    assert getattr(logging.getLogRecordFactory(), 'evlet_source_paths', False)
    runtime(project).database.close()  # imports the app from its build generation, as the server does
    copy, origin = next((copy, origin) for copy, origin in SOURCES.items() if Path(origin).is_relative_to(project / 'apps'))
    assert '.evlet' in Path(copy).parts and copy != origin
    namespace = {}
    exec(compile('def handler():\n    return 1 / 0\n', str(Path(copy) / 'models' / 'invoice.py'), 'exec'), namespace)

    def fail():
        try:
            namespace['handler']()
        except ZeroDivisionError:
            logging.getLogger('evlet.test.source_paths').exception('Unhandled request failure')
    text = logged(logging.getLogger('evlet.test.source_paths'), fail)
    assert str(Path(origin) / 'models' / 'invoice.py') in text and 'ZeroDivisionError' in text
    assert copy not in text


def test_lifecycle_error_message_names_the_app_path(monkeypatch):
    monkeypatch.setitem(SOURCES, '/tmp/x/.evlet/builds/abc/sources/notes', '/tmp/x/apps/notes')
    error = ValueError('Bad model in /tmp/x/.evlet/builds/abc/sources/notes/models.py')
    text = logged(logging.getLogger(serving.__name__), lambda: serving.ManagedRuntime(lambda: None).report(error))
    assert text.strip() == 'Bad model in /tmp/x/apps/notes/models.py'


def test_cli_errors_name_the_apps_own_files(monkeypatch, capsys):
    cli = importlib.import_module('evlet.cli.main')
    monkeypatch.setitem(SOURCES, '/p/.evlet/builds/abc/notes', '/p/apps/notes')

    def broken(args, context):
        raise ValueError('/p/.evlet/builds/abc/notes/models/item.py:3: bad field')
    entry = cli.command_entry
    monkeypatch.setattr(cli, 'command_entry', lambda name: (entry(name)[0], broken))
    with pytest.raises(SystemExit):
        cli.main(['docs'])
    assert '/p/apps/notes/models/item.py:3: bad field' in capsys.readouterr().err

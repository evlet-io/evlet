"""evlet dev keeps serving after a failed start and recovers after migrate; errors name the author's own files;
makemigration of State fields; serve options and backups. Real projects and SQLite."""

import asyncio
import json
import stat
import tarfile

import pytest

from evlet import Model, State, Text
from evlet.builds import unfinished_migrations
from evlet.cli.backup import backup
from evlet.cli.install import install, makemigration
from evlet.cli.main import check_framework_source, main
from evlet.cli.project import instance_guard
from evlet.cli.serve import LOOPBACK, ManagedRuntime, data_state, plain_http_warning
from evlet.instances import load_runtime
from evlet.migrations import UNFINISHED, field_code
from evlet.packages import read_package


def add_field(root):
    model = root / 'apps/notes/models/item.py'
    model.write_text(model.read_text().replace("    title = Text(required=True, max_length=160)\n",
                                               "    title = Text(required=True, max_length=160)\n    phone = Text(default='')\n"))


async def lifespan(runtime):
    """Start the runtime through ASGI lifespan; returns (startup message, stop coroutine)."""
    inbox, outbox = asyncio.Queue(), asyncio.Queue()
    await inbox.put({'type': 'lifespan.startup'})
    task = asyncio.create_task(runtime({'type': 'lifespan'}, inbox.get, outbox.put))
    started = await outbox.get()

    async def stop():
        await inbox.put({'type': 'lifespan.shutdown'})
        message = await outbox.get()
        await task
        return message
    return started, stop


async def get(runtime, path, accept='text/html'):
    sent = []

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        sent.append(message)
    scope = {'type': 'http', 'method': 'GET', 'path': path, 'raw_path': path.encode(), 'query_string': b'', 'root_path': '',
             'scheme': 'http', 'http_version': '1.1', 'server': ('127.0.0.1', 8000), 'client': ('127.0.0.1', 5000),
             'headers': [(b'host', b'127.0.0.1:8000'), (b'accept', accept.encode())]}
    await runtime(scope, receive, send)
    start = next(message for message in sent if message['type'] == 'http.response.start')
    return start['status'], b''.join(message.get('body', b'') for message in sent if message['type'] == 'http.response.body').decode()


def test_a_failed_dev_start_serves_an_error_page_holds_no_lock_and_recovers_after_migrate(flat, capsys):
    from evlet.devlink import DevSignIn
    path = flat / 'instances/acme'
    add_field(flat)
    managed = ManagedRuntime(lambda: load_runtime(flat, 'acme', development=True), lambda: instance_guard(path, serving=True),
                             development=True, retry_key=lambda: data_state(path))
    runtime = DevSignIn(managed, announce=True)

    async def scenario():
        started, stop = await lifespan(runtime)
        assert started['type'] == 'lifespan.startup.complete'  # the port answers instead of hanging
        status, page = await get(runtime, '/')
        assert status == 503 and 'phone: field is in the models but not in the database' in page
        assert 'evlet makemigration APP --instance INSTANCE' in page and 'http-equiv="refresh"' in page
        status, body = await get(runtime, '/api/session', accept='application/json')
        assert status == 503 and 'Model definitions changed' in json.loads(body)['error']
        # The failed start holds no lock, so evlet migrate can run beside evlet dev.
        await asyncio.to_thread(makemigration, flat, 'notes', 'acme', name='phone', trust=True)
        await asyncio.to_thread(install, flat, 'acme', trust=True)
        status, _ = await get(runtime, '/health', accept='application/json')
        assert status == 200 and managed.app is not None and managed.failure is None
        assert '/_dev/signin?token=' in capsys.readouterr().out  # the startup link waited for the instance to start
        assert (await stop())['type'] == 'lifespan.shutdown.complete'
    asyncio.run(scenario())


def test_serve_still_fails_its_start_outside_development(flat):
    add_field(flat)
    runtime = ManagedRuntime(lambda: load_runtime(flat, 'acme'))

    async def scenario():
        inbox, outbox = asyncio.Queue(), asyncio.Queue()
        await inbox.put({'type': 'lifespan.startup'})
        await runtime({'type': 'lifespan'}, inbox.get, outbox.put)
        message = await outbox.get()
        assert message['type'] == 'lifespan.startup.failed' and 'evlet migrate acme' in message['message']
    asyncio.run(scenario())


def test_state_fields_get_a_complete_frozen_copy_and_migrate_without_editing(flat):
    class Invoice(Model):
        docstate = State(State.Step('draft'), State.Step('issued', lock=True), State.Step('paid', final=True),
                         rules=(State.Move('draft', 'issued'), State.Move('issued', 'paid')))
        number = Text(default='')

    code, names = field_code(Invoice.__fields__['docstate'])
    assert '...' not in code and UNFINISHED not in code and names == {'State'}
    copy = eval(code, {'State': State})
    assert tuple(copy.choices) == ('draft', 'issued', 'paid') and copy.final == ('paid',) and copy.default == 'draft'
    (flat / 'apps/notes/models/invoice.py').write_text(
        "from evlet import Model, Rule, State, Text\n\n\n"
        "class Invoice(Model):\n"
        "    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}\n"
        "    reference = Text(default='')\n"
        "    docstate = State(State.Step('draft'), State.Step('issued', final=True), rules=(State.Move('draft', 'issued'),))\n")
    target, needs_edit = makemigration(flat, 'notes', 'acme', name='invoice', trust=True)
    assert 'State(State.Step(' in target.read_text() and not needs_edit
    install(flat, 'acme', trust=True)


def test_an_unfinished_migration_is_refused_naming_the_file_and_line(flat):
    folder = flat / 'apps/notes/migrations'
    folder.mkdir(exist_ok=True)
    (folder / '__init__.py').write_text('')
    (folder / 'm0002_x.py').write_text(f"from evlet import AddField, Migration, Text\n\nmigration = Migration('0002_x', AddField('notesitem', 'x', Text(...)))  {UNFINISHED}\n")
    with pytest.raises(ValueError, match=r'apps/notes/migrations/m0002_x\.py:3: finish this line'):
        unfinished_migrations(read_package(flat / 'apps/notes'))


def test_meta_errors_name_the_model_and_option():
    from evlet import Link, Registry

    class Customer(Model):
        label_text = Text(default='')

    class Invoice(Model):
        customer = Link(Customer)

        class Meta:
            title_field = 'customer'
    with pytest.raises(ValueError, match=r"Invoice\.Meta\.title_field = 'customer'"):
        Registry(Customer, Invoice)


def test_setup_from_an_unbuilt_source_checkout_says_what_to_run(tmp_path):
    (tmp_path / 'frontend').mkdir()
    (tmp_path / 'frontend/package.json').write_text('{}')
    (tmp_path / 'pyproject.toml').write_text('')
    with pytest.raises(ValueError, match='no built browser UI.*npm --prefix'):
        check_framework_source(str(tmp_path))
    (tmp_path / 'evlet/ui/static').mkdir(parents=True)
    (tmp_path / 'evlet/ui/static/index.html').write_text('')
    check_framework_source(str(tmp_path))
    check_framework_source('evlet==0.4.0')


def test_public_plain_http_is_warned_and_ipv6_loopback_is_loopback(flat, monkeypatch, capsys):
    from evlet.cli import serve as serving
    ran = []
    monkeypatch.setattr(serving, 'run_server', lambda application, **options: ran.append(options))
    assert '::1' in LOOPBACK
    serving.serve(flat, 'acme', host='::1', port=8123)
    assert 'plain HTTP' not in capsys.readouterr().err and ran[0]['port'] == 8123
    with pytest.raises(ValueError, match='both --ssl-certfile and --ssl-keyfile'):
        serving.serve(flat, 'acme', host='::1', ssl_certfile='cert.pem')
    with pytest.raises(ValueError, match='Configure an HTTPS domain'):
        serving.serve(flat, 'acme', host='0.0.0.0')
    assert 'over plain HTTP' in plain_http_warning('0.0.0.0', 8000, 'erp.example.com')


def test_a_backup_with_files_leaves_out_the_secret_key_and_says_so(flat, capsys):
    app = load_runtime(flat, 'acme')
    app.initialize()
    app.database.close()
    private = flat / 'instances/acme/files/private'
    private.mkdir(parents=True, exist_ok=True)
    (private / ('a' * 64)).write_bytes(b'attachment')
    archive = backup(flat, 'acme', with_files=True)[-1]
    assert archive.name.endswith('-files.tar.gz') and stat.S_IMODE(archive.stat().st_mode) == 0o600
    with tarfile.open(archive) as tar:
        assert f'files/private/{"a" * 64}' in tar.getnames() and not any(name.endswith('secret.key') for name in tar.getnames())
    main(['backup', '--instance', 'acme', '--project', str(flat)])
    out = capsys.readouterr().out
    assert out.startswith('Backup: ') and 'secret.key' in out and '--with-files' in out

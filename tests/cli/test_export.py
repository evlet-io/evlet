"""evlet export and evlet import (docs/operations/export.md): a real project with a real SQLite instance goes to one
zip and comes back with the same ids and records; what is left out, the manifest checks, the live-id refusal and
--new-ids, the proprietary refusal and the project tool export_create with its download link."""

import hashlib
import json
import zipfile

import pytest

from evlet import AppDefinition
from evlet.cli import custom, endpoint, export, oplog
from evlet.cli.main import main
from evlet.instances import instance_identity, read_lock, read_project
from support import PASSWORD, client, http
from support_cli import approve, connect, copy_project, forget, pending, runtime, template, tool, tool_result


def add_records(root, *titles):
    app = runtime(root)
    try:
        for title in titles:
            app.database.create(app.registry.models['notesitem'], title=title)
    finally:
        app.database.close()


def titles(root):
    app = runtime(root)
    try:
        return sorted(record.title for record in app.database.list(app.registry.models['notesitem']))
    finally:
        app.database.close()


def dress(root):
    """Files the export takes, and files it must leave out."""
    acme = root / 'instances/acme'
    (acme / 'files/private').mkdir(parents=True, exist_ok=True)
    (acme / 'files/private/contract.txt').write_text('signed')
    (acme / 'sites/www').mkdir(parents=True)
    (acme / 'sites/www/index.html').write_text('<p>hi</p>')
    (acme / 'secret.key').write_text('k' * 44)
    (acme / 'data/backups').mkdir(exist_ok=True)
    (acme / 'data/backups/old.sqlite3').write_text('old')
    for junk in ('apps/notes/notes/__pycache__/x.cpython-312.pyc', 'apps/notes/node_modules/left/index.js', 'apps/notes/.venv/pyvenv.cfg',
                 '.evlet/control/acme.token', '.evlet/builds/abc/manifest.json'):
        (root / junk).parent.mkdir(parents=True, exist_ok=True)
        (root / junk).write_text('x')


def test_a_project_goes_to_one_zip_and_comes_back_with_the_same_ids_and_records(installed, tmp_path, capsys):
    add_records(installed, 'Kept', 'Also kept')
    dress(installed)
    project_id, acme_id = read_project(installed)['id'], instance_identity(installed / 'instances/acme')['id']
    main(['export', '--project', str(installed), '--out', str(tmp_path / 'acme.zip')])
    printed = capsys.readouterr().out
    assert 'Exported project project to' in printed and 'secret.key is not in the export' in printed
    with zipfile.ZipFile(tmp_path / 'acme.zip') as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read('manifest.json'))
        for name in names - {'manifest.json'}:
            assert hashlib.sha256(archive.read(name)).hexdigest() == manifest['files'][name]
    assert set(manifest['files']) == names - {'manifest.json'}
    assert {'project.json', 'apps/notes/pyproject.toml', 'apps/notes/notes/hooks.py', 'instances/acme/config.py', 'instances/acme/apps.lock',
            'instances/acme/data/database.sqlite3', 'instances/acme/data/sessions.sqlite3', 'instances/acme/data/logs.sqlite3',
            'instances/acme/data/eva.sqlite3', 'instances/acme/files/private/contract.txt', 'instances/acme/sites/www/index.html'} <= names
    assert not [name for name in names if set(name.split('/')) & {'__pycache__', 'node_modules', '.venv', '.evlet', 'backups', 'secret.key'}
                or name.endswith(('.pyc', '.manifest.json'))]
    assert manifest['kind'] == 'project' and manifest['project'] == {'id': project_id, 'name': 'project'}
    assert manifest['instances'] == {'acme': acme_id} and manifest['apps'] == ['notes'] and not manifest['with_secret_key']

    # Imported on another server (another folder of projects): the same ids, apps.lock and records.
    copy = tmp_path / 'elsewhere/acme-copy'
    main(['import', str(tmp_path / 'acme.zip'), str(copy), '--trust'])
    assert 'Start acme with: evlet serve acme' in capsys.readouterr().out
    assert read_project(copy)['id'] == project_id and instance_identity(copy / 'instances/acme')['id'] == acme_id
    assert read_lock(copy / 'instances/acme') == read_lock(installed / 'instances/acme')
    assert titles(copy) == ['Also kept', 'Kept']
    assert (copy / 'instances/acme/files/private/contract.txt').read_text() == 'signed' and not (copy / 'instances/acme/secret.key').exists()
    assert (copy / 'instances/acme').stat().st_mode & 0o777 == 0o700
    assert (copy / 'instances/acme/data/database.sqlite3').stat().st_mode & 0o777 == 0o600
    assert not (copy / 'instances/acme/data/database.sqlite3.manifest.json').exists()
    assert list((copy / '.evlet/builds').iterdir()), 'the import builds the apps'
    assert not [path for path in copy.parent.iterdir() if path.name.startswith('.import-')]


def test_an_id_live_on_this_server_is_refused_unless_the_copy_gets_new_ids(installed, tmp_path):
    add_records(installed, 'Kept')
    zipped = export.export(installed, tmp_path / 'acme.zip', log=lambda line: None)
    beside = installed.parent / 'copy'
    with pytest.raises(ValueError, match='already live on this server: .*project .*instance'):
        export.import_export(zipped, beside, trust=True, log=lambda line: None)
    assert not beside.exists()
    with pytest.raises(ValueError, match='runs their code; review them, then use --trust'):
        export.import_export(zipped, beside, new_ids=True, confirm=lambda question: False, log=lambda line: None)
    lines = []
    export.import_export(zipped, beside, new_ids=True, confirm=lambda question: 'notes' in question, log=lines.append)
    assert read_project(beside)['id'] != read_project(installed)['id']
    assert instance_identity(beside / 'instances/acme')['id'] != instance_identity(installed / 'instances/acme')['id']
    assert instance_identity(beside / 'instances/acme')['name'] == 'acme' and titles(beside) == ['Kept']
    assert any(line.startswith('Project id: ') for line in lines) and any(line.startswith('Instance acme id: ') for line in lines)
    with pytest.raises(ValueError, match='already exists'):
        export.import_export(zipped, beside, new_ids=True, trust=True)


def rewritten(source, target, change):
    """A copy of the zip with change(name, data) -> data or None (left out), plus extra members change adds under None."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, 'w') as new:
        for info in old.infolist():
            data = change(info.filename, old.read(info))
            if data is not None:
                new.writestr(info.filename, data)
        extra = change(None, None)
        for name, data in (extra or {}).items():
            new.writestr(name, data)
    return target


def test_import_checks_every_member_against_the_manifest(installed, tmp_path):
    zipped = export.export(installed, tmp_path / 'acme.zip', log=lambda line: None)
    cases = {
        'changed': (lambda name, data: b'print("evil")' if name == 'apps/notes/notes/hooks.py' else data, 'does not match its SHA-256'),
        'extra': (lambda name, data: {'apps/notes/notes/extra.py': b'X = 1'} if name is None else data, 'not listed: apps/notes/notes/extra.py'),
        'missing': (lambda name, data: None if name == 'instances/acme/config.py' else data, 'missing: instances/acme/config.py'),
        'escape': (lambda name, data: {'apps/../../evil.py': b''} if name is None else data, 'may not'),
        'other root': (lambda name, data: {'.venv/bin/python': b''} if name is None else data, 'may not'),
        'no manifest': (lambda name, data: None if name == 'manifest.json' else data, 'not an Evlet export'),
    }
    for label, (change, message) in cases.items():
        bad = rewritten(zipped, tmp_path / f'{label}.zip', change)
        with pytest.raises(ValueError, match=message):
            export.import_export(bad, tmp_path / 'out' / label, trust=True)
        assert not (tmp_path / 'out' / label).exists()


def test_one_instance_takes_only_the_apps_it_needs_and_the_secret_key_only_when_asked(installed, tmp_path):
    from evlet.cli.app import create_app
    from evlet.cli.instance import create_instance
    create_app(installed, 'crm')
    create_instance(installed, 'beta')
    (installed / 'instances/acme/secret.key').write_text('k' * 44)
    lines = []
    zipped = export.export(installed, tmp_path, instance='acme', with_secret_key=True, log=lines.append)
    assert zipped.parent == tmp_path and zipped.name.startswith('project-acme-') and zipped.suffix == '.zip'
    assert lines[-1] == export.WITH_SECRET_WARNING
    with zipfile.ZipFile(zipped) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read('manifest.json'))
    assert manifest['kind'] == 'instance' and manifest['apps'] == ['notes'] and list(manifest['instances']) == ['acme']
    assert 'instances/acme/secret.key' in names and not [name for name in names if name.startswith(('apps/crm', 'instances/beta'))]
    whole = json.loads(zipfile.ZipFile(export.export(installed, tmp_path / 'all.zip', log=lambda line: None)).read('manifest.json'))
    assert whole['apps'] == ['crm', 'notes'] and set(whole['instances']) == {'acme'}  # beta has no database yet
    assert {'instances/beta/config.py', 'instances/beta/apps.lock'} <= set(whole['files'])
    copy = export.import_export(zipped, tmp_path / 'other/acme', trust=True, log=lambda line: None)
    assert (copy / 'instances/acme/secret.key').read_text() == 'k' * 44
    assert (copy / 'instances/acme/secret.key').stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError, match='Instance does not exist: gamma'):
        export.export(installed, tmp_path / 'g.zip', instance='gamma')


def test_export_refuses_proprietary_apps_and_names_them(installed, tmp_path):
    pyproject = installed / 'apps/notes/pyproject.toml'
    original = pyproject.read_text()
    pyproject.write_text(original.replace('[tool.evlet]', '[tool.evlet]\nproprietary = true'))
    with pytest.raises(export.Proprietary, match='these apps are proprietary and may not leave this server: notes') as refused:
        export.export(installed, tmp_path / 'a.zip')
    assert refused.value.apps == ('notes',) and not (tmp_path / 'a.zip').exists()
    pyproject.write_text(original.replace('[tool.evlet]', '[tool.evlet]\nproprietary = "yes"'))
    with pytest.raises(ValueError, match='proprietary must be true or false'):
        export.export(installed, tmp_path / 'a.zip')
    pyproject.write_text(original)
    # Declared in hooks.py: read without running the app; a value it cannot read counts as proprietary.
    hooks = installed / 'apps/notes/notes/hooks.py'
    code = hooks.read_text()
    assert 'AppDefinition(' in code
    for declared in ('proprietary=True', 'proprietary=PRIVATE'):
        hooks.write_text(code.replace('AppDefinition(', f'AppDefinition({declared}, '))
        with pytest.raises(export.Proprietary, match=': notes'):
            export.export(installed, tmp_path / 'a.zip')
    hooks.write_text(code.replace('AppDefinition(', 'AppDefinition(proprietary=False, '))
    assert export.check(installed) == (['notes'], ['acme'])
    hooks.write_text(code)
    # A protected source: apps.lock records apps/notes for the local app; the agent lists its catalog prefixes.
    assert read_lock(installed / 'instances/acme')['apps']['notes']['source'] == 'apps/notes'
    endpoint.save_settings(installed, {**endpoint.read_settings(installed), 'protected_sources': ['https://git.example.com/', 'apps/no']})
    with pytest.raises(export.Proprietary, match=': notes'):
        export.export(installed, tmp_path / 'a.zip', instance='acme')
    endpoint.save_settings(installed, {**endpoint.read_settings(installed), 'protected_sources': ['https://git.example.com/']})
    assert export.export(installed, tmp_path / 'a.zip', log=lambda line: None).is_file()
    endpoint.save_settings(installed, {**endpoint.read_settings(installed), 'protected_sources': 'https://'})
    with pytest.raises(ValueError, match='protected_sources must be a list'):
        export.check(installed)


@pytest.mark.parametrize('instance', (None, 'acme'))
def test_an_instances_own_apps_go_along_without_drafts_and_can_be_proprietary(flat, tmp_path, instance):
    custom.create(flat, 'acme', 'visits')
    assert custom.apply(flat, 'acme', 'visits').ok
    custom.draft(flat, 'acme', 'visits')
    try:
        lines = []
        zipped = export.export(flat, tmp_path / 'acme.zip', instance=instance, log=lines.append)
        assert 'Apps: notes, visits (custom, acme); instances: acme' in lines
        with zipfile.ZipFile(zipped) as archive:
            names, manifest = archive.namelist(), json.loads(archive.read('manifest.json'))
        assert manifest['apps'] == ['notes'] and manifest['custom_apps'] == {'acme': ['visits']}
        assert 'instances/acme/custom_apps/visits/pyproject.toml' in names
        assert not [name for name in names if '.drafts' in name or '.previous' in name]

        copy = export.import_export(zipped, tmp_path / 'elsewhere/copy', trust=True, log=lambda line: None)
        assert read_lock(copy / 'instances/acme') == read_lock(flat / 'instances/acme')
        app = runtime(copy)
        try:
            assert app.database.create(app.registry.models['visitsitem'], title='Site visit').title == 'Site visit'
        finally:
            app.database.close()
    finally:
        forget('visits')

    pyproject = flat / 'instances/acme/custom_apps/visits/pyproject.toml'
    pyproject.write_text(pyproject.read_text().replace('[tool.evlet]', '[tool.evlet]\nproprietary = true'))
    with pytest.raises(export.Proprietary, match='may not leave this server: visits'):
        export.export(flat, tmp_path / 'b.zip', instance=instance)


def test_app_definition_declares_proprietary():
    assert AppDefinition().proprietary is False and AppDefinition(proprietary=True).proprietary is True
    with pytest.raises(ValueError, match='proprietary is True or False'):
        AppDefinition(proprietary=1)


def test_a_flat_app_carries_its_pyproject_declaration_into_its_definition(flat):
    from evlet.instances import load_definitions
    from evlet.packages import resolve_packages
    pyproject = flat / 'apps/notes/pyproject.toml'
    pyproject.write_text(pyproject.read_text().replace('[tool.evlet]', '[tool.evlet]\nproprietary = true'))
    (_, definition), = load_definitions(resolve_packages(flat, ['notes']))
    assert definition.proprietary is True


@pytest.fixture(scope='module')
def _endpoint_project(tmp_path_factory):
    root = template(tmp_path_factory, 'export-endpoint', legacy=False, install=True)
    endpoint.create(root, port=8000)
    endpoint.set_owner_password(root, PASSWORD)
    return root


@pytest.fixture
def served(tmp_path, _endpoint_project):
    root = copy_project(_endpoint_project, tmp_path / 'project')
    served, runtime = endpoint.application(root)
    runtime.app.initialize()
    yield served, runtime
    runtime.wait()
    runtime.app.database.close()


def test_export_create_always_asks_and_answers_a_download_link_that_expires(served, tmp_path, monkeypatch):
    from evlet.cli import project_tools
    served, runtime = served
    root, app = runtime.root, runtime.app
    add_records(root, 'From the portal')
    token, owner = connect(app)
    # MCP: it always asks, in development too, and says what leaves.
    asked = tool(app, token, 'call_service', {'service': 'export_create', 'arguments': {'instance': 'acme'}})
    assert asked['isError']
    waiting, = pending(owner)
    assert waiting['summary']['service'] == 'export_create' and 'Anyone who has the link' in waiting['summary']['warning']
    approve(owner)
    started = tool_result(tool(app, token, 'call_service', {'service': 'export_create', 'arguments': {'instance': 'acme'}}))
    runtime.wait()
    found = oplog.operation(root, started['operation'])
    assert found['kind'] == 'export_create' and found['result'] == 'ok' and found['origin'] == 'mcp'
    link = found['output'][-1]
    assert link.startswith('Download: http://127.0.0.1:8000/_/project/download/') and link.endswith(' UTC)')
    path = link.split()[1].removeprefix('http://127.0.0.1:8000')
    status, body, headers = http(served, 'GET', path)
    assert status == 200 and headers[b'content-type'] == b'application/zip' and b'attachment' in headers[b'content-disposition']
    (tmp_path / 'downloaded.zip').write_bytes(body)
    copy = export.import_export(tmp_path / 'downloaded.zip', tmp_path / 'other/copy', trust=True, log=lambda line: None)
    assert titles(copy) == ['From the portal']
    # A wrong token, another host, or an expired link: 404.
    assert http(served, 'GET', path[:-3] + 'abc')[0] == 404
    assert http(served, 'GET', path, headers={b'host': b'evil.example'})[0] in (400, 403, 404, 421)
    monkeypatch.setattr(project_tools, 'DOWNLOAD_SECONDS', -1)
    runtime.downloads = {key: (zipped, 0) for key, (zipped, _) in runtime.downloads.items()}
    assert http(served, 'GET', path)[0] == 404
    runtime.exports()
    assert not list((root / '.evlet/exports').glob('*.zip')), 'an expired export is removed'
    # A proprietary app is refused at once, naming it, with nothing started.
    pyproject = root / 'apps/notes/pyproject.toml'
    pyproject.write_text(pyproject.read_text().replace('[tool.evlet]', '[tool.evlet]\nproprietary = true'))
    person = client(app)
    status, data, _ = person('POST', '/api/_services/export_create', {})
    assert status == 422 and 'proprietary' in data['fields']['project'] and 'notes' in data['fields']['project']
    assert [row['kind'] for row in oplog.operations(root)] == ['export_create']

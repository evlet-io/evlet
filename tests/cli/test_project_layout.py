"""evlet setup, the project folder and its discovery, app and instance names, and instance config.py."""

from pathlib import Path
import subprocess

import pytest

from evlet import User
from evlet.cli import setup as setting
from evlet.cli.app import create_app
from evlet.cli.main import main
from evlet.cli.project import project_root
from evlet.cli.setup import create_environment as REAL_ENVIRONMENT, setup
from evlet.instances import load_runtime, read_instance, read_lock
from support_cli import runtime


def test_setup_creates_the_containers_and_never_overwrites(tmp_path):
    root = setup(tmp_path / 'p')
    assert sorted(path.name for path in root.iterdir()) == ['.venv', 'apps', 'instances', 'project.json']
    with pytest.raises(FileExistsError):
        setup(root)
    assert not list(root.rglob('*.sqlite3'))


class FakeInstaller(list):
    """The commands create_environment ran; ok decides how pip exits."""
    ok = True


@pytest.fixture
def pip(monkeypatch):
    """The real create_environment with a fake venv builder and pip."""
    monkeypatch.setattr(setting, 'create_environment', REAL_ENVIRONMENT)
    calls = FakeInstaller()
    monkeypatch.setattr(setting.venv.EnvBuilder, 'create', lambda self, path: Path(path).mkdir())

    def run(command, **values):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0 if calls.ok else 1, stdout='', stderr='no matching distribution')
    monkeypatch.setattr(setting.subprocess, 'run', run)
    return calls


def test_setup_installs_the_framework_with_the_environment_pip(tmp_path, pip):
    target = setting.setup(tmp_path / 'project', framework='/local/reviewed.whl')
    python = str(setting.python_in(target))
    # The interpreter's bundled pip installs the framework; setup never replaces pip itself.
    assert pip == [[python, '-m', 'pip', 'install', '--disable-pip-version-check', '/local/reviewed.whl'],
                   [python, '-I', '-c', 'import evlet, uvicorn, packaging']]
    assert (target / '.venv/evlet-project.json').is_file()


def test_a_failed_environment_removes_only_the_new_project(tmp_path, pip):
    pip.ok = False
    sibling = tmp_path / 'existing'
    sibling.mkdir()
    (sibling / 'keep').write_text('untouched')
    with pytest.raises(RuntimeError, match='Project environment preparation failed: no matching distribution'):
        setting.setup(tmp_path / 'project', framework='/local/reviewed.whl')
    assert len(pip) == 1 and not (tmp_path / 'project').exists() and (sibling / 'keep').read_text() == 'untouched'


def test_the_project_is_found_from_a_child_folder_or_given(project, monkeypatch):
    monkeypatch.chdir(project / 'apps/notes/notes/models')
    assert project_root() == project and project_root(project) == project
    with pytest.raises(ValueError, match='No Evlet project'):
        project_root(project / 'apps')


@pytest.mark.parametrize('name, message', [
    ('../outside', None), ('A', None), ('class', None), ('a-b', None), ('', None), ('_app', None), ('evlet', None), ('json', None),
    ('uvicorn', 'conflicts'), ('packaging', 'conflicts'), ('boto3', 'conflicts'),
])
def test_invalid_app_names_leave_no_app(project, name, message):
    before = set((project / 'apps').iterdir())
    with pytest.raises(ValueError, match=message):
        create_app(project, name)
    assert set((project / 'apps').iterdir()) == before


def test_the_scaffold_keeps_underscores_and_the_supported_evlet_range(project):
    from evlet.cli.install import install
    create_app(project, 'shop_x', legacy=True)
    install(project, 'acme', app_name='shop_x', trust=True)
    assert 'shop_xitem' in runtime(project).registry.models
    metadata = (project / 'apps/shop_x/pyproject.toml').read_text()
    assert 'evlet>=0.5.0,<0.6' in metadata and 'title = "Shop X"' in metadata


def test_a_new_instance_has_config_and_an_empty_lock_and_no_database(project):
    path = project / 'instances/acme'
    assert {item.name for item in path.iterdir()} == {'config.py', 'apps.lock'} and read_lock(path) == {'apps': {}}
    text = (path / 'config.py').read_text()
    assert 'database=' not in text and 'storage=' not in text
    assert (read_instance(path).database, read_instance(path).storage) == ('sqlite', 'local')


@pytest.mark.parametrize('config, message', [
    ('Instance(name="acme", database="sqlite", storage="local", domain=None)', None),
    ('Instance(name="acme", database="postgresql")', '0.4.4 is the last version that supports it'),
    ('Instance(name="acme", database="mysql")', 'supports isolated SQLite databases'),
])
def test_older_config_files_load_or_say_why_not(project, config, message):
    path = project / 'instances/acme'
    (path / 'config.py').write_text(f'from evlet import Instance\n\ninstance = {config}\n')
    if message is None:
        assert read_instance(path).name == 'acme'
    else:
        with pytest.raises(ValueError, match=message):
            read_instance(path)


def test_config_security_sets_the_starting_sign_in_rules(installed):
    from evlet import Security
    config = installed / 'instances/acme/config.py'
    original = config.read_text()
    config.write_text(original + '\nfrom evlet import Security\nsecurity = Security(session_hours=8, lockout=4, password_min=20)\n')
    app = runtime(installed)
    try:
        auth, controls = app.business.auth, app.business.controls
        assert (auth.session_hours, auth.lockout, auth.password_min) == (8, 4, 20)
        scope = {'headers': [(b'host', b'127.0.0.1:8000')], 'client': ('127.0.0.1', 1)}
        settings = controls.state(User(1, 'admin', 'admin'), scope)['settings']
        assert settings['security.session_hours'] == {'file': 8, 'value': 8} and settings['security.lockout'] == {'file': 4, 'value': 4}
        # Controls only make sessions and the lockout stricter; the password minimum for everyone but admins goes
        # either way, and admins keep config.py's.
        for key, value in (('security.session_hours', 9), ('security.lockout', 5), ('security.password_min', 0), ('security.password_min', 65)):
            with pytest.raises(ValueError):
                controls.check_setting(key, value)
        assert controls.check_setting('security.password_min', 1) == 1 and auth.minimum('admin') == 20
        assert controls.check_setting('security.session_hours', 2) == 2 and controls.check_change('setting', 'security.lockout', 4) is None
    finally:
        app.database.close()
    for bad in ('Security(session_hours=0)', 'Security(session_hours=169)', 'Security(lockout=2)', 'Security(lockout=51)',
                'Security(password_min=0)', 'Security(password_min=65)', 'Security(two_step="yes")', 'Security(lockout=True)', '{"lockout": 4}'):
        config.write_text(original + f'\nfrom evlet import Security\nsecurity = {bad}\n')
        with pytest.raises(ValueError):
            load_runtime(installed, 'acme')
    assert Security() == Security(session_hours=12, lockout=5, password_min=15, admin_two_step=True, two_step=False, admin_sign_in=False)


def test_the_cli_lists_apps_and_instances(project, capsys):
    main(['--project', str(project), 'app', '--list'])
    assert 'notes\t0.1.0' in capsys.readouterr().out
    main(['instance', '--list', '--project', str(project)])
    assert 'acme\tno installed apps' in capsys.readouterr().out


def test_the_playground_ignores_a_customer_database_variable(tmp_path, monkeypatch):
    from evlet.cli.playground import playground_app
    customer = tmp_path / 'customer.sqlite3'
    customer.write_bytes(b'preserve existing database')
    monkeypatch.setenv('EVLET_DATABASE', str(customer))
    app = playground_app(tmp_path / 'demo')
    try:
        assert app.database.path != customer and customer.read_bytes() == b'preserve existing database'
        assert app.database.count(app.registry.models['customer']) == 1
    finally:
        app.database.close()


def test_the_offline_docs_renderer_escapes_html_and_unsafe_links():
    from evlet.cli.docs import render_markdown
    html = render_markdown('<script>alert(1)</script>\n[x](javascript:alert)\n```python\nx = 1\n```')
    assert '<script>' not in html and 'href="javascript:' not in html and '<pre><code>x = 1' in html

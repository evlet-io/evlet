"""evlet sites: put, publish, roll back and delete from the command line; backups keep the sites folder."""

import functools
import socket
import stat
import sys
import tarfile

import pytest

from evlet.cli import proxy
from evlet.cli.app import create_app
from evlet.cli.instance import create_instance, set_domain
from evlet.cli.main import main
from evlet.cli.setup import setup
from evlet.instances import load_runtime
from support import http
from support_ops import HERE, PAGE, here, on


@pytest.fixture
def web(tmp_path, monkeypatch, cached_distributions):
    """A project with the notes app installed in instance acme, served on erp.acme.com."""
    import importlib
    monkeypatch.setattr(importlib.import_module('evlet.cli.setup'), 'create_environment', lambda root, framework: (root / '.venv').mkdir())
    root = setup(tmp_path / 'project').resolve()
    create_app(root, 'notes')
    create_instance(root, 'acme')
    set_domain(root, 'acme', 'erp.acme.com')
    main(['install', 'notes', '--instance', 'acme', '--trust', '--no-host', '--project', str(root)])
    monkeypatch.setattr(proxy, 'check', functools.partial(proxy.check, resolve=lambda host, port, proto: HERE))
    monkeypatch.setattr(socket, 'getaddrinfo', lambda host, port, **options: here(host, port))
    yield root
    for name in list(sys.modules):
        if name == 'notes' or name.startswith('notes.'):
            del sys.modules[name]


def runtime(root, name='acme'):
    app = load_runtime(root, name)
    app.initialize()
    return app


def test_evlet_sites_puts_publishes_rolls_back_and_backups_keep_the_sites_folder(web, capsys, tmp_path):
    folder = tmp_path / 'build'
    (folder / 'assets').mkdir(parents=True)
    (folder / 'index.html').write_text(PAGE.format('Home', 'From the CLI'))
    (folder / 'assets/site-1a2b3c4d.css').write_text('body{}')
    (folder / '.DS_Store').write_text('x')
    project = ['--project', str(web)]
    main(['sites', 'create', 'acme', 'home', '--routing', 'pages', *project])
    assert 'Created site home' in capsys.readouterr().out
    main(['sites', 'put', 'acme', 'home', str(folder), *project])
    captured = capsys.readouterr()
    assert 'Wrote 2 file(s) to the draft of home' in captured.out and '.DS_Store' in captured.err
    main(['sites', 'files', 'acme', 'home', *project])
    assert 'assets/site-1a2b3c4d.css' in capsys.readouterr().out
    main(['sites', 'publish', 'acme', 'home', '--note', 'first', *project])
    assert 'Published home release' in capsys.readouterr().out
    main(['host', 'add', 'acme', 'home.acme.com', '--root', 'home', '--live', '--ip', '203.0.113.7', *project])
    capsys.readouterr()
    main(['sites', 'list', 'acme', *project])
    assert 'home.acme.com' in capsys.readouterr().out.splitlines()[1]
    (folder / 'index.html').write_text(PAGE.format('Home', 'Second'))
    main(['sites', 'put', '--instance', 'acme', 'home', str(folder / 'index.html'), *project])
    main(['sites', 'publish', 'acme', 'home', *project])
    capsys.readouterr()
    app = runtime(web)
    try:
        status, body, headers = http(app, 'GET', '/', headers=on('home.acme.com'))
        assert status == 200 and b'Second' in body and headers[b'cache-control'] == b'no-cache'
    finally:
        app.database.close()
    main(['sites', 'rollback', 'acme', 'home', *project])
    assert 'serves release' in capsys.readouterr().out
    main(['sites', 'releases', 'acme', 'home', *project])
    releases = capsys.readouterr().out.splitlines()
    assert len(releases) == 3 and '(current)' in releases[2] and 'first' in releases[2]
    app = runtime(web)
    try:
        assert b'From the CLI' in http(app, 'GET', '/', headers=on('home.acme.com'))[1]
    finally:
        app.database.close()
    # evlet backup archives the sites folder with the database; restore leaves it as it is.
    main(['backup', 'acme', *project])
    out = capsys.readouterr().out
    archive = next(web.glob('instances/acme/data/backups/*-sites.tar.gz'))
    assert 'Sites:' in out and stat.S_IMODE(archive.stat().st_mode) == 0o600
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert 'sites/home/draft/index.html' in names and any(name.endswith('/files/assets/site-1a2b3c4d.css') for name in names)
    backup = next(item for item in web.glob('instances/acme/data/backups/*.sqlite3') if '-' not in item.name)
    main(['sites', 'put', 'acme', 'home', str(folder / 'index.html'), '--as', 'later.html', *project])
    main(['restore', str(backup), '--instance', 'acme', '--yes', 'acme', *project])
    capsys.readouterr()
    assert (web / 'instances/acme/sites/home/draft/later.html').is_file()
    app = runtime(web)
    try:
        assert b'From the CLI' in http(app, 'GET', '/', headers=on('home.acme.com'))[1]
    finally:
        app.database.close()
    with pytest.raises(SystemExit):
        main(['sites', 'delete', 'acme', 'home', '--yes', *project])
    assert 'Remove that host first' in capsys.readouterr().err
    main(['host', 'remove', 'acme', 'home.acme.com', *project])
    main(['sites', 'delete', 'acme', 'home', '--yes', *project])
    assert 'Deleted site home' in capsys.readouterr().out and not (web / 'instances/acme/sites/home').exists()

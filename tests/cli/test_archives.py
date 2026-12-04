"""Archives (docs/operations/archives.md): archive and unarchive an instance or a whole project, the read-only scan
that takes ids from the databases and project.json, and trash, the shell's only permanent delete. Real projects,
real SQLite, real folders."""

import errno
import json
import os
from pathlib import Path
import shutil

import pytest

from evlet.cli import archives, core, endpoint, site
from evlet.cli.main import main
from evlet.cli.project import instance_guard
from evlet.instances import read_lock, read_project
from support_cli import copy_project, new_project


def entry_of(found):
    return json.loads((found.path / archives.FILE).read_text())


def test_the_archive_root_is_evlet_archives_or_the_agents_or_the_home_folder(monkeypatch, tmp_path, archive_root):
    assert archives.root() == archive_root
    monkeypatch.delenv('EVLET_ARCHIVES')
    assert archives.root(tmp_path / 'srv') == tmp_path / 'srv' / 'evlet-archives'
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    assert archives.root() == tmp_path / 'home' / 'evlet-archives'


def test_an_instance_is_archived_whole_with_a_final_backup_and_restored_with_the_same_id(installed, archive_root):
    path = installed / 'instances/acme'
    identity, record = archives.instance_id(path), read_project(installed)
    (path / 'files').mkdir(exist_ok=True)
    (path / 'files/note.txt').write_text('kept')
    lines = []
    found = archives.archive_instance(installed, 'acme', reason='closing acme', out=lines.append)
    assert not path.exists() and found.kind == 'instance' and found.state == 'archived'
    assert (found.id, found.name, found.project, found.by, found.reason) == (identity['id'], 'acme', record['id'], 'cli', 'closing acme')
    assert found.path.parent == archive_root and found.path.name == f'instance-acme-{identity["id"][-6:]}'
    kept = found.content
    assert kept == found.path / 'acme' and (kept / 'files/note.txt').read_text() == 'kept'
    assert [item.suffix for item in (kept / 'data/backups').iterdir()] and any('Final backup of acme' in line for line in lines)
    meta = entry_of(found)
    assert meta['original'] == str(path) and meta['size'] > 0 and meta['kind'] == 'instance'
    assert archives.scan() == [found] and archives.find(identity['id'][:5]) == found
    # Back where it came from, with the same id; the entry is gone.
    restored = archives.unarchive(identity['id'])
    assert restored == path and archives.instance_id(path) == identity and read_lock(path)['apps']
    assert archives.scan() == [] and list(archive_root.iterdir()) == []


def test_archive_refuses_an_instance_in_use_or_without_a_database(installed, tmp_path):
    with instance_guard(installed / 'instances/acme', serving=True):
        with pytest.raises(ValueError, match='in use'):
            archives.archive_instance(installed, 'acme')
    assert (installed / 'instances/acme/config.py').is_file() and archives.scan() == []
    empty = new_project(tmp_path / 'empty')  # acme has no app installed, so no database
    with pytest.raises(ValueError, match='no database yet'):
        archives.archive_instance(empty, 'acme')
    with pytest.raises(ValueError, match='does not exist'):
        archives.archive_instance(installed, 'nobody')


def test_the_archive_root_may_not_be_inside_the_project(installed, monkeypatch):
    monkeypatch.setenv('EVLET_ARCHIVES', str(installed / 'kept'))
    with pytest.raises(ValueError, match='cannot be inside'):
        archives.archive_instance(installed, 'acme')
    assert (installed / 'instances/acme/config.py').is_file()


def test_ids_come_from_inside_a_renamed_folder_a_disagreeing_archive_json_and_unknown_folders(installed, archive_root):
    found = archives.archive_instance(installed, 'acme')
    renamed = found.path.rename(archive_root / 'my old acme')
    again, = archives.scan()
    assert again.id == found.id and again.path == renamed and again.state == 'archived'
    meta = entry_of(again)
    (renamed / archives.FILE).write_text(json.dumps({**meta, 'id': '01hc1sd9vc1ye'}))
    shown, = archives.scan()
    assert shown.id == found.id and shown.state == 'mismatch' and '01hc1sd9vc1ye' in shown.warning
    (renamed / archives.FILE).unlink()
    assert archives.scan()[0].id == found.id and 'no archive.json' in archives.scan()[0].warning
    stray = archive_root / 'holiday photos'
    stray.mkdir()
    (stray / 'beach.jpg').write_bytes(b'x')
    unknown = next(item for item in archives.scan() if item.kind == 'unknown')
    assert unknown.id is None and unknown.state == 'unknown' and unknown.path == stray
    with pytest.raises(ValueError, match='No archive'):
        archives.trash('holiday', confirm='holiday')
    assert (stray / 'beach.jpg').exists()
    # Without archive.json, a restore needs --to.
    with pytest.raises(ValueError, match='--to'):
        archives.unarchive(found.id)
    assert archives.unarchive(found.id, to=installed / 'instances/acme') == installed / 'instances/acme'


def test_unarchive_refuses_an_existing_path_a_live_id_and_an_archived_project(installed, archive_root):
    path = installed / 'instances/acme'
    found = archives.archive_instance(installed, 'acme')
    path.mkdir()
    with pytest.raises(ValueError, match='already exists'):
        archives.unarchive(found.id)
    path.rmdir()
    # A copy of the same instance is live under another name: one id would be served twice.
    shutil.copytree(found.content, installed / 'instances/copy')
    with pytest.raises(ValueError, match='already live'):
        archives.unarchive(found.id)
    shutil.rmtree(installed / 'instances/copy')
    # The project itself is archived: restore it first.
    project = archives.archive_project(installed)
    with pytest.raises(ValueError, match=f'evlet archives restore {project.id}'):
        archives.unarchive(found.id)
    assert {item.kind for item in archives.scan()} == {'project', 'instance'}


def test_a_project_is_archived_with_its_instances_and_comes_back_with_a_new_venv(installed, archive_root, tmp_path):
    (installed / '.evlet/builds').mkdir(parents=True, exist_ok=True)
    (installed / '.evlet/builds/x').write_text('built')
    record, identity = read_project(installed), archives.instance_id(installed / 'instances/acme')
    lines = []
    found = archives.archive_project(installed, by='mcp', out=lines.append)
    assert not installed.exists() and (found.kind, found.id, found.name, found.by) == ('project', record['id'], 'project', 'mcp')
    kept = found.content
    assert archives.instance_id(kept / 'instances/acme') == identity and (kept / 'apps/notes').is_dir()
    assert not (kept / '.venv').exists() and not (kept / '.evlet/builds').exists()
    assert list((kept / 'instances/acme/data/backups').iterdir()) and entry_of(found)['instances'] == {'acme': identity['id']}
    assert [item.kind for item in archives.scan()] == ['project']  # its instances are inside it, not separate archives
    # Another project with the same id is live beside the destination: refused.
    twin = copy_project(kept, tmp_path / 'twin')
    with pytest.raises(ValueError, match='already live'):
        archives.unarchive(found.id)
    shutil.rmtree(twin)
    restored = archives.unarchive(found.id[:6], live={})
    assert restored == installed and read_project(installed) == record and (installed / '.venv').is_dir()
    assert archives.instance_id(installed / 'instances/acme') == identity and archives.scan() == []


def test_a_project_with_a_running_endpoint_is_refused(installed, monkeypatch):
    endpoint.create(installed, port=8000)
    monkeypatch.setattr(endpoint, 'running', lambda root: True)
    with pytest.raises(ValueError, match='endpoint is running'):
        archives.archive_project(installed)
    assert (installed / 'project.json').is_file()


def test_across_disks_the_folder_is_copied_verified_and_then_removed(tmp_path):
    source = tmp_path / 'source'
    (source / 'data').mkdir(parents=True)
    (source / 'data/database.sqlite3').write_bytes(os.urandom(4096))
    (source / '.venv/bin').mkdir(parents=True)
    (source / '.venv/bin/python').write_text('')
    (source / 'link').symlink_to('data')

    def other_disk(a, b):
        raise OSError(errno.EXDEV, 'Invalid cross-device link')
    lines = []
    assert archives.move(source, tmp_path / 'target', skip=('.venv',), rename=other_disk, out=lines.append) == 'copy'
    target = tmp_path / 'target'
    assert not source.exists() and (target / 'data/database.sqlite3').stat().st_size == 4096
    assert (target / 'link').is_symlink() and not (target / '.venv').exists() and 'another disk' in lines[0]

    def refused(a, b):
        raise OSError(errno.EACCES, 'Permission denied')
    with pytest.raises(PermissionError):
        archives.move(target, tmp_path / 'third', rename=refused)
    assert target.exists() and not (tmp_path / 'third').exists()


def test_trash_needs_the_full_id_and_logs_before_it_removes(installed, archive_root):
    found = archives.archive_instance(installed, 'acme')
    with pytest.raises(ValueError, match='type the full id'):
        archives.trash(found.id[:6], confirm=found.id[:6])
    assert found.path.exists() and archives.read_log() == []
    seen = []

    def log(line):
        assert found.path.exists() and archives.read_log()[-1] == line  # written before anything is removed
        seen.append(line)
    archives.trash(found.id[:6], confirm=found.id, log=log)
    assert not found.path.exists() and archives.scan() == []
    entry, = archives.read_log()
    assert entry == seen[0] and (entry['action'], entry['kind'], entry['id'], entry['name']) == ('trash', 'instance', found.id, 'acme')


def test_an_id_found_twice_is_refused(installed, archive_root):
    first = archives.archive_instance(installed, 'acme')
    shutil.copytree(first.path, archive_root / 'a copy someone made')
    with pytest.raises(ValueError, match='several archives'):
        archives.unarchive(first.id)
    with pytest.raises(ValueError, match='at least its first 4'):
        archives.find('01h')


def test_a_standalone_instance_unit_and_caddy_site_are_shown_then_removed_with_apply(installed, tmp_path, monkeypatch):
    unit, caddy_site = tmp_path / 'evlet-acme.service', tmp_path / 'evlet-acme.caddy'
    unit.write_text('[Unit]\n')
    caddy_site.write_text('erp.acme.com {}\n')
    monkeypatch.setattr(site, 'installed', lambda name: (unit, caddy_site))
    steps = archives.unit_steps('acme')
    assert steps[0] == ['sudo', 'systemctl', 'disable', '--now', 'evlet-acme'] and steps[-1] == ['sudo', 'systemctl', 'reload', 'caddy']
    lines = []
    archives.archive_instance(installed, 'acme', out=lines.append)
    assert any('Remove them with these steps' in line for line in lines) and any('systemctl disable --now evlet-acme' in line for line in lines)
    monkeypatch.setattr(site, 'installed', lambda name: (tmp_path / 'none.service', tmp_path / 'none.caddy'))
    assert archives.unit_steps('acme') == []


def test_the_shell_commands(installed, capsys, monkeypatch):
    identity = archives.instance_id(installed / 'instances/acme')
    main(['--project', str(installed), 'instance', '--delete', 'acme', '--yes', '--reason', 'old'])
    out = capsys.readouterr().out
    assert f'evlet archives restore {identity["id"]}' in out and not (installed / 'instances/acme').exists()
    main(['archives'])
    out = capsys.readouterr().out
    assert 'KIND' in out and identity['id'] in out and 'instance' in out
    main(['archives', '--json'])
    listed, = json.loads(capsys.readouterr().out)
    assert listed['id'] == identity['id'] and listed['reason'] == 'old' and listed['by'] == 'cli'
    main(['archives', '--restore', identity['id'][:6]])
    assert (installed / 'instances/acme/config.py').is_file() and 'restored' in capsys.readouterr().out
    main(['--project', str(installed), 'instance', '--archive', 'acme', '--yes'])
    capsys.readouterr()
    with pytest.raises(SystemExit):
        main(['archives', 'trash', identity['id']])  # no terminal and no --yes: nothing is removed
    assert '--yes' in capsys.readouterr().err and archives.scan()
    with pytest.raises(SystemExit):
        main(['archives', 'trash', identity['id'], '--yes', identity['id'][:6]])
    assert archives.scan()
    main(['archives', 'trash', identity['id'], '--yes', identity['id']])
    assert archives.scan() == [] and 'removed for good' in capsys.readouterr().out
    assert Path(archives.root(), archives.LOG).is_file()

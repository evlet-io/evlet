"""Edges people meet: Sequence dates in the instance timezone, attachment names, ended CLI input and dev --watch."""

import base64
import getpass

import pytest

from evlet import Database, Model, Registry, Rule, Sequence, Text
from support import client

ALL = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}


class Docket(Model):
    permissions = ALL
    code = Sequence('D{year}{month}-{n:03}')
    title = Text(default='')


def test_a_raw_session_dates_a_sequence_in_the_database_timezone(tmp_path, monkeypatch):
    from evlet import database as module
    database = Database(tmp_path / 'db.sqlite3', Registry(Docket))
    database.initialize()
    database.timezone = 'Pacific/Kiritimati'
    zones = []
    monkeypatch.setattr(module, 'today', lambda zone: zones.append(zone) or '2027-01-01')
    try:
        with database.transaction() as tx:
            assert tx.create(Docket, title='raw').code == 'D202701-001'
        assert set(zones) == {'Pacific/Kiritimati'}
    finally:
        database.close()


def test_attachment_names_refuse_bidi_format_and_control_characters(secured):
    admin = client(secured)
    project = admin('POST', '/api/project', {'title': 'Files'})[1]
    path = f'/api/project/{project["id"]}/attachments'
    content = base64.b64encode(b'x').decode()
    for name in ('invoice‮fdp.exe', 'a⁦b.pdf', 'zero​width.txt', 'del\x7f.txt', 'c1\x85.txt'):
        assert admin('POST', path, {'name': name, 'content': content})[0] == 422, repr(name)
    assert admin('POST', path, {'name': 'Rechnung März.pdf', 'content': content})[0] == 201


def test_a_command_whose_input_ends_fails_cleanly(tmp_path, monkeypatch, capsys):
    import importlib
    from evlet.cli.instance import create_instance
    from evlet.cli.main import main
    from evlet.cli.setup import setup
    monkeypatch.setattr(importlib.import_module('evlet.cli.setup'), 'create_environment', lambda root, framework: (root / '.venv').mkdir())
    root = setup(tmp_path / 'project').resolve()
    create_instance(root, 'acme')

    def ended(prompt=''):
        raise EOFError
    monkeypatch.setattr(getpass, 'getpass', ended)
    with pytest.raises(SystemExit) as exit_:
        main(['users', 'set-password', 'acme', 'admin', '--project', str(root)])
    assert exit_.value.code == 1
    assert 'Input ended before the command finished. Nothing was changed.' in capsys.readouterr().err


def test_dev_watch_is_accepted_and_documented_as_unneeded():
    from evlet.cli.main import parser
    assert parser().parse_args(['dev', '--watch']).watch is True
    assert 'always reloads' in parser()._subparsers._group_actions[0].choices['dev'].format_help()

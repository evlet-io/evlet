"""The secret key file: one format with strict checks, rotation, and one key for connectors and two-step sign-in."""

import base64
import os

import pytest

from evlet import secrets as vault
from evlet.auth import User
from evlet.secrets import SecretKey, rotate
from evlet.settings import totp
from support_access import enrol, sign_in, step


def test_the_secret_key_uses_one_file_format_and_strict_checks(tmp_path, monkeypatch):
    path = tmp_path / 'secret.key'
    sealed = vault.seal(path, b'value', 'two_step:1', create=True)
    assert vault.open(path, sealed, 'two_step:1') == b'value'
    with pytest.raises(vault.SecretKeyError):
        vault.open(path, sealed, 'two_step:2')
    # URL-safe base64, one key per line, mode 0600.
    assert len(base64.urlsafe_b64decode(path.read_text().strip() + '=')) == 32 and path.stat().st_mode & 0o777 == 0o600
    # Rotation: a new first key seals, the old one still opens.
    key = vault.SecretKey(path)
    key.write([os.urandom(32), *key.keys()])
    assert vault.open(path, sealed, 'two_step:1') == b'value' and vault.seal(path, b'x', 'p')[1:5] != sealed[1:5]
    os.chmod(path, 0o644)
    assert not vault.available(path)
    with pytest.raises(vault.SecretKeyError, match='chmod 600'):
        vault.open(path, sealed, 'two_step:1')
    os.chmod(path, 0o600)
    link = tmp_path / 'link.key'
    link.symlink_to(path)
    assert not vault.available(link)
    # Without a file, nothing is created unless asked; available(existing=True) needs the key there.
    missing = tmp_path / 'none.key'
    assert vault.available(missing) and not vault.available(missing, existing=True)
    with pytest.raises(vault.SecretKeyError, match='missing'):
        vault.seal(missing, b'x', 'p')
    assert not missing.exists()
    monkeypatch.setenv(vault.KEY_ENV, base64.urlsafe_b64encode(os.urandom(32)).decode())
    assert vault.available(None) and vault.open(None, vault.seal(None, b'env', 'p'), 'p') == b'env'


def test_one_key_and_one_rotation_cover_connectors_two_step_and_backup_codes(settled, tmp_path, monkeypatch):
    monkeypatch.delenv(vault.KEY_ENV, raising=False)
    app = settled
    _, raw, codes = enrol(app, 'editor')
    body = {'settings': {'address': 'help@example.test', 'host': 'imap.example.test', 'port': 993, 'security': 'ssl'},
            'secrets': {'password': 'mail secret'}}
    app.business.connectors.save(User(1, 'admin', 'admin'), 'imap:support', body)
    key_file = tmp_path / 'secret.key'
    # Connectors seal with the same key file as two-step sign-in.
    assert app.business.connectors.key.path == key_file and len(key_file.read_text().split()) == 1
    before = key_file.read_text()
    assert rotate(app.database.path, SecretKey(key_file)) == (3, [])
    assert key_file.read_text() != before and len(key_file.read_text().split()) == 1
    assert app.business.connectors.values('imap:support')['password'] == 'mail secret'
    assert sign_in(app, 'editor', codes[0])[0] == 200
    # The enrolment used the current code; the next one opens the rotated secret.
    assert sign_in(app, 'editor', totp(raw, step(1)))[0] == 200

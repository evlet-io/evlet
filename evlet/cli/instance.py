"""Create lightweight customer instance directories."""

import os
from pathlib import Path
import tempfile

from .project import child, atomic_json
from ..instances import Instance


SECURITY = """
# Sign-in rules. Admin accounts follow these only. Controls can change the password
# minimum and two-step sign-in for everyone else, in either direction.
#   password_min: 1 to 64 characters. 1 means no rule: even "1" is a password.
#   admin_two_step: admins, the built-in Administrator too, must use two-step sign-in.
#   two_step: everyone else must use it too. Controls can turn this on or off.
#   admin_sign_in: the sign-in page opens with the username admin filled in.
security = Security(password_min=15, admin_two_step=True, two_step=False, admin_sign_in=False)
"""


def config_text(name, domain=None, extra=None):
    """The config.py that evlet instance writes, optionally with a domain and one more Instance argument."""
    return (f'from evlet import Instance, Security\n\ninstance = Instance(name={name!r}, domain={domain!r}' + (', ' + extra if extra else '') + ')\n'
            + SECURITY)


def untouched(text, name):
    """Whether config.py is still what evlet instance wrote (current text, or the older one without Security)."""
    return text in (config_text(name), f'from evlet import Instance\n\ninstance = Instance(name={name!r}, domain=None)\n')


def set_domain(root, name, domain, extra=None):
    """Give a new instance its public host. Returns False when config.py already has it.

    Only the untouched config.py that evlet instance wrote is rewritten; an edited one is left for its owner."""
    path = child(root, 'instances', name)
    config = path / 'config.py'
    text = config.read_text(encoding='utf-8')
    from ..instances import read_instance
    if read_instance(path).domain == domain:
        return False
    if not untouched(text, name):
        raise ValueError(f'instances/{name}/config.py was edited. Set domain={domain!r} there yourself, then run the same command again')
    Instance(name, domain=domain)
    target = config.with_name('.config.py.new')
    target.write_text(config_text(name, domain, extra), encoding='utf-8')
    os.replace(target, config)
    return True


def create_instance(root, name):
    from ..instances import shared_project
    from ..secrets import SecretKey
    Instance(name)
    target = child(root, 'instances', name)
    if target.exists():
        raise ValueError(f'Instance already exists: {name}')
    with tempfile.TemporaryDirectory(prefix='.create-', dir=root / 'instances') as directory:
        stage = Path(directory) / name
        stage.mkdir(mode=0o700)
        (stage / 'config.py').write_text(config_text(name), encoding='utf-8')
        atomic_json(stage / 'apps.lock', {'apps': {}})
        if shared_project(root):
            SecretKey(stage / 'secret.key').keys(create=True)  # in its sandbox the instance cannot make it (evlet/sandbox.py)
        os.rename(stage, target)
    return target


def new_id(root, name):
    """Give an instance a new id (a copied folder keeps the original's). Refuses while it serves.

    Returns (old id, new id)."""
    from ..framework import instance_identity, new_instance_id
    from ..writes import file_transaction
    from .project import instance_guard
    path = child(root, 'instances', name)
    database = path / 'data/database.sqlite3'
    if not (path / 'config.py').is_file():
        raise ValueError(f'Instance does not exist: {name}')
    if not database.is_file() or database.is_symlink():
        raise ValueError(f'Instance {name} has no database yet; it gets its id when an app is installed')
    with instance_guard(path):
        with file_transaction(database, write=True) as connection:
            old = instance_identity(connection)
            if old is None:
                raise ValueError(f'Instance {name} has no id yet; run evlet migrate {name} first')
            return old['id'], new_instance_id(connection, name)

"""Controls: roles, overrides, the audit log and the config version behind /controls."""

from dataclasses import replace
import ipaddress
import json
import re
from threading import Lock
import time
from types import MappingProxyType
from urllib.parse import parse_qs, quote

from .auth import PORTAL, RESERVED_ROLES, ROLE_ID, ROLES, AccessError, LocalAuth, User, is_administrator
from .controls_system import System
from .customization import Customization, activated, instance_fields
from .fields import Layer
from .fields import Link
from .adapter import Column, IntegrityError, OperationalError, TableDefinition
from .database import NotFoundError
from .identity import path_id
from .models import ValidationError, checked_body
from .periods import TABLE as PERIOD_LOCKS
from .unsaved import LIMITS as UNSAVED_LIMITS
from . import model_keyed, qb, writes
from .permissions import CORRECTIONS, Policy, Rule, default_rule, own_customer, scope_condition

OPERATIONS = ('read', 'create', 'update', 'delete', 'activity', 'print', *CORRECTIONS)
KINDS = ('perm', 'field', 'custom', 'layout', 'list', 'naming', 'setting', 'state', 'rule')
# Workspace overrides share the table but have their own routes (/api/_controls/workspaces), not POST /overrides.
OVERRIDE_KINDS = ('perm', 'field', 'custom', 'layout', 'list', 'naming', 'setting', 'workspace', 'state', 'rule')
WORKSPACE_ACCESS = 'Customizing workspaces needs an admin, or a role with "Customize workspaces" on.'
PAGES = ('overview', 'attention', 'users', 'roles', 'permissions', 'security', 'settings', 'connectors', 'email', 'mcp', 'eva', 'usage', 'log', 'keys',
         'models', 'naming', 'periods', 'prints', 'currencies', 'apps', 'routing', 'sites', 'proxy', 'jobs', 'backups', 'overrides', 'audit', 'system')
SETTINGS = MappingProxyType({
    # Password minimum and two-step sign-in apply to everyone but admins, whose rules come only from config.py.
    'security.password_min': 15, 'security.session_hours': 12, 'security.lockout': 5,
    'security.two_step': False, 'security.two_step_roles': [], 'security.controls_ips': [],
    # Roles that open Controls (other than admin, whose rule comes from config.py) must use two-step sign-in.
    # On by default; only an admin can switch it off.
    'security.controls_two_step': True,
    'mcp.enabled': True, 'mcp.allow_writes': False, 'mcp.rate': 60, 'mcp.disabled_tools': [], 'mcp.hidden_models': [],
    'mail.personal': False,
    # Whether the hosting service may change the instance's sites in production, for a customer who asks it to (evlet/manage.py).
    # instance_provision turns it on; an admin can reset it.
    'sites.hosting': False,
    # Images in rich text (evlet/richtext.py): separate from the general attachment limits.
    'files.image_max_kb': 2048, 'files.images_per_record': 50,
    # Eva (evlet.eva). Only used when config.py turns AI on; the switch here can only narrow that.
    'eva.enabled': False, 'eva.model': '', 'eva.choose_model': False, 'eva.disabled_tools': [],
    'eva.confirm': {'create': 'never', 'update': 'never', 'confirm': 'ask', 'action': 'ask'},
    'eva.instance_limit': {'amount': None, 'unit': 'aed', 'period': 'month'},
    'eva.user_limit': {'amount': None, 'unit': 'aed', 'period': 'week'},
    'eva.person_limits': {}, 'eva.task_reserve': 10, 'eva.max_steps': 12, 'eva.max_tools': 30, 'eva.max_seconds': 120, 'eva.rates': {},
    # Unsaved changes kept when someone leaves a record (evlet.unsaved): expiry, caps and entry size.
    **{key: default for key, (default, _, _) in UNSAVED_LIMITS.items()},
    # How each currency code is shown (evlet.currencies): only the codes an admin changed.
    'display.currencies': {},
})
# Safe bounds of the rich text image limits: up to 8 MiB an image (what private storage reads back) and 200 a record.
IMAGE_LIMITS = {'files.image_max_kb': (64, 8192), 'files.images_per_record': (1, 200)}
WHOLE = 'Use a whole number from {low} to {high}.'
# Whole-number settings: (smallest, largest, fallback for an unusable stored value, refusal). None for largest or
# fallback means the config.py value, which the setting can only lower.
BOUNDED = {
    'security.password_min': (1, 64, 64, 'Use a minimum password length from 1 to 64 characters. 1 means any password.'),
    'security.session_hours': (1, None, 1, 'Session length can only go down, from {high} hours to 1.'),
    'security.lockout': (3, None, 3, 'Failed sign-ins before lockout can only go down, from {high} to 3.'),
    'mcp.rate': (1, 60, 1, 'Use 1 to 60 tool calls a minute. The framework allows at most 60.'),
    **{key: (low, high, None, WHOLE) for key, (low, high) in IMAGE_LIMITS.items()},
    **{key: (low, high, low, WHOLE) for key, (_, low, high) in UNSAVED_LIMITS.items()},
}
# On/off settings and the value each takes when a stored one is unusable.
SWITCHES = {'security.two_step': True, 'security.controls_two_step': True, 'mcp.enabled': False, 'mcp.allow_writes': False,
            'mail.personal': False, 'sites.hosting': False}
# Audit areas of setting overrides by key prefix; other settings are Security.
SETTING_AREAS = {'mcp': 'MCP', 'mail': 'Email', 'sites': 'Sites', 'eva': 'Eva', 'files': 'Files', 'unsaved': 'Records', 'display': 'Display'}
# Settings only an admin may change: what every page shows, not only what Controls openers manage.
ADMIN_SETTINGS = ('display.currencies', 'security.controls_two_step')
ADMIN_SETTING_REFUSALS = {'display.currencies': 'Only an admin can change how currencies are shown.',
                          'security.controls_two_step': 'Only an admin can change two-step sign-in for roles that open Controls.'}
NOT_FOUND = 'Route not found'
AREAS = {'perm': 'Permissions', 'setting': 'Security', 'field': 'Models', 'layout': 'Models', 'list': 'Models', 'naming': 'Naming',
         'state': 'Approval Rules', 'rule': 'Approval Rules'}
# A paused schedule is a setting override: schedule.<name>.active = false.
SCHEDULE = re.compile(r'schedule\.([a-z][a-z0-9_]{0,63})\.active')
ADMIN_ONLY = 'Only an admin can do this: change admin accounts, give the admin role, manage roles or decide who opens Controls.'
TWO_STEP = ('Controls needs a sign-in with two-step sign-in. Turn it on in Settings, under Sign-in & security, if you have not, '
            'then sign out and sign in again with a code.')
LABELS = {None: 'All records', 'created_by': 'Records they created', 'owner': 'Records they own',
          'account_manager': 'Customers they manage', 'assignee': 'Tasks assigned to them', 'own_customer': 'Their own customer only'}


def _field_scope(name):
    def scope(user):
        return {name: user.id}
    scope.__qualname__ = f'SCOPES[{name!r}]'
    return scope


# Named row scopes for permissions.py: Rule(..., scope=SCOPES["owner"]).
SCOPES = MappingProxyType({name: _field_scope(name) for name in ('created_by', 'owner', 'account_manager', 'assignee')})


OVERRIDES = TableDefinition('evlet_overrides', (
    Column('kind', 'TEXT', required=True), Column('key', 'TEXT', required=True), Column('value', 'TEXT', required=True),
    Column('changed_by', 'INTEGER'), Column('changed_at', 'INTEGER')), primary_key=('kind', 'key'), checks=(qb.in_('kind', OVERRIDE_KINDS),))
AUDIT = TableDefinition('evlet_audit', (
    Column('at', 'INTEGER', required=True), Column('actor', 'TEXT', required=True), Column('area', 'TEXT', required=True),
    Column('target', 'TEXT', required=True), Column('detail', 'TEXT', required=True), Column('before', 'TEXT'), Column('after', 'TEXT')), numbered=True)
CONFIG = TableDefinition('evlet_config', (Column('id', 'INTEGER', primary=True), Column('version', 'INTEGER', required=True)),
                         checks=(qb.eq('id', 1),))


def remove_model_overrides(connection, names, labels):
    """DeleteModel: delete the overrides of deleted models and the workspace shortcuts that open them.

    Overrides are keyed by class name (`labels`): "Model.field", "Model", "role|Model", "Model.step", "Model.rule"; a
    workspace shortcut names the storage name (`names`). The audit log keeps its entries."""
    changed = False
    for row in connection.run(qb.select('evlet_overrides', 'kind', 'key', 'value')).all():
        kind, key = row['kind'], row['key']
        if kind == 'workspace':
            try:
                value = json.loads(row['value'])
            except ValueError:
                continue
            kept = False
            for group in (value.get('groups') or ()) if isinstance(value, dict) else ():
                items = group.get('items') if isinstance(group, dict) else None
                if isinstance(items, list):
                    remaining = [item for item in items if not (isinstance(item, dict) and isinstance(item.get('shortcut'), dict)
                                                                and item['shortcut'].get('model') in names)]
                    if len(remaining) != len(items):
                        group['items'], kept = remaining, True
            if kept:
                connection.run(qb.update('evlet_overrides', value=json.dumps(value, sort_keys=True)).where(kind=kind, key=key))
                changed = True
            continue
        if kind in ('field', 'state', 'rule'):
            owner = key.partition('.')[0]
        elif kind == 'perm':
            owner = key.partition('|')[2]
        elif kind in ('layout', 'list', 'naming', 'custom'):
            owner = key
        else:
            continue
        if owner in labels:
            connection.run(qb.delete('evlet_overrides').where(kind=kind, key=key))
            changed = True
    if changed and connection.table_exists('evlet_config'):
        # Running servers read overrides again when the version moves.
        connection.run(qb.update('evlet_config', version=qb.col('version') + 1).where(id=1))


model_keyed.register('evlet_overrides', 'key', remove=remove_model_overrides)


class _KindProbe(Exception):
    """Undoes the probe row of ensure_schema: its savepoint rolls back on any error."""


def ensure_schema(connection):
    """Create the Controls tables on a framework or server-shell connection. The audit log is append-only."""
    for definition in (OVERRIDES, AUDIT, CONFIG, PERIOD_LOCKS):
        connection.ensure_table(definition)
    connection.run(qb.insert('evlet_config', id=1, version=1).on_conflict().do_nothing())
    # Widen the kind check of an older table for later kinds (workspace, state, rule). A probe row inside a
    # savepoint tells whether the table takes the kind; it never stays.
    try:
        with connection.savepoint('evlet_overrides_kind'):
            connection.run(qb.insert('evlet_overrides', kind=OVERRIDE_KINDS[-1], key='evlet_kind_probe', value=''))
            raise _KindProbe
    except _KindProbe:
        widen = False
    except IntegrityError:
        widen = True
    if widen:
        names = ('kind', 'key', 'value', 'changed_by', 'changed_at')
        connection.ensure_table(replace(OVERRIDES, name='evlet_overrides_widened'))
        connection.run(qb.insert_rows_from('evlet_overrides_widened', names, qb.select('evlet_overrides', *names)))
        connection.drop_table('evlet_overrides')
        connection.rename_table('evlet_overrides_widened', 'evlet_overrides')
    connection.make_append_only('evlet_audit', 'The audit log is append-only')


def audit(connection, actor, area, target, detail, before=None, after=None):
    connection.run(qb.insert('evlet_audit', at=int(time.time()), actor=actor, area=area, target=target, detail=detail,
                             before=None if before is None else json.dumps(before, sort_keys=True),
                             after=None if after is None else json.dumps(after, sort_keys=True)))


def bump(connection):
    connection.run(qb.update('evlet_config', version=qb.col('version') + 1).where(id=1))
    return connection.run(qb.select('evlet_config', 'version').where(id=1)).value()


def grant(database_path, username, clear_allowlist=False):
    """Break glass from the server shell: make a user an active admin, audited as cli.

    Returns the allowed networks as they were; they are kept unless clear_allowlist is true.
    """
    if not database_path.is_file():
        raise ValueError('This instance has no database yet. Start it once first.')
    with writes.shell_transaction(database_path) as connection:
        if not connection.table_exists('evlet_users'):
            raise ValueError('This instance has no users yet. Open it in a browser to create the first admin.')
        ensure_schema(connection)
        row = connection.run(qb.select('evlet_users', 'id', 'role', 'active').where(username=username.lower())).one()
        if row is None:
            raise ValueError(f'No user is named {username}.')
        connection.run(qb.update('evlet_users', role='admin', active=1).where(id=row[0]))
        LocalAuth.end_sessions(connection, row[0], keys=True)
        audit(connection, 'cli', 'Users', username.lower(), 'Made an active admin from the server shell · Sessions, AI assistants and API keys ended',
              {'role': row[1], 'active': bool(row[2])}, {'role': 'admin', 'active': True})
        # An allowlist that shuts everyone out is cleared only when asked; routes.py stays as it is.
        ips = connection.run(qb.select('evlet_overrides', 'value').where(kind='setting', key='security.controls_ips')).one()
        networks = json.loads(ips[0]) if ips is not None else []
        if ips is not None and clear_allowlist:
            connection.run(qb.delete('evlet_overrides').where(kind='setting', key='security.controls_ips'))
            audit(connection, 'cli', 'Security', 'security.controls_ips', 'Allowed networks cleared from the server shell', networks, None)
        bump(connection)
    return networks if isinstance(networks, list) else []


def reset_two_step_from_shell(database_path, username):
    """Clear a user's two-step sign-in from the server shell and end their sessions, audited as cli."""
    from .settings import reset_two_step
    if not database_path.is_file():
        raise ValueError('This instance has no database yet. Start it once first.')
    with writes.shell_transaction(database_path) as connection:
        ensure_schema(connection)
        row = connection.run(qb.select('evlet_users', 'id', 'username').where(username=username.lower())).one() \
            if connection.table_exists('evlet_users') else None
        if row is None:
            raise ValueError(f'No user is named {username}.')
        if not connection.table_exists('evlet_user_profile'):
            raise ValueError(f'{username} has no two-step sign-in to reset.')
        reset_two_step(connection, 'cli', row['id'], row['username'])


def set_email_from_shell(database_path, username, email):
    """Set a user's email address from the server shell, audited as cli. It is where notifications go."""
    from .fields import Email
    if not database_path.is_file():
        raise ValueError('This instance has no database yet. Start it once first.')
    try:
        address = Email().clean(email.strip())
    except (ValueError, AttributeError):
        address = None
    if not address:
        raise ValueError(f'{email} is not a valid email address.')
    with writes.shell_transaction(database_path) as connection:
        ensure_schema(connection)
        row = connection.run(qb.select('evlet_users', 'id', 'username').where(username=username.lower())).one() \
            if connection.table_exists('evlet_users') else None
        if row is None:
            raise ValueError(f'No user is named {username}.')
        if not connection.table_exists('evlet_user_profile'):
            raise ValueError('This instance has no profiles yet. Start it once first.')
        connection.run(qb.insert('evlet_user_profile', user_id=row['id']).on_conflict().do_nothing())
        before = connection.run(qb.select('evlet_user_profile', 'email').where(user_id=row['id'])).value()
        connection.run(qb.update('evlet_user_profile', email=address).where(user_id=row['id']))
        connection.run(qb.delete('evlet_email_tokens').where(user_id=row['id']))
        audit(connection, 'cli', 'Users', row['username'], 'Email set from the server shell', {'email': before or None}, {'email': address})
    return address


def set_password_from_shell(database_path, username, password, file_minimum=15):
    """Set a user's password from the server shell, audited as cli. Ends their sessions, assistants and API keys.

    The minimum comes from config.py for admins, else from the Controls setting when there is one."""
    from .auth import password_hash
    if not database_path.is_file():
        raise ValueError('This instance has no database yet. Start it once first.')
    with writes.shell_transaction(database_path) as connection:
        ensure_schema(connection)
        row = connection.run(qb.select('evlet_users', 'id', 'username', 'role').where(username=username.lower())).one() \
            if connection.table_exists('evlet_users') else None
        if row is None:
            raise ValueError(f'No user is named {username}.')
        minimum = file_minimum
        stored = connection.run(qb.select('evlet_overrides', 'value').where(kind='setting', key='security.password_min')).one()
        if stored is not None and row['role'] != 'admin':
            value = json.loads(stored[0])
            minimum = value if type(value) is int and 1 <= value <= 64 else strictest('security.password_min', value, None, file_minimum)
        try:
            encoded = password_hash(password, minimum=minimum)
        except ValidationError as exc:
            raise ValueError(exc.errors['password']) from None
        connection.run(qb.update('evlet_users', password=encoded).where(id=row['id']))
        LocalAuth.end_sessions(connection, row['id'], keys=True)
        audit(connection, 'cli', 'Users', row['username'], 'Password set from the server shell. Sessions, AI assistants and API keys ended.')


def shell_address(environ):
    """The address an SSH session came from, if the server shell is one; None otherwise."""
    for name in ('SSH_CONNECTION', 'SSH_CLIENT'):
        value = (environ.get(name) or '').split()
        if value:
            try:
                address = ipaddress.ip_address(value[0].split('%')[0])
            except ValueError:
                continue
            return (address.ipv4_mapped or address) if address.version == 6 else address
    return None


def within(address, networks):
    """True when an address is in one of the networks; values that are not networks are skipped."""
    for value in networks:
        try:
            if address in ipaddress.ip_network(value, strict=False):
                return True
        except (TypeError, ValueError):
            continue
    return False


def client_ip(scope, auth):
    """The address the Controls allowlist checks: LocalAuth.client_address, through trusted proxies only."""
    try:
        address = ipaddress.ip_address(auth.client_address(scope))
    except ValueError:
        return None
    return (address.ipv4_mapped or address) if address.version == 6 else address


def _networks(values):
    return [ipaddress.ip_network(value, strict=False) for value in values]


def strictest(key, value, roles, file=None):
    """The strictest safe value of a stored setting that no longer validates; file is the starting value."""
    if key not in SETTINGS:
        raise KeyError(f'Unknown setting {key}')
    file = SETTINGS[key] if file is None else file
    if key in SWITCHES:
        return SWITCHES[key]
    if key in BOUNDED:
        low, high, unusable, _ = BOUNDED[key]
        return min(max(value, low), file if high is None else high) if type(value) is int else file if unusable is None else unusable
    if key == 'display.currencies':
        return {}
    if key in ('mcp.disabled_tools', 'mcp.hidden_models'):
        # Names are kept as they are; a value that is not a list turns every tool off or hides every model ('*').
        from .tools import NAMES
        if isinstance(value, list):
            return [item for item in value if isinstance(item, str)]
        return list(NAMES) if key == 'mcp.disabled_tools' else ['*']
    if key.startswith('eva.'):
        from .eva import strictest as eva_strictest
        return eva_strictest(key, value)
    if key == 'security.two_step_roles':
        listed = [role for role in value if isinstance(role, str) and role in roles] if isinstance(value, list) else []
        return list(dict.fromkeys(role for role in listed if role != 'admin'))
    if key != 'security.controls_ips':
        raise KeyError(f'No strictest value for {key}')
    kept = []
    for item in value if isinstance(value, list) else []:
        try:
            kept.append(str(ipaddress.ip_network(item, strict=False)))
        except (TypeError, ValueError):
            continue
    # Nothing usable left: no address may open Controls until it is fixed or cleared from the shell.
    return kept or ['0.0.0.0/32']


class Controls:
    def __init__(self, business):
        self.business, self.database, self.registry = business, business.database, business.registry
        self.file = self.base = business.policy
        self.routes = None
        # Whether evlet_hosts_version exists to read with the config version (step 0019_hosts).
        self._hosts_version = True
        self.ready, self.version, self.lock = False, None, Lock()
        self.apps, self.app_of, self.app_roles, self.scopes = [], {}, {}, {}
        self.roles, self.settings, self.problems = {}, self.files(), []
        self.custom = Customization(self)
        self.system = System(self)

    # ---------- set-up ----------

    def load(self, definitions, packages=(), path=None):
        """App metadata from build_instance: names, versions, models, declared roles and scopes."""
        packages = {package.name: package for package in packages}
        self.system.load(path)
        for name, definition in definitions:
            package = packages.get(name)
            self.apps.append({'id': name, 'title': getattr(package, 'title', '') or name, 'version': getattr(package, 'version', ''),
                              'layout': getattr(package, 'layout', 'legacy'), 'models': [model.__name__ for model in definition.models],
                              'connectors': [getattr(item, 'name', str(item)) for item in getattr(definition, 'connectors', ())],
                              'permissions': len(definition.permissions), 'schedules': [schedule.name for schedule in definition.schedules]})
            for model in definition.models:
                self.app_of[model.__name__] = name
            for role in getattr(definition, 'roles', {}):
                self.app_roles[role] = (name, definition.roles[role])
            for key, scope in getattr(definition, 'scopes', {}).items():
                if key in self.scopes or key in LABELS:
                    raise ValueError(f'Row scope {key} is registered twice')
                self.scopes[key] = scope

    def initialize(self):
        if not self.ready:
            self.file = self.business.policy
        with self.database.transaction() as tx:
            ensure_schema(tx.connection)
            self.custom.initialize(tx.connection)
            # Roles the app files name are created when missing, with the base the app declares.
            for role, base in self.file.roles.items():
                if role not in (*ROLES, PORTAL):
                    app = self.app_roles.get(role, ('an installed',))[0]
                    tx.connection.run(qb.insert('evlet_roles', id=role, kind='custom', base=base, realm='portal' if base == PORTAL else 'desk',
                                                opens_controls=0, description=f'From the {app} app. Starts from {base}.').on_conflict().do_nothing())
        self.ready = True
        self.refresh(force=True)

    def refresh(self, force=False):
        """Rebuild the Policy and settings when another process saved a change (one indexed read)."""
        if not self.ready:
            return
        with self.database._connection() as connection:
            version, hosts = self._versions(connection)
        live = getattr(self.business, 'live_routes', None)
        if live is not None and hosts is not None:
            # The same read tells whether hosts from data changed in another process (evlet.hosts).
            live.seen(hosts)
        if version == self.version and not force:
            return
        with self.lock:
            with self.database._connection() as connection:
                connection.snapshot()
                version = connection.run(qb.select('evlet_config', 'version').where(id=1)).value()
                if version == self.version and not force:
                    return
                roles = {row['id']: dict(row) for row in connection.run(qb.select('evlet_roles'))}
                stored = [dict(row) for row in connection.run(qb.select('evlet_overrides', 'kind', 'key', 'value').order_by('kind', 'key'))]
                fields = [(row[0], row[1], json.loads(row[2])) for row in connection.run(
                    qb.select('evlet_custom_fields', 'model', 'name', 'definition').order_by('created_at', 'name'))]
            self.apply(version, roles, stored, fields)

    def _versions(self, connection):
        """The config version and the hosts version (None before the 0019_hosts step), in one indexed read."""
        if self._hosts_version:
            try:
                row = connection.run(qb.select('evlet_config', 'version', qb.named(
                    qb.select('evlet_hosts_version', 'version').where(id=1), 'hosts')).where(id=1)).one()
                return (row[0], row[1]) if row is not None else (None, None)
            except OperationalError:
                # Only a database before 0019_hosts stops asking; a passing error (locked, I/O) asks again next time.
                self._hosts_version = connection.table_exists('evlet_hosts_version')
                if self._hosts_version:
                    raise
        return connection.run(qb.select('evlet_config', 'version').where(id=1)).value(), None

    def apply(self, version, roles, stored, fields=()):
        """Build the Policy, settings and model customization, then swap in the database's new Layer.

        An override that no longer validates fails closed and is reported. New instance fields go live for
        requests that start after the swap."""
        # What the app's own layouts ignore (logged when the registry was built) is listed with the overrides' problems.
        problems = [{'kind': 'layout', 'key': model.__name__, 'error': text, 'ignored': True}
                    for model, text in getattr(self.registry, 'layout_warnings', ())]
        self.roles = roles
        previous = self.database.layer
        fields = instance_fields(self.registry, fields, previous.fields)
        with activated(self.database, Layer(fields, previous.choices, previous.naming)):
            self.custom.apply([row for row in stored if row['kind'] in ('field', 'layout', 'list', 'naming')], problems)
        layer = Layer(fields, self.custom.choices, self.custom.naming)
        with activated(self.database, layer):
            policy, settings = self.build(roles, stored, problems)
        self.database.layer = layer
        self.business.policy = policy
        # The instance's state and rule overrides (evlet/statemanager.py), compiled once per version.
        from .statemanager import load_overrides
        load_overrides(self.business, [row for row in stored if row['kind'] in ('state', 'rule')], problems)
        if self.business.jobs is not None:
            self.business.jobs.policy = policy
        # Site workspace overrides (evlet.workspaces); /api/schema filters them by permission after applying them.
        workspaces = self.business.workspaces
        if workspaces is not None:
            with activated(self.database, layer):
                workspaces.load_overrides([row for row in stored if row['kind'] == 'workspace'], problems)
        auth = self.business.auth
        # password_min is for everyone but admins; LocalAuth.minimum gives admins config.py's value.
        auth.password_min, auth.session_hours, auth.lockout = settings['security.password_min'], settings['security.session_hours'], settings['security.lockout']
        self.settings, self.problems, self.version = settings, problems, version

    def build(self, roles, stored, problems):
        perms, settings = {}, self.files()
        self.base = Policy(self.registry, rules=self.file.declared, roles=self.role_bases(roles))
        for row in stored:
            try:
                value = json.loads(row['value'])
            except ValueError:
                value = None
            try:
                if row['kind'] == 'perm':
                    role, model = self.perm_key(row['key'])
                    perms[role, model] = self.rule(role, model, self.check_perm(row['key'], value))
                elif row['kind'] == 'setting':
                    settings[row['key']] = self.check_setting(row['key'], value)
                elif row['kind'] not in ('field', 'layout', 'list', 'naming', 'workspace', 'state', 'rule'):
                    raise ValueError('This kind of change is not available yet.')
            except (ValueError, KeyError, TypeError) as exc:
                problems.append({'kind': row['kind'], 'key': row['key'], 'error': str(exc)})
                if row['kind'] == 'perm':
                    try:
                        perms[self.perm_key(row['key'])] = Rule(())
                    except ValueError:
                        pass
                elif row['kind'] == 'setting' and row['key'] in SETTINGS:
                    settings[row['key']] = strictest(row['key'], value, roles, self.files()[row['key']])
        try:
            policy = Policy(self.registry, rules=self.file.declared, roles=self.role_bases(roles), overrides=perms, read_only=self.custom.read_only)
        except ValueError as exc:
            problems.append({'kind': 'perm', 'key': 'all', 'error': f'{exc}. Every role except admin is denied until this is fixed.'})
            policy = Policy(self.registry, rules=self.file.declared, roles=self.role_bases(roles), read_only=self.custom.read_only,
                            overrides={(role, model): Rule(()) for role in roles if role != 'admin' for model in self.registry.models.values()})
        return policy, settings

    def files(self):
        """Each setting's starting value: the framework default, with config.py's Security(...) for sign-in rules."""
        security = getattr(self.business.auth, 'security', None)
        values = dict(SETTINGS)
        if security is not None:
            values.update({'security.session_hours': security.session_hours, 'security.lockout': security.lockout,
                           'security.password_min': security.password_min, 'security.two_step': security.two_step})
        return values

    def admin_rules(self):
        security = getattr(self.business.auth, 'security', None)
        if security is None:
            from .auth import Security
            security = Security()
        return {'password_min': security.password_min, 'two_step': security.admin_two_step, 'sign_in': security.admin_sign_in}

    def two_step_required(self, role):
        """Whether accounts with role must use two-step sign-in: config.py's admin_two_step for admin, else the
        Controls settings."""
        if role == 'admin':
            security = getattr(self.business.auth, 'security', None)
            return security.admin_two_step if security is not None else True
        if self.settings['security.two_step'] or role in self.settings['security.two_step_roles']:
            return True
        row = self.roles.get(role)
        return bool(self.settings['security.controls_two_step'] and row is not None and row['opens_controls'])

    @staticmethod
    def role_bases(roles):
        return {role: role if row['kind'] == 'framework' else row['base'] for role, row in roles.items()}

    # ---------- access ----------

    def host_allowed(self, scope):
        """The primary host only. Without one, every host the auth accepts that is not a sub-host counts, so each
        tenant's own host works."""
        from .routing import host_name
        host = dict(scope.get('headers', [])).get(b'host', b'')
        if self.routes is None or host not in self.business.auth.hosts or self.routes.scopes(host) is not None:
            return False
        return self.routes.primary is None or host_name(host) == self.routes.primary

    def allows(self, scope, user):
        role = self.roles.get(user.role)
        # API keys never open Controls.
        if user.access is not None or not self.host_allowed(scope) or role is None or role['realm'] != 'desk':
            return False
        if user.role != 'admin' and not role['opens_controls']:
            return False
        address = client_ip(scope, self.business.auth)
        for allowed in (self.routes.controls.allow_ips, self.settings['security.controls_ips']):
            if allowed and (address is None or not any(address in network for network in _networks(allowed))):
                return False
        return True

    def check(self, scope, user):
        if not self.allows(scope, user):
            raise AccessError(404, NOT_FOUND)
        # The session must have finished two-step sign-in, not only the account have it on.
        required = self.routes.controls.require_two_step or self.two_step_required(user.role) and self.business.settings.possible()
        if required and not user.two_step:
            raise AccessError(403, TWO_STEP)

    def page(self, scope, path):
        """GET /controls[/page]: anonymous users go to sign-in; True serves the page, False is a 404."""
        from .business import Download
        rest = path.removeprefix('/controls').strip('/')
        if rest and rest not in PAGES:
            return False
        auth = self.business.auth
        try:
            user, _ = auth.session(scope)
        except AccessError as exc:
            if exc.status != 401:
                raise
            return 302, Download(b''), [(b'location', ('/login?next=' + quote(path, safe='/')).encode())]
        return self.allows(scope, user)

    # ---------- permissions ----------

    def models(self):
        children = self.business.child_models
        # A model with Meta.api = None has no surface, so Controls has nothing to customize on it.
        return {model.__name__: model for model in self.registry.exposed.values() if model not in children}

    def perm_key(self, key):
        role, _, name = key.partition('|') if isinstance(key, str) else ('', '', '')
        model = self.models().get(name)
        if role not in self.roles or model is None:
            raise ValueError('Choose an existing role and model.')
        if role == 'admin':
            raise ValueError('Admin always has full access. Its rules cannot be changed.')
        return role, model

    def scope_id(self, scope):
        if scope is None:
            return None
        for key, preset in (*SCOPES.items(), *self.scopes.items()):
            if scope is preset:
                return key
        return getattr(scope, 'preset', 'app')

    def presets(self, model):
        found = [None]
        fields = model.__declared_fields__
        found += [key for key in SCOPES if key in fields]
        if self.registry.name_for(model) == 'customer' or isinstance(fields.get('customer'), Link):
            found.append('own_customer')
        for key, scope in self.scopes.items():
            try:
                probe = scope(_Probe())
                if isinstance(probe, dict) and all(name.split('__')[0] in {'id', *fields} for name in probe):
                    found.append(key)
                elif not isinstance(probe, dict):
                    # A team or any_of scope fits when it compiles for this model.
                    scope_condition(self.registry, model, probe)
                    found.append(key)
            except Exception:
                continue
        return found

    def compile_scope(self, key, model):
        if key in SCOPES:
            return SCOPES[key]
        if key in self.scopes:
            return self.scopes[key]
        # The same scope as permissions.own_customer, over the links the session preloads.
        scope = own_customer('id' if self.registry.name_for(model) == 'customer' else 'customer')
        scope.preset = 'own_customer'
        return scope

    def file_value(self, role, model):
        rule = self.file_rule(role, model)
        return self.value(model, rule)

    def file_rule(self, role, model):
        found = self.base.file_rules.get((role, model))
        if found is not None:
            return found
        return default_rule(self.role_bases(self.roles).get(role))

    def value(self, model, rule):
        order = list(model.__declared_fields__)
        fields = lambda names: None if names is None else [name for name in order if name in names]
        return {'ops': [op for op in OPERATIONS if op in rule.operations], 'read': fields(rule.read_fields),
                'write': fields(rule.write_fields), 'scope': self.scope_id(rule.scope)}

    def check_perm(self, key, value):
        role, model = self.perm_key(key)
        if not isinstance(value, dict) or set(value) != {'ops', 'read', 'write', 'scope'}:
            raise ValueError('Send ops, read, write and scope.')
        ops, read, write, scope = value['ops'], value['read'], value['write'], value['scope']
        fields = list(model.__declared_fields__)
        strings = lambda items: isinstance(items, list) and all(isinstance(item, str) for item in items)
        if not strings(ops) or any(names is not None and not strings(names) for names in (read, write)) or not (scope is None or isinstance(scope, str)):
            raise ValueError('Use lists of names for ops, read and write, and a name or null for scope.')
        if 'journal' in ops:
            raise ValueError('The operation journal was renamed; use activity.')
        if not isinstance(ops, list) or any(op not in OPERATIONS for op in ops) or len(set(ops)) != len(ops):
            raise ValueError('Use read, create, update and delete, each once.')
        for names in (read, write):
            if names is not None and (not isinstance(names, list) or any(name not in fields for name in names) or len(set(names)) != len(names)):
                raise ValueError(f'Name fields of {model.__name__}, each once.')
        if ops and 'read' not in ops:
            raise ValueError('Create, update and delete need read access.')
        if not ops and (read is not None or write is not None or scope is not None):
            raise ValueError('Without read access, fields and rows must be empty.')
        if not set(ops) - {'read'} and write is not None:
            raise ValueError('Write fields need create or update access.')
        if read is not None and not read:
            raise ValueError('Keep at least one readable field, or turn off read instead.')
        if read is not None and write is not None and set(write) - set(read):
            raise ValueError('Fields people can write must also be readable.')
        file = self.file_rule(role, model)
        if set(ops) - set(file.operations):
            missing = ', '.join(op for op in OPERATIONS if op in set(ops) - set(file.operations))
            raise ValueError(f'The app does not give {role} {missing} on {model.__name__}. An override can only take access away.')
        # Stricter only covers fields the app declares. Instance fields belong to Controls, so an override may grant them.
        owned = {name for name in fields if getattr(model.__declared_fields__[name], 'instance', None)}
        readable = set(fields if file.read_fields is None else file.read_fields) | owned
        writable = (set(fields if file.write_fields is None else file.write_fields) | owned) & readable
        if read is not None and set(read) - readable or read is None and readable != set(fields):
            raise ValueError(f'The app hides some fields of {model.__name__} from {role}. An override can only hide more.')
        if set(ops) - {'read'} and (set(fields if write is None else write) & set(fields if read is None else read)) - writable:
            raise ValueError(f'The app does not let {role} write some of these fields. An override can only allow fewer.')
        file_scope = self.scope_id(file.scope)
        if file_scope is not None and ops and scope != file_scope:
            raise ValueError(f'The row filter for {role} on {model.__name__} comes from the app and cannot be changed here.')
        if file_scope is None and scope is not None:
            if scope not in self.presets(model):
                raise ValueError(f'{LABELS.get(scope, scope)} is not available for {model.__name__}.')
        return {'ops': [op for op in OPERATIONS if op in ops], 'read': None if read is None else [name for name in fields if name in read],
                'write': None if write is None else [name for name in fields if name in write], 'scope': scope}

    def rule(self, role, model, value):
        file = self.file_rule(role, model)
        scope = None if value['scope'] is None else file.scope if value['scope'] == self.scope_id(file.scope) else self.compile_scope(value['scope'], model)
        return Rule(tuple(value['ops']), None if value['read'] is None else tuple(value['read']),
                    None if value['write'] is None else tuple(value['write']), scope)

    # ---------- settings ----------

    def check_setting(self, key, value):
        match = SCHEDULE.fullmatch(key)
        if match:
            if match[1] not in self.system.schedule_names():
                raise ValueError(f'No installed app declares the schedule {match[1]} any more.')
            if type(value) is not bool:
                raise ValueError('Use true to run the schedule or false to pause it.')
            return value
        if key not in SETTINGS:
            raise ValueError('Choose a known setting.')
        if key in SWITCHES and type(value) is not bool:
            raise ValueError('Use on or off.')
        if key in BOUNDED:
            low, high, _, refusal = BOUNDED[key]
            high = self.files()[key] if high is None else high
            if type(value) is not int or not low <= value <= high:
                raise ValueError(refusal.format(low=low, high=high))
        if key == 'security.two_step_roles':
            if not isinstance(value, list) or any(role not in self.roles or self.roles[role]['realm'] != 'desk' for role in value) or len(set(value)) != len(value):
                raise ValueError('Choose existing roles, each once.')
            # Admin's rule comes from config.py (Security.admin_two_step), so a saved list that names admin drops it.
            value = sorted((role for role in value if role != 'admin'), key=lambda role: (role not in ROLES, ROLES.index(role) if role in ROLES else role))
        if key == 'security.controls_ips':
            if not isinstance(value, list) or len(value) > 50:
                raise ValueError('Use a list of at most 50 addresses.')
            networks = []
            for item in value:
                try:
                    if not isinstance(item, str) or not re.fullmatch(r'[0-9A-Fa-f:.]+(/[0-9]{1,3})?', item.strip()):
                        raise ValueError()
                    networks.append(str(ipaddress.ip_network(item.strip(), strict=False)))
                except ValueError:
                    raise ValueError(f"{item} isn't an IP address or range.") from None
            value = list(dict.fromkeys(networks))
        if key == 'display.currencies':
            from .currencies import check as currencies
            return currencies(value)
        if key.startswith('eva.'):
            from .eva import check_setting as eva_setting
            return eva_setting(key, value, self.business)
        if key in ('mcp.disabled_tools', 'mcp.hidden_models'):
            from .tools import NAMES
            known = list(NAMES) if key == 'mcp.disabled_tools' else list(self.models())
            if not isinstance(value, list) or any(item not in known for item in value) or len(set(value)) != len(value):
                raise ValueError('Choose known tools, each once.' if key == 'mcp.disabled_tools' else 'Choose models from this instance, each once.')
            value = [item for item in known if item in value]
        return value

    # ---------- overrides ----------

    def check_change(self, kind, key, value):
        if kind not in KINDS:
            raise ValueError('Choose a known kind of change.')
        if kind == 'perm':
            role, model = self.perm_key(key)
            if value is None:
                return None
            value = self.check_perm(key, value)
            return None if value == self.file_value(role, model) else value
        if kind == 'setting':
            if key not in SETTINGS and not SCHEDULE.fullmatch(key):
                raise ValueError('Choose a known setting.')
            if value is None:
                return None
            value = self.check_setting(key, value)
            return None if value == self.files().get(key, True) else value
        if kind == 'custom':
            raise ValueError('Add and remove instance fields with Add field and Remove field.')
        if kind in ('state', 'rule'):
            from .statemanager import override_target
            override_target(self.registry, key)
            return value  # The whole batch is checked together in save().
        return self.custom.check(kind, key, value)

    def overrides(self):
        with self.database._connection() as connection:
            stored = {(row['kind'], row['key']): row for row in connection.run(
                qb.select(qb.table('evlet_overrides', 'o'), qb.all_columns('o'), 'u.username')
                .join(qb.table('evlet_users', 'u'), qb.eq('u.id', qb.col('o.changed_by')), left=True).where(qb.ne('o.kind', 'workspace')))}
        items = []
        meta = lambda kind, key: {'changed_by': stored[kind, key]['username'], 'changed_at': stored[kind, key]['changed_at']} if (kind, key) in stored else {'changed_by': None, 'changed_at': None}
        value = lambda kind, key: json.loads(stored[kind, key]['value']) if (kind, key) in stored else None
        bases = self.role_bases(self.roles)
        for role in self.roles:
            for name, model in self.models().items():
                key = f'{role}|{name}'
                declared = any((each, model) in self.file.declared or each in getattr(model, 'permissions', {}) for each in (role, bases[role]))
                items.append({'kind': 'perm', 'key': key, 'file': self.file_value(role, model), 'value': value('perm', key),
                              'source': 'app' if declared else 'framework', **meta('perm', key)})
        for key, file in self.files().items():
            items.append({'kind': 'setting', 'key': key, 'file': file, 'value': value('setting', key), **meta('setting', key)})
        for name in self.system.schedule_names():
            key = f'schedule.{name}.active'
            items.append({'kind': 'setting', 'key': key, 'file': True, 'value': value('setting', key), **meta('setting', key)})
        for kind, key, file in self.custom.items():
            items.append({'kind': kind, 'key': key, 'file': file, 'value': value(kind, key), **meta(kind, key)})
        # Instance fields are listed for export; they are added and removed on the Models page.
        with self.database._connection() as connection:
            rows = connection.run(qb.select('evlet_custom_fields', 'model', 'name', 'definition', 'created_by', 'created_at')
                                  .order_by('created_at', 'name')).all()
        tables = {self.registry.name_for(model): name for name, model in self.models().items()}
        for table in dict.fromkeys(row['model'] for row in rows if row['model'] in tables):
            mine = [row for row in rows if row['model'] == table]
            items.append({'kind': 'custom', 'key': tables[table], 'file': None, 'value': [{'name': row['name'], **json.loads(row['definition'])} for row in mine],
                          'changed_by': mine[-1]['created_by'], 'changed_at': mine[-1]['created_at']})
        # Saved overrides whose target is gone stay listed, so they can be reset.
        listed = {(item['kind'], item['key']) for item in items}
        items += [{'kind': kind, 'key': key, 'file': None, 'value': value(kind, key), **meta(kind, key)} for kind, key in stored if (kind, key) not in listed]
        return {'items': items, 'problems': self.problems, 'version': self.version}

    def save(self, user, body):
        changes = body.get('changes') if isinstance(body, dict) and set(body) == {'changes'} else None
        if not isinstance(changes, list) or not changes or len(changes) > 500:
            raise ValidationError({'changes': 'Send between 1 and 500 changes.'})
        reset_keys = [change['key'] for change in changes if isinstance(change, dict) and change.get('value') is None
                      and isinstance(change.get('key'), str)]
        with self.database._connection() as connection:
            resets = {(row['kind'], row['key']) for row in connection.run(
                qb.select('evlet_overrides', 'kind', 'key').where(qb.in_('key', reset_keys)))} if reset_keys else set()
        errors, checked, seen = {}, [], set()
        for index, change in enumerate(changes):
            try:
                if not isinstance(change, dict) or set(change) != {'kind', 'key', 'value'} or not isinstance(change['kind'], str) or not isinstance(change['key'], str):
                    raise ValueError('Send kind, key and value.')
                if (change['kind'], change['key']) in seen:
                    raise ValueError('Change each item once.')
                seen.add((change['kind'], change['key']))
                kind, key, value = change['kind'], change['key'], change['value']
                # An app upgrade may remove a target. Its stored override still needs the normal audited reset.
                resetting = value is None and kind in KINDS and kind != 'custom' and (kind, key) in resets
                checked.append((kind, key, None if resetting else self.check_change(kind, key, value)))
            except (ValueError, TypeError) as exc:
                errors[f'changes.{index}'] = str(exc) if isinstance(exc, ValueError) else 'Send kind, key and value.'
        rules = []
        for change in checked:
            if change[0] not in ('state', 'rule'):
                continue
            if change[2] is None and change[:2] in resets:
                from .statemanager import override_target
                try:
                    override_target(self.registry, change[1])
                except ValueError:
                    continue  # No surviving model has a rule set to check.
            rules.append(change)
        if rules and not errors:
            from .statemanager import check_overrides
            try:
                with self.database._connection() as connection:
                    check_overrides(self.business, connection, rules)
            except ValueError as exc:
                errors[f'changes.{next(index for index, change in enumerate(changes) if change["kind"] in ("state", "rule"))}'] = str(exc)
        if errors:
            raise ValidationError(errors)
        if user.role != 'admin':
            for kind, key, _ in checked:
                if kind == 'setting' and key in ADMIN_SETTINGS:
                    raise AccessError(403, ADMIN_SETTING_REFUSALS[key])
        now = int(time.time())
        with self.database.transaction() as tx:
            connection = tx.connection
            for kind, key, value in checked:
                row = connection.run(qb.select('evlet_overrides', 'value').where(kind=kind, key=key)).one()
                before = None if row is None else json.loads(row['value'])
                if before == value:
                    continue
                if value is None:
                    connection.run(qb.delete('evlet_overrides').where(kind=kind, key=key))
                else:
                    connection.run(qb.insert('evlet_overrides', kind=kind, key=key, value=json.dumps(value, sort_keys=True), changed_by=user.id, changed_at=now)
                                   .on_conflict('kind', 'key').do_update(value=qb.col('excluded.value'), changed_by=qb.col('excluded.changed_by'),
                                                                         changed_at=qb.col('excluded.changed_at')))
                schedule = SCHEDULE.fullmatch(key)
                if schedule:
                    audit(connection, user.username, 'Jobs', schedule[1], 'Resumed' if value is None else 'Paused', before, value)
                elif key == 'display.currencies':
                    from .currencies import changed_codes, lowered, stored_excess, summary
                    for code, places in lowered(before, value):
                        count, first = stored_excess(connection, self.registry, code, places, self.business.settings.values.get
                                                     if getattr(self.business, 'settings', None) is not None else None)
                        if count:
                            raise AccessError(409, f'{count} stored {code} amounts have more than {places} decimal places '
                                                   f'(the first is {first}). Keep the decimals, or round those amounts first '
                                                   'with evlet.round_stored_money, an explicit step that changes them.')
                    codes = ', '.join(changed_codes(before, value))
                    audit(connection, user.username, 'Display', key, f'Reset {codes} to the default' if value is None else f'Changed {codes}',
                          summary(before), summary(value))
                else:
                    audit(connection, user.username, SETTING_AREAS.get(key.split('.')[0], 'Security') if kind == 'setting' else AREAS[kind], key.replace('|', ' · '), 'Reset to the file value' if value is None else 'Changed', before, value)
                if key == 'security.session_hours':
                    # Sessions keep their start: a shorter length ends the ones already older than it.
                    shorter = self.settings[key] - (self.files()[key] if value is None else value)
                    if shorter > 0:
                        connection.run(qb.update('evlet_sessions', expires=qb.col('expires') - shorter * 3600).where(qb.gt('expires', now)))
            version = self.publish(tx)
        self.refresh()
        for kind, key, value in checked:
            if kind == 'setting' and SCHEDULE.fullmatch(key):
                self.system.apply_schedule(SCHEDULE.fullmatch(key)[1], value is None)
        return {'version': version, 'saved': len(checked)}

    def audit(self, *row):
        audit(*row)

    def publish(self, tx):
        version = bump(tx.connection)
        if self.business.events is not None:
            self.business.events.publish_config(tx, version)
        return version

    # ---------- period locks ----------

    def period_scopes(self):
        """{name: model} of the models whose records each carry their own lock (Meta.period_scope targets)."""
        result = {}
        for model, period in self.registry.periods.items():
            if period.scope is not None and model in self.registry.exposed.values():
                target = model.__fields__[period.scope].target
                result[self.registry.name_for(target)] = target
        return result

    def periods(self):
        """The models with Meta.period, every saved lock and the latest changes (evlet/periods.py)."""
        from .naming import has_title
        models = []
        for model, period in self.registry.periods.items():
            if model not in self.registry.exposed.values():
                continue
            scope = model.__fields__[period.scope].target if period.scope else None
            models.append({'name': self.registry.name_for(model), 'label': model.__name__, 'field': period.field,
                           'scope': None if scope is None else {'field': period.scope, 'model': self.registry.name_for(scope), 'label': scope.__name__}})
        with self.database._connection() as connection:
            rows = connection.run(qb.select(qb.table('evlet_period_locks', 'p'), 'p.scope', 'p.lock_date', 'p.changed_at', 'u.username')
                                  .join(qb.table('evlet_users', 'u'), qb.eq('u.id', qb.col('p.changed_by')), left=True).order_by('p.scope')).all()
            history = [dict(row) for row in connection.run(qb.select('evlet_audit', 'id', 'at', 'actor', 'target', 'detail', 'before', 'after')
                                                           .where(area='Periods').order_by('-id').limit(50))]
            titles, scopes = {}, []
            for name, target in self.period_scopes().items():
                title = 'title' if has_title(target) else None
                records = connection.run(qb.select(name, 'id', *(('title',) if title else ())).order_by('id').limit(200)).all()
                choices = [{'id': str(row['id']), 'title': (row['title'] if title else None) or str(row['id'])} for row in records]
                titles.update({f'{name}:{item["id"]}': item['title'] for item in choices})
                scopes.append({'model': name, 'label': target.__name__, 'records': choices})
        locks = [{'scope': row['scope'], 'label': 'All records' if row['scope'] == '' else titles.get(row['scope'], row['scope']),
                  'date': row['lock_date'], 'changed_by': row['username'], 'changed_at': row['changed_at']} for row in rows]
        return {'models': models, 'scopes': scopes, 'locks': locks, 'history': history, 'can_change': True}

    def set_period(self, user, body):
        """Set or clear one lock: {"scope": null or {"model", "id"}, "date": "YYYY-MM-DD" or null}. Admin only."""
        from datetime import date
        from .periods import save_lock, scope_key
        if user.role != 'admin':
            raise AccessError(403, 'Only an admin can change period locks.')
        checked_body(body, {'scope', 'date'}, 'Send scope and date.', exact=True)
        try:
            value = None if body['date'] is None else date.fromisoformat(body['date']) if isinstance(body['date'], str) and len(body['date']) == 10 else ''
        except ValueError:
            value = ''
        if value == '':
            raise ValidationError({'date': 'Use a date such as 2026-03-31, or null to open every period.'})
        scope = body['scope']
        if scope is None:
            key = ''
        else:
            target = self.period_scopes().get(scope.get('model')) if isinstance(scope, dict) and set(scope) == {'model', 'id'} else None
            record_id = path_id(str(scope.get('id'))) if target is not None else None
            if record_id is None:
                raise ValidationError({'scope': 'Choose a record of a model that periods are locked by.'})
            with self.database.transaction() as tx:
                try:
                    tx.get(target, record_id)
                except NotFoundError:
                    raise ValidationError({'scope': 'That record does not exist.'}) from None
            key = scope_key(self.registry, target, record_id)
        with self.database.transaction() as tx:
            save_lock(tx.connection, key, value, user)

    # ---------- users and roles ----------

    def users(self, offset, **filters):
        page = self.business.auth.user_page(offset, **filters)
        ids = [item['id'] for item in page['items']]
        if not ids:
            return page
        with self.database._connection() as connection:
            sessions = {row[0]: row[1] for row in connection.run(
                qb.select('evlet_sessions', 'user_id', qb.count()).where(qb.in_('user_id', ids), qb.gt('expires', int(time.time()))).group_by('user_id'))}
            two_step = {row['user_id']: {'since': row['two_step_since'], 'agent': row['two_step_agent']} for row in connection.run(
                qb.select('evlet_user_profile', 'user_id', 'two_step_since', 'two_step_agent').where(qb.in_('user_id', ids), qb.not_null('two_step_secret')))}
            assistants = {row[0]: row[1] for row in connection.run(qb.select('evlet_mcp_clients', 'user_id', qb.count()).where(qb.in_('user_id', ids), revoked_at=None).group_by('user_id'))}
            keys = {row[0]: row[1] for row in connection.run(qb.select('evlet_api_keys', 'user_id', qb.count()).where(qb.in_('user_id', ids), revoked_at=None).group_by('user_id'))}
            ai = {row['id']: (bool(row['allow_eva']), bool(row['allow_mcp'])) for row in connection.run(qb.select('evlet_users', 'id', 'allow_eva', 'allow_mcp').where(qb.in_('id', ids)))}
            unset = {row[0] for row in connection.run(qb.select('evlet_users', 'id').where(qb.in_('id', ids), password=''))}
        for item in page['items']:
            # The built-in Administrator: its role and status cannot change (evlet/auth.py).
            item['builtin'] = is_administrator(item)
            item['password_set'] = item['id'] not in unset
            item['active'], item['sessions'] = bool(item['active']), sessions.get(item['id'], 0)
            item['allow_eva'], item['allow_mcp'] = ai.get(item['id'], (False, False))
            item['two_step'] = two_step.get(item['id'])
            item['assistants'] = assistants.get(item['id'], 0)
            item['keys'] = keys.get(item['id'], 0)
        return page

    def add_user(self, actor, body):
        checked_body(body, {'username', 'password', 'role'}, 'Use username, password and role')
        if body.get('role') == 'admin' and actor.role != 'admin':
            raise AccessError(403, ADMIN_ONLY)
        return self.business.auth.add_user(dict(body), lambda connection, user: audit(
            connection, actor.username, 'Users', user.username, f'Added as {user.role}', None, {'role': user.role}))

    def change_user(self, actor, user_id, body):
        if isinstance(body, dict) and body and not set(body) - {'allow_eva', 'allow_mcp'}:
            return self.ai_access(actor, user_id, body)
        checked_body(body, {'role', 'active', 'password', 'sessions', 'revoke_keys', 'two_step'},
                     'Use role, active, password, sessions, revoke_keys, two_step, or allow_eva and allow_mcp on their own', nonempty=True)
        if 'sessions' in body and body['sessions'] != 'end':
            raise ValidationError({'sessions': 'Use "end" to sign out every session'})
        revoke = body.get('revoke_keys', False)
        if 'revoke_keys' in body and (type(revoke) is not bool or 'sessions' not in body):
            raise ValidationError({'revoke_keys': 'Use true or false, with "sessions": "end"'})
        if 'two_step' in body:
            if body != {'two_step': 'reset'}:
                raise ValidationError({'two_step': 'Send only {"two_step": "reset"}'})
            if actor.role != 'admin':
                raise AccessError(403, ADMIN_ONLY)
            from .settings import reset_two_step
            with self.database.transaction() as tx:
                row = tx.connection.run(qb.select('evlet_users', 'id', 'username').where(id=user_id)).one()
                if row is None:
                    raise AccessError(404, 'Account not found')
                reset_two_step(tx.connection, actor.username, row['id'], row['username'])
            return
        changes = {key: value for key, value in body.items() if key not in ('sessions', 'revoke_keys')}

        def check(connection, row, values):
            if actor.role != 'admin' and (row['role'] == 'admin' or values.get('role') == 'admin'):
                raise AccessError(403, ADMIN_ONLY)
            details = []
            if 'role' in values and values['role'] != row['role']:
                details.append(f"Role: {row['role']} → {values['role']}")
            if 'active' in values and values['active'] != bool(row['active']):
                details.append('Activated' if values['active'] else 'Deactivated')
            if 'password' in values:
                # Admins may set anyone's password. A non-admin Controls role may set a non-admin's, which lets
                # it sign in as them, so the entry says plainly who did it and with which role.
                if actor.role != 'admin' and actor.id != row['id']:
                    details.append(f"Password set by {actor.username} (role {actor.role}), who is not an admin")
                else:
                    details.append('Password set')
            if 'sessions' in body:
                details.append('Signed out everywhere')
            if revoke:
                keys = connection.run(qb.select('evlet_api_keys', qb.count()).where(user_id=row['id'], revoked_at=None)).value()
                details.append(f'Revoked {keys} API key' + ('' if keys == 1 else 's'))
            before = {'role': row['role'], 'active': bool(row['active'])}
            after = {key: values[key] for key in ('role', 'active') if key in values}
            return lambda: audit(connection, actor.username, 'Users', row['username'], ' · '.join(details), before, after) if details else None

        if changes:
            self.business.auth.update_user(user_id, changes, check, revoke_keys=revoke)
            return
        with self.database.transaction() as tx:
            row = tx.connection.run(qb.select('evlet_users').where(id=user_id)).one()
            if row is None:
                raise AccessError(404, 'Account not found')
            after = check(tx.connection, row, {})
            self.business.auth.end_sessions(tx.connection, user_id, keys=revoke)
            after()

    def ai_access(self, actor, user_id, body):
        """Allow Eva and Allow MCP on one person. Turning MCP off signs out their assistants at once."""
        if any(type(value) is not bool for value in body.values()):
            raise ValidationError({key: 'Use true or false' for key, value in body.items() if type(value) is not bool})
        with self.database.transaction() as tx:
            row = tx.connection.run(qb.select('evlet_users').where(id=user_id)).one()
            if row is None:
                raise AccessError(404, 'Account not found')
            if actor.role != 'admin' and row['role'] == 'admin':
                raise AccessError(403, ADMIN_ONLY)
            details = []
            for key, label in (('allow_eva', 'Allow Eva'), ('allow_mcp', 'Allow MCP')):
                if key in body and body[key] != bool(row[key]):
                    tx.connection.run(qb.update('evlet_users', **{key: int(body[key])}).where(id=user_id))
                    details.append(f"{label}: {'on' if body[key] else 'off'}")
            if body.get('allow_mcp') is False:
                for client in tx.connection.run(qb.select('evlet_mcp_clients', 'id').where(user_id=user_id, revoked_at=None)).all():
                    self.business.assistants.end(tx.connection, client[0])
                tx.connection.run(qb.delete('evlet_oauth_codes').where(user_id=user_id))
            if details:
                audit(tx.connection, actor.username, 'Users', row['username'], ' · '.join(details),
                      {key: bool(row[key]) for key in body}, dict(body))

    def role_list(self):
        with self.database._connection() as connection:
            counts = {row[0]: row[1] for row in connection.run(qb.select('evlet_users', 'role', qb.count()).group_by('role'))}
            framework_first = qb.when((qb.eq('id', 'admin'), 0), (qb.eq('id', 'editor'), 1), (qb.eq('id', 'viewer'), 2), otherwise=3)
            rows = [dict(row) for row in connection.run(qb.select('evlet_roles').order_by('-kind', framework_first, 'id'))]
        return [{**row, 'opens_controls': bool(row['opens_controls'] or row['id'] == 'admin'),
                 'customize_workspaces': bool(row['customize_workspaces'] or row['id'] == 'admin'),
                 'manage_sites': bool(row.get('manage_sites') or row['id'] == 'admin'), 'users': counts.get(row['id'], 0),
                 'app': self.app_roles.get(row['id'], (None,))[0], 'declared': row['id'] in self.file.roles} for row in rows]

    def create_role(self, actor, body):
        if actor.role != 'admin':
            raise AccessError(403, ADMIN_ONLY)
        checked_body(body, {'id', 'base', 'realm', 'description'}, 'Use id, base, realm and description')
        realm = body.get('realm', 'desk')
        role, base, description = body.get('id'), body.get('base', PORTAL if realm == 'portal' else 'editor'), body.get('description', '')
        if not isinstance(role, str) or not ROLE_ID.fullmatch(role):
            raise ValidationError({'id': 'Use 2 to 31 lowercase letters, digits or underscores, starting with a letter.'})
        if realm not in ('desk', 'portal'):
            raise ValidationError({'realm': 'Use desk or portal.'})
        # Portal roles start from portal, which sees nothing until an app grants it, and never open Controls.
        if realm == 'desk' and base not in ('editor', 'viewer') or realm == 'portal' and base != PORTAL:
            raise ValidationError({'base': 'Start from editor or viewer.' if realm == 'desk' else 'Portal roles start from portal.'})
        if not isinstance(description, str) or len(description) > 200:
            raise ValidationError({'description': 'Use at most 200 characters.'})
        with self.database.transaction() as tx:
            if role in RESERVED_ROLES or tx.connection.run(qb.select('evlet_roles', qb.value(1)).where(id=role)).one():
                raise ValidationError({'id': 'That name is taken.'})
            tx.connection.run(qb.insert('evlet_roles', id=role, kind='custom', base=base, realm=realm, opens_controls=0,
                                        description=description.strip() or f'Starts from {base}.'))
            audit(tx.connection, actor.username, 'Roles', role, f'Created from {base}', None, {'base': base, 'realm': realm})
            self.publish(tx)
        self.refresh()

    def change_role(self, actor, role, body):
        flags = (('opens_controls', 'Opens Controls'), ('customize_workspaces', 'Customize workspaces'), ('manage_sites', 'Manage sites'))
        refusals = {'opens_controls': ('Admin always opens Controls, so the instance cannot be locked out.', 'Portal roles can never open Controls.'),
                    'customize_workspaces': ('Admin always customizes workspaces.', 'Portal roles can never customize workspaces.'),
                    'manage_sites': ('Admin always manages sites.', 'Portal roles can never manage sites.')}
        checked_body(body, {'opens_controls', 'customize_workspaces', 'manage_sites', 'description'},
                     'Use opens_controls, customize_workspaces, manage_sites or description', nonempty=True)
        for flag, _ in flags:
            if flag in body and type(body[flag]) is not bool:
                raise ValidationError({flag: 'Use true or false'})
        if 'description' in body and (not isinstance(body['description'], str) or len(body['description']) > 200):
            raise ValidationError({'description': 'Use at most 200 characters.'})
        with self.database.transaction() as tx:
            row = tx.connection.run(qb.select('evlet_roles').where(id=role)).one()
            if row is None:
                raise AccessError(404, 'Role not found')
            if actor.role != 'admin' and (any(flag in body for flag, _ in flags) or row['kind'] == 'framework'):
                raise AccessError(403, ADMIN_ONLY)
            details = []
            for flag, label in flags:
                if flag in body and body[flag] != (bool(row[flag]) or role == 'admin'):
                    if role == 'admin':
                        raise ValidationError({flag: refusals[flag][0]})
                    if row['realm'] != 'desk':
                        raise ValidationError({flag: refusals[flag][1]})
                    tx.connection.run(qb.update('evlet_roles', **{flag: int(body[flag])}).where(id=role))
                    details.append(f'{label}: ' + ('no → yes' if body[flag] else 'yes → no'))
            if 'description' in body and body['description'] != row['description']:
                tx.connection.run(qb.update('evlet_roles', description=body['description'].strip()).where(id=role))
                details.append('Description changed')
            if details:
                audit(tx.connection, actor.username, 'Roles', role, ' · '.join(details))
                self.publish(tx)
        self.refresh()

    def delete_role(self, actor, role):
        if actor.role != 'admin':
            raise AccessError(403, ADMIN_ONLY)
        with self.database.transaction() as tx:
            row = tx.connection.run(qb.select('evlet_roles').where(id=role)).one()
            if row is None:
                raise AccessError(404, 'Role not found')
            if row['kind'] == 'framework':
                raise AccessError(409, 'Framework roles cannot be deleted.')
            if role in self.file.roles:
                raise AccessError(409, f"The {self.app_roles.get(role, ('installed',))[0]} app declares this role. Remove it from the app first.")
            count = tx.connection.run(qb.select('evlet_users', qb.count()).where(role=role)).value()
            if count:
                raise AccessError(409, f"{count} {'user has' if count == 1 else 'users have'} the {role} role. Move them to another role first.")
            removed = tx.connection.run(qb.delete('evlet_overrides').where(qb.starts_with('key', role + '|'), kind='perm')).rowcount
            two_step = tx.connection.run(qb.select('evlet_overrides', 'value').where(kind='setting', key='security.two_step_roles')).one()
            if two_step and role in json.loads(two_step['value']):
                kept = [item for item in json.loads(two_step['value']) if item != role]
                if kept == SETTINGS['security.two_step_roles']:
                    tx.connection.run(qb.delete('evlet_overrides').where(kind='setting', key='security.two_step_roles'))
                else:
                    tx.connection.run(qb.update('evlet_overrides', value=json.dumps(kept)).where(kind='setting', key='security.two_step_roles'))
            tx.connection.run(qb.delete('evlet_roles').where(id=role))
            audit(tx.connection, actor.username, 'Roles', role, 'Deleted' + (f' with {removed} permission override{"s" if removed != 1 else ""}' if removed else ''),
                  {'base': row['base'], 'realm': row['realm']}, None)
            self.publish(tx)
        self.refresh()

    def connector(self, user, method, row_id, action, body):
        connectors = self.business.connectors
        if action is None and method == 'GET':
            return 200, connectors.get(row_id), []
        if action is None and method == 'PUT':
            return 200, connectors.save(user, row_id, body), []
        if action is None and method == 'DELETE':
            connectors.remove(user, row_id)
            return 204, None, []
        if action == '/test' and method == 'POST':
            return 200, connectors.test(user, row_id, body), []
        if action == '/default' and method == 'POST':
            return 200, connectors.make_default(user, row_id), []
        raise AccessError(404, NOT_FOUND)

    # ---------- API keys ----------

    def key_scope(self, owner, value):
        """Check a key's scope against what its user can do now: a key never does more than its user."""
        if not isinstance(value, dict) or set(value) != {'access', 'models'} or value['access'] not in ('read', 'write'):
            raise ValidationError({'scope': 'Send access (read or write) and models (a list, or null for all).'})
        models = self.models()
        names = value['models']
        if names is not None and (not isinstance(names, list) or not names or len(names) > 50
                                  or any(not isinstance(name, str) or name not in models for name in names) or len(set(names)) != len(names)):
            raise ValidationError({'scope': 'Choose models from this instance, each once.'})
        user = User(owner['id'], owner['username'], owner['role'])
        chosen = [models[name] for name in names] if names is not None else list(models.values())
        hidden = [model.__name__ for model in chosen if not self.business.policy.allows(user, model, 'read')]
        if names is not None and hidden:
            raise ValidationError({'scope': f"{owner['username']} can't read {', '.join(hidden)}. A key can never do more than the user it acts as."})
        if value['access'] == 'write' and not any(self.business.policy.allows(user, model, op) for model in chosen for op in ('create', 'update', 'delete')):
            raise ValidationError({'scope': f"{owner['username']} can only read these, so the key can only read."})
        return {'access': value['access'], 'models': None if names is None else [name for name in models if name in names]}

    def create_key(self, actor, body, personal=False):
        allowed = {'name', 'scope'} if personal else {'name', 'scope', 'user'}
        checked_body(body, allowed, 'Use ' + ', '.join(sorted(allowed)))
        name = body.get('name')
        if not isinstance(name, str) or not name.strip():
            raise ValidationError({'name': 'Give the key a name so you can recognise it later.'})
        if len(name.strip()) > 60:
            raise ValidationError({'name': 'Use at most 60 characters.'})
        with self.database._connection() as connection:
            owner = connection.run(qb.select('evlet_users', 'id', 'username', 'role', 'active')
                                   .where(username=actor.username if personal else str(body.get('user', '')).lower())).one()
            count = connection.run(qb.select('evlet_api_keys', qb.count()).where(user_id=owner['id'] if owner else 0, revoked_at=None)).value()
        if owner is None or not owner['active']:
            raise ValidationError({'user': 'Choose an active user.'})
        if (self.roles.get(owner['role']) or {}).get('realm') != 'desk':
            raise ValidationError({'user': f"{owner['username']} signs in on the portal. API keys are for desk users only."})
        if not personal and owner['role'] == 'admin' and actor.role != 'admin':
            raise AccessError(403, ADMIN_ONLY)
        if count >= 20:
            raise ValidationError({'_form': 'This user already has 20 keys. Revoke one first.'})
        scope = self.key_scope(owner, body.get('scope', {'access': 'read', 'models': None}))
        detail = 'Created' if personal else f"Created for {owner['username']}"
        row, token = self.business.auth.create_key(owner['id'], name.strip(), scope, lambda connection, row: audit(
            connection, actor.username, 'API keys', row['name'], detail, None, {'user': owner['username'], 'prefix': row['prefix'], 'scope': scope}))
        return {'key': row, 'token': token}

    def revoke_key(self, actor, key_id, personal=False):
        def check(connection, row):
            if not personal and row['role'] == 'admin' and actor.role != 'admin':
                raise AccessError(403, ADMIN_ONLY)
            audit(connection, actor.username, 'API keys', row['name'], 'Revoked', {'user': row['username'], 'prefix': row['prefix']}, None)
        self.business.auth.revoke_key(key_id, actor.id if personal else None, check)

    def my_keys(self, scope, body, user):
        """/api/_settings/me/keys: a person's own keys. Signed-in desk sessions only."""
        path, method = scope['path'].removeprefix('/api/_settings/me/keys'), scope['method']
        if self.business.settings.portal(scope, user):
            raise AccessError(404, NOT_FOUND)
        if path == '' and method == 'GET':
            # The models a key may be narrowed to: the ones this person can read.
            models = [{'name': name, 'label': getattr(model.Meta, 'label', None) or name} for name, model in self.models().items()
                      if self.business.policy.allows(user, model, 'read')]
            return 200, {'items': self.business.auth.keys(user.id), 'models': models}, []
        if path == '' and method == 'POST':
            # A new key is a sensitive personal setting: a current code with two-step on, the password without.
            body = dict(body) if isinstance(body, dict) else {}
            proof = {key: body.pop(key) for key in ('password', 'code') if key in body}
            self.business.settings.reauthenticate(scope, user, proof)
            return 201, self.create_key(user, body, personal=True), []
        match = re.fullmatch(r'/([1-9][0-9]{0,18})', path)
        if match and method == 'DELETE' and int(match[1]) <= 2**63 - 1:
            self.revoke_key(user, int(match[1]), personal=True)
            return 200, {'items': self.business.auth.keys(user.id)}, []
        raise AccessError(404, NOT_FOUND)

    # ---------- state ----------

    def state(self, user, scope):
        from importlib import metadata
        from .routing import host_name
        try:
            version = metadata.version('evlet')
        except metadata.PackageNotFoundError:
            version = ''
        with self.database._connection() as connection:
            overrides = connection.run(qb.select('evlet_overrides', qb.count())).value()
            active, total = connection.run(qb.select('evlet_users', qb.sum('active'), qb.count())).one()
            recent = [dict(row) for row in connection.run(qb.select('evlet_audit', 'id', 'at', 'actor', 'area', 'target', 'detail').order_by('-id').limit(5))]
            from .framework import instance_identity
            identity = instance_identity(connection)
        models = []
        for name, model in self.models().items():
            fields = model.__declared_fields__
            models.append({'name': name, 'label': getattr(model.Meta, 'label', None) or name, 'app': self.app_of.get(name),
                           'fields': [{'name': key, 'label': field.label or key.replace('_', ' ').capitalize(), 'read_only': bool(field.read_only)}
                                      for key, field in fields.items() if not key.startswith('evlet_')],
                           'scopes': self.presets(model), **self.custom.model_state(model)})
        apps = self.system.apps()
        failed = self.system.failed_jobs()
        attention = self.system.attention(apps, failed)
        connectors = self.business.connectors
        for item in connectors.listing()['items']:
            if item['status'] == 'error':
                title = item['account'] or connectors.declared[item['connector']].title
                attention.append({'tone': 'red', 'icon': 'link', 'page': 'email' if item['account'] else 'connectors',
                                  'title': f"{title} isn't connected", 'text': 'The last test failed. Check the details and test again.'})
        attention += self.proxy_attention()
        if self.business.live_routes is not None:
            attention += self.business.live_routes.attention()
        controls = self.routes.controls
        return {
            'instance': {'name': self.business.application.get('name', 'Evlet') if self.business.application else 'Evlet',
                         'host': self.routes.primary or host_name(dict(scope.get('headers', [])).get(b'host', b'')) or 'localhost', 'evlet': version, 'version': self.version,
                         'slug': self.system.instance_name(), 'managed': self.system.path is not None,
                         # Admins on a Controls host only, like the rest of this state; never on a public page.
                         'id': identity['id'] if identity else None, 'project': self.system.project_id(),
                         # The project's mode (project.json), or None outside a project.
                         'mode': self.system.project_mode()},
            'me': user.public(), 'apps': apps, 'models': models, 'roles': self.role_list(), 'jobs': {'failed': failed},
            'routes': [{'host': row.host, 'path': row.path, 'serves': row.serves, 'realm': row.realm, 'source': row.source, 'locked': row.locked} for row in self.routes.rows()],
            'scopes': {key or '': label for key, label in LABELS.items()} | {key: key.replace('_', ' ').capitalize() for key in self.scopes},
            'settings': {key: {'file': file, 'value': self.settings[key]} for key, file in self.files().items()},
            'controls': {'allow_ips': list(controls.allow_ips), 'require_two_step': controls.require_two_step},
            # Sign-in rules for admin accounts: config.py only, never Controls.
            'admin_rules': self.admin_rules(),
            'attention': attention, 'overrides': overrides, 'users': {'active': int(active or 0), 'total': total},
            'audit': recent, 'two_step': self.business.settings.possible(), 'client': str(client_ip(scope, self.business.auth) or ''),
            'remove_fields': self.custom.drop, 'instance_fields': True,
        }

    def proxy_attention(self):
        """One Needs attention item per untrusted peer that sends forwarded headers, never merged, since any device on
        the network can send them."""
        from .auth import trusted_proxies_line
        auth = self.business.auth
        name = self.system.instance_name()
        where = f'Instance(...) in instances/{name}/config.py' if name else 'LocalAuth(...) where the application is built'
        items = []
        for peer in auth.forwarded_peers()[:5]:
            line = trusted_proxies_line(auth.trusted_proxies, [peer])
            items.append({'tone': 'amber', 'icon': 'globe', 'page': 'security', 'title': f'Requests from {peer} name a forwarded client address',
                          'text': f'Evlet ignores the forwarded address because {peer} is not a trusted proxy, so sign-in limits and allowed networks '
                                  f'see {peer} instead of each person. Add this only if {peer} is your reverse proxy: put {line} in {where} and restart. '
                                  'Any other device can send these headers, so otherwise leave it out.',
                          'line': line})
        return items

    # ---------- workspaces ----------

    def customizes(self, scope, user):
        """Admins, and desk roles with "Customize workspaces" on, on the hosts and networks that open Controls.

        Also reported as ``customize_workspaces`` by ``GET /api/_settings/me``. The routes check two-step sign-in."""
        if self.routes is None or self.business.workspaces is None:
            return False
        role = self.roles.get(user.role)
        if user.access is not None or not self.host_allowed(scope) or role is None or role['realm'] != 'desk':
            return False
        if user.role != 'admin' and not role.get('customize_workspaces'):
            return False
        address = client_ip(scope, self.business.auth)
        return not any(allowed and (address is None or not any(address in network for network in _networks(allowed)))
                       for allowed in (self.routes.controls.allow_ips, self.settings['security.controls_ips']))

    def workspace_route(self, scope, body, user):
        """GET /api/_controls/workspaces, PUT and DELETE /api/_controls/workspaces/<key>: the site's workspace overrides."""
        if not self.customizes(scope, user):
            # Like the rest of Controls, the area stays hidden (404). Someone who already opens Controls sees it
            # exists, so they get 403 with the reason instead.
            if self.routes is not None and self.allows(scope, user):
                raise AccessError(403, WORKSPACE_ACCESS)
            raise AccessError(404, NOT_FOUND)
        required = self.routes.controls.require_two_step or self.two_step_required(user.role) and self.business.settings.possible()
        if required and not user.two_step:
            raise AccessError(403, TWO_STEP)
        path, method = scope['path'].removeprefix('/api/_controls/workspaces'), scope['method']
        if method not in ('GET', 'HEAD'):
            self.business.settings.recently_verified(user)
        if path == '' and method == 'GET':
            return 200, self.workspace_listing(user), []
        match = re.fullmatch(r'/([a-z][a-z0-9_]{0,63})', path)
        if match and method == 'PUT':
            self.save_workspace(user, match[1], body)
            return 200, self.workspace_listing(user), []
        if match and method == 'DELETE':
            self.reset_workspace(user, match[1])
            return 200, self.workspace_listing(user), []
        raise AccessError(404, NOT_FOUND)

    def workspace_listing(self, user):
        """Each workspace with its saved override and who changed it, and how it looks to this person without and with it."""
        workspaces = self.business.workspaces
        with self.database._connection() as connection:
            stored = {row['key']: row for row in connection.run(
                qb.select(qb.table('evlet_overrides', 'o'), 'o.key', 'o.value', 'o.changed_at', 'u.username')
                .join(qb.table('evlet_users', 'u'), qb.eq('u.id', qb.col('o.changed_by')), left=True).where(qb.eq('o.kind', 'workspace')))}
        schema = self.business.schema(user)
        declared = {entry['key']: entry for entry in workspaces.view(user, schema, overrides=False)}
        effective = {entry['key']: entry for entry in schema.get('workspaces', ())}
        items = []
        for plan in workspaces.effective():
            row = stored.get(plan['key'])
            items.append({'key': plan['key'], 'label': plan['label'], 'source': plan['source'], 'app': plan['app'],
                          'override': None if row is None else json.loads(row['value']),
                          'changed_by': None if row is None else row['username'], 'changed_at': None if row is None else row['changed_at'],
                          'declared': declared.get(plan['key']), 'effective': effective.get(plan['key'])})
        listed = {item['key'] for item in items}
        # A saved override that no longer applies stays listed, so it can be reset.
        items += [{'key': key, 'label': key, 'source': 'unknown', 'app': None, 'override': json.loads(row['value']), 'changed_by': row['username'],
                   'changed_at': row['changed_at'], 'declared': None, 'effective': None} for key, row in stored.items() if key not in listed]
        return {'items': items, 'problems': [problem for problem in self.problems if problem['kind'] == 'workspace']}

    def save_workspace(self, user, key, body):
        stored, compiled = self.business.workspaces.check_override(key, body)
        custom = compiled['custom']
        if not custom and compiled['label'] is None and compiled['icon'] is None and not compiled['groups']:
            return self.reset_workspace(user, key, missing_ok=True)
        with self.database.transaction() as tx:
            row = tx.connection.run(qb.select('evlet_overrides', 'value').where(kind='workspace', key=key)).one()
            before = None if row is None else json.loads(row['value'])
            if before == stored:
                return
            tx.connection.run(qb.insert('evlet_overrides', kind='workspace', key=key, value=json.dumps(stored, sort_keys=True), changed_by=user.id,
                                        changed_at=int(time.time())).on_conflict('kind', 'key').do_update(
                value=qb.col('excluded.value'), changed_by=qb.col('excluded.changed_by'), changed_at=qb.col('excluded.changed_at')))
            audit(tx.connection, user.username, 'Workspaces', key, 'Added' if custom and before is None else 'Changed', before, stored)
            self.publish(tx)
        self.refresh()

    def reset_workspace(self, user, key, *, missing_ok=False):
        workspaces = self.business.workspaces
        with self.database.transaction() as tx:
            row = tx.connection.run(qb.select('evlet_overrides', 'value').where(kind='workspace', key=key)).one()
            if row is None:
                if missing_ok or any(plan['key'] == key for plan in workspaces.plans):
                    return
                raise AccessError(404, 'No workspace has this key')
            before = json.loads(row['value'])
            tx.connection.run(qb.delete('evlet_overrides').where(kind='workspace', key=key))
            audit(tx.connection, user.username, 'Workspaces', key, 'Removed' if before.get('custom') else 'Reset to the declared workspace', before, None)
            self.publish(tx)
        self.refresh()

    # ---------- HTTP ----------

    def dispatch(self, scope, body, user):
        if scope['path'] == '/api/_controls/workspaces' or scope['path'].startswith('/api/_controls/workspaces/'):
            return self.workspace_route(scope, body, user)
        self.check(scope, user)
        path, method = scope['path'].removeprefix('/api/_controls'), scope['method']
        # Every change asks for a recent two-step code; reading, trying a naming series, previewing a print design
        # and checking that MCP is reachable do not.
        if method not in ('GET', 'HEAD') and not re.fullmatch(r'/naming/[A-Za-z][A-Za-z0-9_]{0,63}/try', path) and path not in ('/prints/preview', '/mcp/reach'):
            self.business.settings.recently_verified(user)
        if (path == '/prints' or path.startswith('/prints/')) and self.business.prints is not None:
            response = self.business.prints.designer.dispatch(path, method, body, user)
            if response is not None:
                return response
        if path == '/state' and method == 'GET':
            return 200, self.state(user, scope), []
        if path == '/overrides':
            if method == 'GET':
                return 200, self.overrides(), []
            if method == 'POST':
                return 200, self.save(user, body), []
        if path == '/users':
            if method == 'GET':
                query = params(scope, 'offset', 'limit', 'q', 'active', 'role')
                try:
                    offset, limit = int(query.get('offset', '0')), int(query.get('limit', '100'))
                except ValueError:
                    raise ValidationError({'_query': 'Use integer offset and limit'}) from None
                if query.get('active') not in (None, 'true', 'false'):
                    raise ValidationError({'active': 'Use true or false'})
                return 200, self.users(offset, limit=limit, q=query.get('q', ''), role=query.get('role') or None,
                                       active=None if 'active' not in query else query['active'] == 'true'), []
            if method == 'POST':
                return 201, self.add_user(user, body).public(), []
        match = re.fullmatch(r'/users/([1-9][0-9]{0,18})', path)
        if match and method == 'PATCH' and int(match[1]) <= 2**63 - 1:
            self.change_user(user, int(match[1]), body)
            return 204, None, []
        if path == '/roles':
            if method == 'GET':
                return 200, {'items': self.role_list()}, []
            if method == 'POST':
                self.create_role(user, body)
                return 201, {'items': self.role_list()}, []
        match = re.fullmatch(r'/fields/([A-Za-z][A-Za-z0-9_]{0,63})(?:/(x_[a-z0-9_]{1,38}))?', path)
        if match and method == 'POST' and not match[2]:
            return 201, self.custom.add_field(user, match[1], body), []
        if match and method == 'DELETE' and match[2]:
            return 200, self.custom.remove_field(user, match[1], match[2]), []
        match = re.fullmatch(r'/naming/([A-Za-z][A-Za-z0-9_]{0,63})/(counters|try)', path)
        if match and match[2] == 'counters' and method == 'GET':
            return 200, self.custom.counters(match[1]), []
        if match and match[2] == 'counters' and method == 'POST':
            return 200, self.custom.set_counter(user, match[1], body), []
        if match and match[2] == 'try' and method == 'POST':
            return 200, self.custom.try_name(match[1], body), []
        if path == '/periods' and method == 'GET':
            return 200, self.periods(), []
        if path == '/periods' and method == 'POST':
            self.set_period(user, body)
            return 200, self.periods(), []
        if path == '/overrides/export' and method == 'GET':
            from .controls_export import export
            return 200, export(self, params(scope, 'kind', 'key')), []
        if path == '/audit' and method == 'GET':
            return 200, self.system.audit(params(scope, 'area', 'q', 'before')), []
        if path == '/system' and method == 'GET':
            return 200, self.system.overview(), []
        if path == '/routing' and method == 'GET':
            return 200, self.system.routing(), []
        if path == '/routing/check' and method == 'POST':
            return 200, self.system.check_hosts(user), []
        match = re.fullmatch(r'/routing/hosts(?:/([a-z0-9.-]{1,253})(/check|/status)?)?', path)
        if match:
            return 200, self.system.data_host(user, method, match[1], (match[2] or '').lstrip('/'), body), []
        if path == '/jobs' and method == 'GET':
            return 200, self.system.jobs(), []
        # Unsaved changes: counts and sizes only, never what was changed.
        if path == '/unsaved' and method == 'GET':
            return 200, self.business.unsaved.summary(), []
        if path == '/unsaved/clear' and method == 'POST':
            return 200, self.business.unsaved.clear_older(user, body), []
        match = re.fullmatch(r'/jobs/schedules/([a-z][a-z0-9_]{0,63})(/run)?', path)
        if match and method == 'POST':
            return 200, self.system.run_schedule(user, match[1]) if match[2] else self.system.set_schedule(user, match[1], body), []
        match = re.fullmatch(r'/jobs/([1-9][0-9]{0,18})/retry', path)
        if match and method == 'POST' and int(match[1]) <= 2**63 - 1:
            return 200, self.system.retry(user, int(match[1])), []
        if path == '/connectors' and method == 'GET':
            return 200, self.business.connectors.listing(), []
        match = re.fullmatch(r'/connectors/([a-z0-9:_-]{2,72})(/test|/default)?', path)
        if match:
            from .connectors import SecretKeyError
            try:
                return self.connector(user, method, match[1], match[2], body)
            except SecretKeyError as exc:
                raise AccessError(503, str(exc)) from None
        if path == '/mcp' and method == 'GET':
            return 200, self.business.assistants.overview(scope), []
        if path == '/mcp/reach' and method == 'POST':
            return 200, self.business.assistants.reach(scope, user), []
        if path == '/tools' and method == 'GET':
            # The Tool log: every call from Eva, MCP clients and the API.
            from .tools import query_of
            return 200, self.business.tools.calls(query_of(scope)), []
        if path in ('/eva', '/eva/usage') and method == 'GET':
            from .eva import configuration, usage_report
            eva = self.business.eva
            if path == '/eva':
                return 200, configuration(self.business), []
            if eva is None:
                raise AccessError(404, 'Eva is turned off in the application configuration.')
            return 200, usage_report(eva, scope), []
        match = re.fullmatch(r'/mcp/([1-9][0-9]{0,18})', path)
        if match and method == 'DELETE' and int(match[1]) <= 2**63 - 1:
            self.business.assistants.revoke(user, int(match[1]), personal=False)
            return 200, self.business.assistants.overview(scope), []
        if path == '/keys':
            if method == 'GET':
                query = params(scope, 'before', 'limit', 'q', 'user')
                try:
                    before = int(query['before']) if 'before' in query else None
                    limit = int(query.get('limit', '100'))
                except ValueError:
                    raise ValidationError({'_query': 'Use integer before and limit'}) from None
                return 200, self.business.auth.key_page(before=before, limit=limit, q=query.get('q', ''), user=query.get('user') or None), []
            if method == 'POST':
                return 201, self.create_key(user, body), []
        match = re.fullmatch(r'/keys/([1-9][0-9]{0,18})', path)
        if match and method == 'DELETE' and int(match[1]) <= 2**63 - 1:
            self.revoke_key(user, int(match[1]))
            return 200, self.business.auth.key_page(), []
        match = re.fullmatch(r'/roles/([a-z][a-z0-9_]{1,30})', path)
        if match and method == 'PATCH':
            self.change_role(user, match[1], body)
            return 200, {'items': self.role_list()}, []
        if match and method == 'DELETE':
            self.delete_role(user, match[1])
            return 200, {'items': self.role_list()}, []
        raise AccessError(404, NOT_FOUND)


def params(scope, *names):
    """The named query parameters of a request, each once; anything else is refused."""
    try:
        found = parse_qs(scope.get('query_string', b'').decode('ascii'), keep_blank_values=True, max_num_fields=len(names))
    except (ValueError, UnicodeError):
        raise ValidationError({'_query': 'Use valid query parameters'}) from None
    if set(found) - set(names) or any(len(values) > 1 for values in found.values()):
        raise ValidationError({'_query': 'Use only ' + ', '.join(names)})
    return {key: values[0] for key, values in found.items()}


class _Probe:
    id, username, role, links = 0, 'probe', 'viewer', ()


def set_period_lock(context, model, scope_id, value, reason):
    """evlet.periods.set_lock: one lock set from trusted code, with the Periods page's rules (evlet/periods.py)."""
    from datetime import date, datetime
    from .periods import save_lock, scope_of
    from .permissions import CALLER
    if not hasattr(context, '_tx') or not hasattr(context, 'user'):
        raise ValueError('Pass a document context (business.context(user), self.context): the audit row names its user')
    if CALLER.get():
        raise AccessError(403, 'Period locks are set from trusted code or in Controls, Periods')
    if context.readonly:
        raise AccessError(403, 'This context is read only')
    if context.user is None:
        raise ValueError('A document context needs a User: the audit row names who changed the lock')
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError('Give the reason for changing a period lock')
    if value is not None and (type(value) is not date):
        raise ValueError('A lock date is a datetime.date, or None to open every period')
    session, key = scope_of(context, model, scope_id)
    if not session.connection.table_exists('evlet_period_locks'):
        raise ValueError('Period locks need Controls: evlet_period_locks does not exist')
    row = session.connection.run(qb.select('evlet_period_locks', 'lock_date').where(scope=key)).one()
    current = None if row is None else date.fromisoformat(row[0])
    if current is not None and (value is None or value < current) and context.user.role != 'admin':
        raise AccessError(403, 'Only an admin can move a period lock earlier or open closed periods')
    before = save_lock(session.connection, key, value, context.user, reason.strip())
    session._period_locks = None  # The next write in this transaction reads the locks again.
    return None if before is None else date.fromisoformat(before)

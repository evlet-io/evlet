"""Explicit app contributions and per-instance runtime configuration."""

from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
import importlib
from importlib.util import spec_from_file_location
from importlib.abc import MetaPathFinder
from importlib.machinery import PathFinder, SourceFileLoader, SourcelessFileLoader
import json
import os
import re
import runpy
import sqlite3
import sys
from zoneinfo import ZoneInfo
from types import SimpleNamespace

from . import qb
from .adapter import Column, TableDefinition
from .app import Application
from .database import Database, POSTGRESQL_REMOVED
from .events import EventStore
from .jobs import JobQueue
from .auth import LocalAuth
from .storage import LocalFileStorage
from .migrations import Migration
from .permissions import Policy
from .models import Registry
from .routing import resolve_routes
from .writes import read_file


@dataclass(frozen=True)
class Instance:
    name: str
    database: str = 'sqlite'
    storage: str = 'local'
    domain: str | None = None
    timezone: str = 'UTC'
    # Whether admins may create, install and change this instance's custom apps through its MCP. None: in development only.
    custom_apps: bool | None = None
    # Reverse proxies whose X-Forwarded-For is believed, such as ("127.0.0.1", "::1"). Empty: none.
    trusted_proxies: tuple = ()
    # `security = Security(...)` beside `instance` in config.py; read_instance fills it in.
    security: object = field(default=None, init=False, compare=False, repr=False)
    # Optional standards-based sign-in provider; local accounts remain available by default.
    oidc: object = field(default=None, init=False, compare=False, repr=False)
    # `ai = AI(...)` beside `instance` in config.py: Eva's hard gate. None keeps Eva off.
    ai: object = field(default=None, init=False, compare=False, repr=False)

    def __post_init__(self):
        from .cli.project import valid_name
        from .auth import proxy_networks
        valid_name(self.name)
        object.__setattr__(self, 'trusted_proxies', proxy_networks(self.trusted_proxies))
        ZoneInfo(self.timezone)
        if self.custom_apps not in (None, True, False):
            raise ValueError('Instance custom_apps is True, False or None (in development only)')
        if self.database in ('postgres', 'postgresql'):
            raise ValueError(POSTGRESQL_REMOVED)
        if self.database != 'sqlite':
            raise ValueError('The instance CLI supports isolated SQLite databases')
        if self.storage != 'local':
            raise ValueError('The instance CLI supports local private file storage')
        if self.domain is not None and (not isinstance(self.domain, str) or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', self.domain) or '..' in self.domain):
            raise ValueError('Instance domain must be a lowercase hostname without a scheme, path or port')


@dataclass(frozen=True)
class Schedule:
    name: str
    task: str
    every: int
    payload: dict = field(default_factory=dict)


@dataclass(frozen=True)
class AppSchedule(Schedule):
    """A Schedule a flat app declares in services/: reloads reconcile it and a removed one is disabled."""
    app: str = ''


@dataclass(frozen=True)
class AppDefinition:
    """Trusted Python registrations, composed using the existing framework APIs."""

    models: tuple = ()
    views: tuple = ()
    children: tuple = ()
    attachments: tuple = ()
    permissions: dict = field(default_factory=dict)
    migrations: tuple = ()
    tasks: tuple = ()
    schedules: tuple = ()
    ui: object = None
    reports: tuple = ()
    apis: tuple = ()
    frontends: tuple = ()
    api_scopes: tuple = ()
    roles: dict = field(default_factory=dict)
    scopes: dict = field(default_factory=dict)
    settings: type | None = None
    preferences: type | None = None
    connectors: tuple = ()
    workspaces: tuple = ()
    # PrintDesign classes the app ships (a flat app declares them in prints.py).
    prints: tuple = ()
    # Additions to other apps' models (evlet.Extend), applied in app install order.
    extensions: tuple = ()
    # Pages drawn inside the desk's main area (evlet.Page; a flat app declares them in pages.py).
    pages: tuple = ()
    # The app is not the owner's own: evlet export refuses a project or instance holding it (docs/operations/export.md).
    proprietary: bool = False

    def __post_init__(self):
        # Kept so app definitions that pass views=() still work.
        if tuple(self.views) or self.ui is not None:
            raise ValueError('Python pages (views and ui) were removed in Evlet 0.4: delete them from AppDefinition')
        for name in ('models', 'views', 'children', 'attachments', 'migrations', 'tasks', 'schedules', 'reports', 'apis', 'frontends', 'api_scopes', 'connectors', 'workspaces', 'prints', 'pages', 'extensions'):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        object.__setattr__(self, 'permissions', dict(self.permissions))
        if not isinstance(self.proprietary, bool):
            raise ValueError('AppDefinition proprietary is True or False')
        from .auth import PORTAL, RESERVED_ROLES, ROLE_ID, ROLES
        object.__setattr__(self, 'roles', dict(self.roles))
        for role, base in self.roles.items():
            if not isinstance(role, str) or not ROLE_ID.fullmatch(role) or role in ROLES or role in RESERVED_ROLES or base not in ('editor', 'viewer', PORTAL):
                raise ValueError(f'roles maps a new lowercase role id to its base, editor, viewer or portal: {role!r}')
        object.__setattr__(self, 'scopes', dict(self.scopes))
        if any(not isinstance(key, str) or not ROLE_ID.fullmatch(key) or not callable(scope) for key, scope in self.scopes.items()):
            raise ValueError('scopes maps lowercase names to callables returning query filters')
        from .services import CalendarSchedule
        if any(not isinstance(schedule, (Schedule, CalendarSchedule)) for schedule in self.schedules):
            raise ValueError('Register Schedule definitions')
        from .settings import AppSettings, UserPreferences
        for name, base in (('settings', AppSettings), ('preferences', UserPreferences)):
            value = getattr(self, name)
            if value is not None and not (isinstance(value, type) and issubclass(value, base) and value is not base):
                raise ValueError(f'{name} takes a subclass of {base.__name__}')
        from .routing import ApiScope, Frontend
        if any(not isinstance(frontend, Frontend) for frontend in self.frontends):
            raise ValueError('Register Frontend definitions')
        if any(not isinstance(scope, ApiScope) for scope in self.api_scopes):
            raise ValueError('Register ApiScope definitions')
        from .connectors import Connector
        if any(not isinstance(connector, Connector) for connector in self.connectors):
            raise ValueError('Register Connector definitions')
        from .workspaces import Workspace
        if any(not isinstance(workspace, Workspace) for workspace in self.workspaces):
            raise ValueError('Register Workspace definitions')


def read_instance(path):
    if not path.is_dir() or not (path / 'config.py').is_file() or (path / 'config.py').is_symlink():
        raise ValueError(f'Instance does not exist or has invalid configuration: {path.name}')
    for relative in ('data', 'data/database.sqlite3', 'data/sessions.sqlite3', 'data/logs.sqlite3', 'data/eva.sqlite3', 'data/backups', 'files', 'files/private', 'custom_apps', 'apps.lock', '.evlet.lock', 'routes.py', 'secret.key'):
        target = path / relative
        if target.is_symlink() or not target.resolve().is_relative_to(path.resolve()):
            raise ValueError(f'Instance path cannot escape through a symbolic link: {relative}')
    namespace = runpy.run_path(str(path / 'config.py'))
    value = namespace.get('instance')
    if not isinstance(value, Instance) or value.name != path.name:
        raise ValueError('config.py must define instance = Instance(name=the_directory_name, ...)')
    from .auth import Security
    security = namespace.get('security', Security())
    if not isinstance(security, Security):
        raise ValueError('config.py security must be security = Security(password_min=..., admin_two_step=..., two_step=..., admin_sign_in=..., session_hours=..., lockout=...)')
    object.__setattr__(value, 'security', security)
    oidc = namespace.get('oidc')
    if oidc is not None:
        from .auth import OIDC
        if not isinstance(oidc, OIDC):
            raise ValueError('config.py oidc must be an OIDC(...) configuration or None')
    object.__setattr__(value, 'oidc', oidc)
    from .eva import AI
    ai = namespace.get('ai')
    if ai is not None and not isinstance(ai, AI):
        raise ValueError('config.py ai must be ai = AI(enabled=..., models={...})')
    object.__setattr__(value, 'ai', ai)
    return value


def read_routes(path):
    """Run the optional trusted instances/<name>/routes.py under the same checks as config.py."""
    target = path / 'routes.py'
    if not target.exists() and not target.is_symlink():
        return None
    if target.is_symlink() or not target.is_file() or not target.resolve().is_relative_to(path.resolve()):
        raise ValueError(f'Instance routes must be a regular file: {path.name}/routes.py')
    return runpy.run_path(str(target))


def read_lock(path):
    try:
        value = json.loads((path / 'apps.lock').read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(f'Cannot read {path.name}/apps.lock: {exc}') from None
    if not isinstance(value, dict) or set(value) - {'evlet'} != {'apps'} or not isinstance(value['apps'], dict):
        raise ValueError('Invalid apps.lock; expected an apps object')
    # Locks written before framework versioning have no evlet entry; serving then asks for evlet migrate.
    framework = value.get('evlet')
    if 'evlet' in value and (not isinstance(framework, dict) or set(framework) != {'version', 'schema'}
                             or any(not isinstance(item, str) or not item for item in framework.values())):
        raise ValueError('Invalid evlet entry in apps.lock')
    from .cli.project import valid_name
    for name, entry in value['apps'].items():
        valid_name(name)
        # "custom": true marks an app of this instance alone, loaded from its custom_apps folder.
        if not isinstance(entry, dict) or set(entry) - {'custom'} != {'version', 'source', 'commit', 'sha256'} or entry.get('custom', True) is not True:
            raise ValueError(f'Invalid lock entry for {name}')
        if any(not isinstance(entry[key], str) or not entry[key] for key in ('version', 'source', 'sha256')) or not re.fullmatch('[0-9a-f]{64}', entry['sha256']):
            raise ValueError(f'Invalid lock metadata for {name}')
        if entry['commit'] is not None and not isinstance(entry['commit'], str):
            raise ValueError(f'Invalid revision for {name}')
    return value


# The project id lives in the committed project.json, so a clone shares it; evlet project new-id gives a fork its own.
PROJECT_FILE = 'project.json'
PROJECT_MODES = ('development', 'production')
# Optional "hosting" key: "shared" puts every instance in shared-hosting mode (connectors.shared_hosting).
PROJECT_HOSTING = ('standard', 'shared')


def read_project(root):
    """{'id', 'created', 'mode'} from the project's project.json, or None when it has none yet."""
    target = Path(root) / PROJECT_FILE
    if target.is_symlink():
        raise ValueError(f'{PROJECT_FILE} cannot be a symbolic link')
    try:
        value = json.loads(target.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, ValueError):
        raise ValueError(f'{target} is not valid JSON. Fix it, or remove it and run evlet project for a new id') from None
    from .identity import decode
    try:
        if not isinstance(value, dict) or not isinstance(value.get('id'), str) or not decode(value['id']) \
                or value['id'] != value['id'].lower() or not isinstance(value.get('created'), str) or value.get('mode') not in PROJECT_MODES \
                or value.get('hosting', 'standard') not in PROJECT_HOSTING:
            raise ValueError
    except ValueError:
        raise ValueError(f'{target} must hold {{"id": a 13-character id, "created": a date, "mode": "development" or "production"}}, '
                         'and optionally "hosting": "standard" or "shared". Fix it, or remove it and run evlet project for a new id') from None
    return value


def apply_hosting(root):
    """Start an instance process in its project's hosting mode: "hosting": "shared" in project.json sets
    EVLET_SHARED_HOSTING=1 for this process and its children. The variable may also come from outside (an agent's
    service environment); a project never turns it off."""
    from .connectors import SHARED_HOSTING
    if (read_project(root) or {}).get('hosting') == 'shared':
        os.environ[SHARED_HOSTING] = '1'


def shared_project(root):
    """Whether the instances of the project at root belong to different customers (shared hosting)."""
    from .connectors import shared_hosting
    return shared_hosting() or (read_project(root) or {}).get('hosting') == 'shared'


def customers_isolated(root):
    """Whether app code in one instance of the project at root is kept from the instances of other customers.

    The one switch for custom apps in shared hosting. False there: a served instance is kept to itself (evlet/sandbox.py),
    but the project endpoint still builds, installs and migrates custom apps as itself."""
    return not shared_project(root)


def custom_apps_refusal(root, config=None):
    """Why the project at root cannot have custom apps, or None.

    Not while one customer's app could read another customer's instance (customers_isolated). With config (the
    Instance), also why its admins may not manage them through MCP."""
    if not customers_isolated(root):
        return ('Custom apps are not available in shared hosting yet: their code could read the other instances of the project. '
                'Move the instance to a project of its own')
    if config is None:
        return None
    record = read_project(root)
    if config.custom_apps is False:
        return 'Custom apps are turned off for this instance (custom_apps=False in config.py)'
    # A missing project.json counts as production, as for the project tools.
    if config.custom_apps is None and (record is None or record['mode'] == 'production'):
        return 'In production, custom apps need custom_apps=True in the config.py of the instance. The server owner sets it'
    return None


def instance_identity(path):
    """{'id', 'name', 'created'} of the instance, read without writing, or None when it has no id yet."""
    database = Path(path) / 'data/database.sqlite3'
    if not database.is_file() or database.is_symlink():
        return None
    from .framework import instance_identity as read
    with closing(read_file(database)) as connection:
        return read(connection)


def check_identity(root, name):
    """Refuse to serve a copied instance: one whose id was made for another folder."""
    mine = instance_identity(Path(root) / 'instances' / name)
    if mine is None or mine['name'] == name:
        return
    for other in sorted(Path(root, 'instances').iterdir()):
        if other.name == name or other.name.startswith('.') or not other.is_dir():
            continue
        try:
            theirs = instance_identity(other)
        except (OSError, ValueError, sqlite3.Error):
            continue
        if theirs is not None and theirs['id'] == mine['id']:
            raise ValueError(f'Instance {name} has the same instance id ({mine["id"]}) as instance {other.name}: its folder was '
                             f'copied. Give it its own id with evlet instance new-id {name}, then start it again')


# The installed apps and Evlet version, one row written by evlet install and evlet migrate (evlet/cli/install.py).
INSTALLED_APPS = TableDefinition('evlet_installed_apps', (Column('id', 'INTEGER', primary=True), Column('manifest', 'TEXT', required=True)),
                                 checks=(qb.eq('id', 1),))


def database_state(database):
    if not database.exists():
        return {'apps': {}}
    with closing(read_file(database)) as connection:
        if not connection.table_exists('evlet_installed_apps'):
            raise ValueError('Database is not managed by this instance installer; do not adopt existing customer databases implicitly')
        manifest = connection.run(qb.select('evlet_installed_apps', 'manifest').where(id=1)).value()
        if manifest is None:
            raise ValueError('Instance installation record is missing')
        return json.loads(manifest)


def require_consistent(path):
    if (path / '.install-journal.json').exists():
        raise ValueError('Interrupted installation detected. Run evlet migrate with this instance selected to recover')
    locked = read_lock(path)
    if database_state(path / 'data/database.sqlite3') != locked:
        raise ValueError('Database installation state differs from apps.lock; restore the matching lock or recover the interrupted installation')
    return locked


class _SourceLoader(SourceFileLoader):
    def get_code(self, fullname):
        # Application imports use Python source, not timestamp-based bytecode.
        return self.source_to_code(self.get_data(self.path), self.path)


class _AppImports(MetaPathFinder):
    def __init__(self, packages=()):
        self.paths = {package.name: package.source_root for package in packages}

    def find_spec(self, fullname, path=None, target=None):
        package_name = fullname.split('.')[0]
        root = self.paths.get(package_name)
        if root is None:
            package = sys.modules.get(package_name)
            loader = getattr(getattr(package, '__spec__', None), 'loader', None)
            if not isinstance(loader, _SourceLoader):
                return None
            root = Path(loader.path).parent
        if fullname == package_name:
            spec = spec_from_file_location(fullname, root / '__init__.py', submodule_search_locations=[str(root)])
        else:
            spec = PathFinder.find_spec(fullname, path)
        if spec is None:
            raise ModuleNotFoundError('Application imports require Python source files: ' + fullname, name=fullname)
        if spec and spec.origin and not Path(spec.origin).resolve().is_relative_to(root.resolve()):
            raise ImportError('Application imports cannot escape their package root')
        if spec and isinstance(spec.loader, SourceFileLoader):
            spec.loader = _SourceLoader(fullname, spec.origin)
        elif spec and isinstance(spec.loader, SourcelessFileLoader):
            raise ImportError('Application imports require Python source files')
        return spec


# This finder keeps no app paths; loaded package specs define its scope.
_runtime_imports = _AppImports()

from threading import RLock
from contextlib import contextmanager
_import_lock = RLock()
_active_sources = {}


@contextmanager
def activate_generation(app):
    packages = getattr(app, '_source_packages', ())
    with _import_lock:
        for package in packages:
            active = _active_sources.get(package.name)
            if active and active[0] != package.source_root:
                raise ValueError('Another generation is active; stop its runtime before loading ' + package.name)
        for package in packages:
            path, count = _active_sources.get(package.name, (package.source_root, 0))
            _active_sources[package.name] = (path, count + 1)
    try: yield
    finally:
        with _import_lock:
            for package in packages:
                path, count = _active_sources[package.name]
                if count == 1: del _active_sources[package.name]
                else: _active_sources[package.name] = (path, count - 1)


def load_definitions(packages, *, modules=None):
    with _import_lock:
        for package in packages:
            active = _active_sources.get(package.name)
            if active and active[0] != package.source_root:
                raise ValueError('Another generation is active; stop its runtime before loading ' + package.name)
        return _load_definitions(packages, modules=modules)


def _load_definitions(packages, *, modules=None):
    # All imports happen only after the caller has selected and trusted these apps.
    for package in packages:
        for name in list(sys.modules):
            if name == package.name or name.startswith(package.name + '.'):
                old = getattr(sys.modules[name], '__file__', None)
                loader = getattr(getattr(sys.modules[name], '__spec__', None), 'loader', None)
                if old and Path(old).resolve().is_relative_to(package.path) and isinstance(loader, _SourceLoader):
                    continue
                if old and not Path(old).resolve().is_relative_to(package.path) and not isinstance(loader, _SourceLoader):
                    raise ValueError(f'App {package.name} conflicts with an already imported Python package')
                del sys.modules[name]
    importlib.invalidate_caches()
    if _runtime_imports not in sys.meta_path:
        sys.meta_path.insert(0, _runtime_imports)
    finder = _AppImports(packages)
    sys.meta_path.insert(0, finder)
    try:
        definitions = []
        for package in packages:
            if package.layout == 'flat':
                from .builds import discover
                definitions.append((package.name, discover(package, None if modules is None else modules[package.name])))
                continue
            module = importlib.import_module(package.name + '.hooks')
            if not Path(module.__file__).resolve().is_relative_to(package.path):
                raise ValueError(f'Loaded {package.name} from the wrong source directory')
            definition = getattr(module, 'app', None)
            if not isinstance(definition, AppDefinition):
                raise ValueError(f'{package.name}.hooks must export app = AppDefinition(...)')
            definitions.append((package.name, definition))
        return definitions
    finally:
        sys.meta_path.remove(finder)


def migration_plan(definitions, database):
    available = {}
    for name, definition in definitions:
        for migration in definition.migrations:
            if not isinstance(migration, Migration):
                raise ValueError(f'{name} must register Migration objects')
            key = f'app{len(name)}_{name}__' + migration.name
            if key in available:
                raise ValueError(f'Duplicate migration {key}')
            available[key] = Migration(key, *migration.operations)
    existing = []
    if database.exists():
        with closing(read_file(database)) as connection:
            if connection.table_exists('evlet_migrations'):
                existing = [row[0] for row in connection.run(qb.select('evlet_migrations', 'name').order_by('position'))]
    if set(existing) - available.keys():
        raise ValueError('An installed app removed migration history')
    # Interleaved releases of several apps keep the database's applied prefix.
    for name, definition in definitions:
        prefix = f'app{len(name)}_{name}__'
        declared = [prefix + item.name for item in definition.migrations]
        applied = [key for key in existing if key.startswith(prefix)]
        if declared[:len(applied)] != applied:
            raise ValueError(f'{name} changed the order of applied migrations')
    return tuple(available[key] for key in (*existing, *(key for key in available if key not in existing)))


def build_instance(config, path, packages, *, port=8000, database_path=None, storage_path=None, development=False):
    from .builds import prepare
    apply_hosting(path.parent.parent)
    if any(package.custom for package in packages) and (refused := custom_apps_refusal(path.parent.parent)):
        raise ValueError(refused)
    pinned, manifest = prepare(path.parent.parent, packages)
    definitions = load_definitions(pinned, modules=manifest['modules'])
    registry = Registry(*(model for _, definition in definitions for model in definition.models),
                        extensions=tuple(extension for _, definition in definitions for extension in definition.extensions))
    registry._freeze_ui = True
    database_path = database_path or path / 'data/database.sqlite3'
    migrations = migration_plan(definitions, database_path)
    database = Database(database_path, registry, migrations=migrations)
    routes = resolve_routes(definitions, config, read_routes(path), port=port, roots={package.name: package.source_root for package in pinned})
    secure = routes.primary is not None
    # __Host- cookies on a public instance, so a sibling subdomain cannot set or shadow them.
    auth = LocalAuth(database, origins=routes.origins(), realms=routes.realms(), secure_cookies=secure, allow_setup=development and not secure,
                     cookie_name='__Host-evlet_session' if secure else 'evlet_session',
                     trusted_proxies=config.trusted_proxies, security=config.security,
                     **({'oidc': config.oidc} if config.oidc is not None else {}))
    rules, schedules, roles = {}, [], {role: role for role in ('admin', 'editor', 'viewer', 'portal')}
    for name, definition in definitions:
        for role, base in definition.roles.items():
            if roles.setdefault(role, base) != base:
                raise ValueError(f'Two apps declare role {role} with different bases')
        if rules.keys() & definition.permissions.keys():
            raise ValueError('Two apps registered the same permission rule')
        rules.update(definition.permissions)
        schedules.extend(definition.schedules)
    policy = Policy(registry, rules=rules, roles=roles)
    events = EventStore(database)
    from .builds import clash
    clash(definitions, 'tasks', 'Task')
    clash(definitions, 'schedules', 'Schedule')
    jobs = JobQueue(database, [task for _, definition in definitions for task in definition.tasks], tenant=config.name.replace('_', '-'), events=events, policy=policy)
    storage = LocalFileStorage(storage_path or path / 'files/private')
    services = SimpleNamespace(database=database, auth=auth, policy=policy, jobs=jobs, events=events, storage=storage, settings=None, preferences=None)
    options = {key: tuple(item for _, definition in definitions for item in getattr(definition, key)) for key in ('children', 'attachments')}
    app = Application(database, auth=auth, policy=policy, events=events, jobs=jobs,
                      reports=tuple(report for _, definition in definitions for report in definition.reports),
                      apis=tuple(endpoint for _, definition in definitions for endpoint in definition.apis),
                      storage=storage, name=config.name.replace('_', ' ').title(), routes=routes, ai=config.ai,
                      prints=tuple(design for _, definition in definitions for design in definition.prints), **options)
    app.managed_framework = True
    # The custom app tools of this instance's MCP, when a project endpoint runs it and its configuration allows them.
    if custom_apps_refusal(path.parent.parent, config) is None:
        from .app_tools import AppTools
        app.business.custom_apps = AppTools.from_environment()
    app.business.timezone = config.timezone
    # One key for connector secrets, two-step secrets and backup codes (evlet.secrets).
    from .secrets import SecretKey
    app.business.secret_key = SecretKey(path / 'secret.key')
    for name, definition in definitions:
        for connector in definition.connectors:
            app.business.connectors.register(name, connector)
    services.connectors = app.business.connectors
    app.business.controls.load(definitions, pinned, path)
    # Each app's declared workspaces, or one automatic workspace for an app that declares none.
    app.business.workspaces.load(definitions, pinned)
    # App pages drawn inside the desk (docs/reference/ui-shell.md#app-pages).
    from .workspaces import compile_pages
    app.business.pages = compile_pages(registry, definitions, {package.name: package.source_root for package in pinned})
    for name, definition in definitions:
        if definition.settings or definition.preferences:
            app.business.settings.register(name, definition.settings, definition.preferences, definition.models)
    services.settings, services.preferences = app.business.settings.values, app.business.settings.preferences
    app.business.build_manifest = manifest
    app._source_packages = pinned
    # Active hosts from evlet_hosts join the table now, so evlet proxy and evlet host list show them too.
    app.live_routes.project = path.parent.parent
    app.live_routes.sites_folder = path / 'sites'
    app.live_routes.refresh(force=True)
    # The project endpoint's management channel: answers only once the endpoint has written control.key.
    from .manage import Manage
    project = path.parent.parent
    app.manage = Manage(path / 'control.key', mode=lambda: (read_project(project) or {}).get('mode', 'production'),
                        lock=path / 'apps.lock')
    app.business.build_directory = path.parent.parent / '.evlet' / 'builds' / manifest['fingerprint']
    return app, tuple(schedules)


# Interval schedules flat apps declare in services/. Written on install or reload, never at startup.
# retired=1: disabled because the declaration was removed, not by an operator.
APP_SCHEDULES = TableDefinition('evlet_app_schedules', (
    Column('name', 'TEXT', primary=True), Column('app', 'TEXT', required=True),
    Column('retired', 'INTEGER', required=True, default=0),
))


def declared(app, schedule):
    """Register or reconcile an app's interval schedule, keeping its next run and an operator's disabled state."""
    import time
    with app.database.transaction() as tx:
        row = tx.connection.run(qb.select('evlet_schedules', 'task', 'payload', 'interval').where(name=schedule.name)).one()
        mine = tx.connection.run(qb.select('evlet_app_schedules', 'app', 'retired').where(name=schedule.name)).one()
    if mine is not None and mine['app'] != schedule.app:
        raise ValueError(f'Schedule {schedule.name} belongs to app {mine["app"]}, which declared it before; '
                         f'give the schedule in {schedule.app} another name')
    if row is None:
        app.business.jobs.schedule(schedule.name, schedule.task, schedule.payload, every=schedule.every)
        with app.database.transaction() as tx:
            tx.connection.run(qb.insert('evlet_app_schedules', name=schedule.name, app=schedule.app, retired=0)
                              .on_conflict('name').do_update(retired=0))
        return
    if mine is None:
        raise ValueError(f'Schedule {schedule.name} declared in {schedule.app}/services already exists and was not declared there '
                         '(an operator schedule, or one an AppDefinition registered); give the declared schedule another name')
    # The same checks as a new schedule: the task exists and the payload is valid JSON for it.
    payload = app.business.jobs._check_schedule(schedule.task, schedule.payload, every=schedule.every)
    with app.database.transaction() as tx:
        changes = {}
        if row['task'] != schedule.task:
            changes['task'] = schedule.task
        if row['payload'] != payload:
            changes['payload'] = payload
        if row['interval'] != schedule.every:
            changes.update(interval=schedule.every, next_run=int(time.time()) + schedule.every)
        if mine['retired']:
            # Declared again after removal: enabled with a fresh due time. An operator-disabled one was never retired.
            changes.update(enabled=1, next_run=int(time.time()) + schedule.every)
        if changes:
            tx.connection.run(qb.update('evlet_schedules', **changes).where(name=schedule.name))
        tx.connection.run(qb.update('evlet_app_schedules', retired=0).where(name=schedule.name))


def register_schedules(app, schedules):
    from .services import Calendar, CalendarSchedule
    import time
    calendar_names = {schedule.name for schedule in schedules if isinstance(schedule, CalendarSchedule)}
    app_names = {schedule.name for schedule in schedules if isinstance(schedule, AppSchedule)}
    with app.database.transaction() as tx:
        tx.connection.ensure_table(APP_SCHEDULES)
        for row in tx.connection.run(qb.select('evlet_app_schedules', 'name').where(retired=0)).all():
            if row['name'] not in app_names:
                # Removed from the app: disabled, history kept. Only an active one is marked retired.
                tx.connection.run(qb.update('evlet_app_schedules', retired=1).where(
                    qb.eq('name', row['name']), qb.exists(qb.select('evlet_schedules', qb.value(1)).where(name=row['name'], enabled=1))))
                tx.connection.run(qb.update('evlet_schedules', enabled=0).where(name=row['name']))
    with app.database.transaction() as tx:
        for row in tx.connection.run(qb.select('evlet_calendar_schedules', 'name')).all():
            # Eva's scheduled tasks belong to people, not to an app release (evlet.eva).
            if row['name'] not in calendar_names and not row['name'].startswith('eva_task_'):
                # Only an active schedule is retired, so an operator-disabled one stays disabled when restored.
                tx.connection.run(qb.update('evlet_calendar_schedules', retired=1).where(
                    qb.eq('name', row['name']), qb.eq('retired', 0),
                    qb.exists(qb.select('evlet_schedules', qb.value(1)).where(name=row['name'], enabled=1))))
                tx.connection.run(qb.update('evlet_schedules', enabled=0).where(name=row['name']))
    for schedule in schedules:
        if isinstance(schedule, CalendarSchedule):
            zone = schedule.timezone or getattr(app.business, 'timezone', 'UTC')
            calendar = Calendar(schedule.expression, zone)
            with app.database.transaction() as tx:
                old = tx.connection.run(qb.select('evlet_calendar_schedules').where(name=schedule.name)).one()
                existing = tx.connection.run(qb.select('evlet_schedules', 'name').where(name=schedule.name)).one()
            if not existing:
                app.business.jobs.schedule(schedule.name, schedule.task, {}, every=60, start_at=calendar.next(int(time.time())),
                                           calendar=(schedule.expression, zone))
                continue
            if old is None:
                raise ValueError('Calendar schedule collides with an interval schedule')
            with app.database.transaction() as tx:
                if old['retired']:
                    tx.connection.run(qb.update('evlet_schedules', enabled=1).where(name=schedule.name))
                if old['retired'] or (old['expression'], old['timezone']) != (schedule.expression, zone):
                    tx.connection.run(qb.update('evlet_calendar_schedules', expression=schedule.expression, timezone=zone, retired=0)
                                      .where(name=schedule.name))
                    tx.connection.run(qb.update('evlet_schedules', next_run=calendar.next(int(time.time()))).where(name=schedule.name))
                tx.connection.run(qb.update('evlet_schedules', task=schedule.task).where(qb.eq('name', schedule.name), qb.ne('task', schedule.task)))
            continue
        if isinstance(schedule, AppSchedule):
            declared(app, schedule)
            continue
        if not isinstance(schedule, Schedule):
            raise ValueError('Register Schedule definitions')
        with app.database.transaction() as tx:
            row = tx.connection.run(qb.select('evlet_schedules', 'task', 'payload', 'interval').where(name=schedule.name)).one()
        if row:
            if (row['task'], json.loads(row['payload']), row['interval']) != (schedule.task, schedule.payload, schedule.every):
                raise ValueError(f'Schedule {schedule.name} changed; explicit schedule updates are not supported yet')
        else:
            app.business.jobs.schedule(schedule.name, schedule.task, schedule.payload, every=schedule.every)


def load_runtime(root, name, *, port=8000, development=False, public=False, serving=False):
    from .cli.project import child
    from .packages import custom_sources, resolve_packages, portable_lock_entry
    path = child(root, 'instances', name)
    config = read_instance(path)
    locked = require_consistent(path)
    if not locked['apps']:
        raise ValueError('Instance has no installed apps. Run evlet install APP --instance ' + name)
    from .framework import state
    if locked.get('evlet') != state():
        recorded = locked.get('evlet', {}).get('version', 'a release before framework versioning')
        raise ValueError(f'Evlet {state()["version"]} is installed but instance {name} was migrated with Evlet {recorded}; '
                         f'stop serving and run evlet migrate {name}')
    packages = resolve_packages(root, sorted(locked['apps']), custom=custom_sources(root, path, locked))
    if {package.name for package in packages} != set(locked['apps']):
        raise ValueError('App dependencies changed; run evlet migrate before serving')
    for package in packages:
        current = package.locked()
        expected = portable_lock_entry(package.name, locked['apps'][package.name])
        if current != expected and (not development or any(current[key] != expected[key] for key in ('version', 'source', 'commit'))):
            raise ValueError(f'{package.name} differs from apps.lock; stop serving and run evlet migrate {name}')
    if serving:
        check_identity(root, name)
    app, _ = build_instance(config, path, packages, port=port, development=development)
    if development and app.routes.primary:
        raise ValueError('Development serving requires a local instance and loopback host')
    if public and not app.routes.primary:
        raise ValueError('Configure an HTTPS domain before binding an instance beyond loopback')
    # Startup verifies schema and history; it never silently applies app migrations.
    return app

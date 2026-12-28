"""The server agent: one per server, above the projects (docs/concepts/levels.md, docs/operations/server-agent.md).

It is an Application over agent.sqlite3 (credentials and the operation log only), runs each project's endpoint as a
child process, and reaches a project only through the endpoint's control channel (/_/project/*). Projects are found
by scanning <root>/projects/*/project.json; nothing keeps a list of them that could drift.
"""

import asyncio
import logging
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil

from ..models import Model, Registry
from ..permissions import Rule
from . import operating
from .oplog import Log, Operation
from .project import atomic_json
from .supervisor import ProcessSupervisor

logger = logging.getLogger('evlet.agent')
TLS_CHECK = '/_/tls-allowed'

DEFAULT_ROOT = Path('/srv/evlet')
ROOT_ENVIRONMENT = 'EVLET_AGENT_ROOT'
SETTINGS = 'agent.json'
DATABASE = 'agent.sqlite3'
KEY = 'agent-secret.key'
SIGNING_KEY = 'agent.key'  # the agent's own Ed25519 private key, for its calls to Evlet Cloud
CONTROL = Path('control/agent.token')
PROJECTS = 'projects'
PORT = 7990
FIRST_PROJECT_PORT = 10000
PORTS_PER_PROJECT = 100
UNIT = 'evlet-agent'
MODES = ('password', 'tokens', 'keys')
ISOLATION = 'shared-user'
SIGN_IN = '/_/agent/signin'
LINK_MINUTES = 15
OWNER = operating.OWNER


# ---------- the root and agent.json ----------

def default_root():
    return Path(os.environ.get(ROOT_ENVIRONMENT) or DEFAULT_ROOT)


def check_root(root):
    """Refuse a root inside a project: the agent lives outside any project."""
    root = Path(root).absolute()
    for candidate in (root, *root.parents):
        if (candidate / 'project.json').is_file() or all((candidate / name).is_dir() for name in ('apps', 'instances')):
            raise ValueError(f'{root} is inside the project {candidate}. The agent lives outside any project: '
                             f'choose another --root, such as {DEFAULT_ROOT}')
    return root


def exists(root):
    return (Path(root) / SETTINGS).is_file()


def read_settings(root):
    """agent.json: id, created, host, port, user, auth (each mode on or off), keys, project_hosts, sources."""
    path = Path(root) / SETTINGS
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise ValueError(f'There is no agent in {root}. Set one up with: evlet agent setup --root {root}') from None
    except (OSError, ValueError):
        raise ValueError(f'{path} is not valid JSON. Fix it by hand; never remove it while projects depend on it') from None
    if not isinstance(value, dict) or not isinstance(value.get('id'), str) or type(value.get('port')) is not int \
            or value.get('host') is not None and not isinstance(value['host'], str) or not isinstance(value.get('auth'), dict):
        raise ValueError(f'{path} must hold the agent id, port, host and auth modes')
    value.setdefault('user', OWNER)
    value.setdefault('keys', [])
    value.setdefault('project_hosts', None)
    value.setdefault('sources', [])
    value.setdefault('hosting', 'standard')
    value['auth'] = {mode: bool(value['auth'].get(mode)) for mode in MODES}
    return value


def save_settings(root, value):
    atomic_json(Path(root) / SETTINGS, value)
    os.chmod(Path(root) / SETTINGS, 0o600)


def database_path(root):
    return Path(root) / DATABASE


def url(settings):
    return f'https://{settings["host"]}' if settings['host'] else f'http://127.0.0.1:{settings["port"]}'


def caddy_address(settings):
    """Caddy's admin API the agent writes to: agent.json caddy_admin, by default its Unix socket with a public host."""
    from .agent_caddy import DEFAULT_ADMIN
    from .caddy import admin_address
    return admin_address(settings, DEFAULT_ADMIN, sockets=True)


def modes_on(settings):
    return [mode for mode in MODES if settings['auth'][mode]]


# ---------- the Application ----------

class Agent(Model):
    """The permission every agent tool names: the owner (admin role) reads it. It holds no rows."""
    permissions = {'admin': Rule(('read',))}

    class Meta:
        api = 'read'


def registry():
    return Registry(Operation, Agent)


def log(root):
    return Log(database_path(root), registry)


def build(root, *, runtime=None):
    """The agent's Application over agent.sqlite3. runtime (agent_tools.Runtime) supplies the services."""
    settings = read_settings(root)
    host = settings['host']
    apis = ()
    if runtime is not None:
        from .agent_tools import endpoints
        apis = endpoints(runtime)
    # Two-step sign-in is optional on the agent: agent_status warns while it is off on a public host.
    return operating.application(database_path(root), registry(), host=host, port=settings['port'], production=bool(host),
                                 two_step=False, name='Evlet agent', apis=apis, secret_key=Path(root) / KEY)


def initialize(root):
    app = build(root)
    try:
        app.initialize()
    finally:
        app.database.close()


def control_token(root):
    """The token the shell sends to the running agent (evlet agent status). Made on first use, 0600."""
    from .channel import _write
    path = Path(root) / CONTROL
    try:
        return path.read_text(encoding='ascii').strip()
    except FileNotFoundError:
        import secrets
        value = secrets.token_urlsafe(32)
        _write(path, value + '\n')
        return value


# ---------- the owner ----------

def ensure_owner(root, user):
    """The agent's one account: the built-in Administrator, or an admin named user when another id is chosen."""
    from .. import qb
    from ..writes import shell_transaction
    if user == OWNER:
        return
    if not re.fullmatch(r'[a-z][a-z0-9._-]{1,31}', user):
        raise ValueError('The user id is 2 to 32 lowercase letters, digits and . _ -, starting with a letter')
    with shell_transaction(database_path(root)) as connection:
        found = connection.run(qb.select('evlet_users', 'id').where(username=user)).one()
        if found is None:
            connection.run(qb.insert('evlet_users', username=user, password='', role='admin'))
        connection.run(qb.update('evlet_users', allow_mcp=1).where(username=user))


def owner_id(connection, user):
    from .. import qb
    row = connection.run(qb.select('evlet_users', 'id').where(username=user)).one()
    if row is None:
        raise ValueError(f'The agent has no account named {user}')
    return row['id']


def set_password(root, password, user=None):
    from ..controls import set_password_from_shell
    settings = read_settings(root)
    set_password_from_shell(database_path(root), user or settings['user'], password)


def has_password(root, user=None):
    from .. import qb
    from ..writes import read_file
    with closing(read_file(database_path(root))) as connection:
        row = connection.run(qb.select('evlet_users', 'password').where(username=user or read_settings(root)['user'])).one()
    return row is not None and row['password'] != ''


def reset_password(root, user=None):
    """Clear the password, end every session and return a one-time sign-in link that leads to choosing a new one."""
    from .. import qb
    from ..auth import LocalAuth
    from ..controls import audit
    from ..writes import shell_transaction
    settings = read_settings(root)
    user = user or settings['user']
    with shell_transaction(database_path(root)) as connection:
        account = owner_id(connection, user)
        connection.run(qb.update('evlet_users', password='').where(id=account))
        LocalAuth.end_sessions(connection, account)
        audit(connection, 'cli', 'Users', user, 'Password reset from the server shell. Sessions ended.')
    return sign_in_link(root, user)


def password_off(root):
    settings = read_settings(root)
    if not [mode for mode in modes_on(settings) if mode != 'password']:
        raise ValueError('Password sign-in is the only mode that is on. Turn on another first: '
                         'evlet agent token create, or evlet agent keys add')
    settings['auth']['password'] = False
    save_settings(root, settings)
    end_all_sessions(root)


def sign_in_link(root, user=None):
    """A one-time link, valid for 15 minutes, that signs the owner in once (also through Caddy on a public host)."""
    from ..database import Database
    from ..devlink import issue
    settings = read_settings(root)
    database = Database(database_path(root), registry())
    try:
        token, _ = issue(database, user or settings['user'], minutes=LINK_MINUTES)
    finally:
        database.close()
    return f'{url(settings)}{SIGN_IN}?token={token}'


def sessions(root):
    """The owner's open sessions by id (a hash prefix of the token; the token itself is never shown)."""
    import hashlib
    from .. import qb
    from ..writes import connect
    with closing(connect(database_path(root), uri=True, named_rows=True)) as connection:  # sessions live in a side file
        if not connection.table_exists('evlet_sessions'):
            return []
        rows = connection.run(qb.select(qb.table('evlet_sessions', 's'), 's.token', 's.expires', 'u.username')
                              .join(qb.table('evlet_users', 'u'), qb.eq('u.id', qb.col('s.user_id')))
                              .order_by('s.expires')).all()
    return [{'id': hashlib.sha256(row['token'].encode()).hexdigest()[:12], 'user': row['username'],
             'expires': datetime.fromtimestamp(row['expires'], timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} for row in rows]


def revoke_session(root, session_id, connection=None):
    """End one session by its id from sessions(). Returns whether one was found. connection: an open write transaction."""
    import hashlib
    from contextlib import nullcontext
    from .. import qb
    from ..controls import audit
    from ..writes import shell_transaction
    with nullcontext(connection) if connection is not None else shell_transaction(database_path(root)) as connection:
        rows = connection.run(qb.select('evlet_sessions', 'token', 'user_id')).all() if connection.table_exists('evlet_sessions') else []
        found = [row for row in rows if hashlib.sha256(row['token'].encode()).hexdigest()[:12] == session_id]
        for row in found:
            connection.run(qb.delete('evlet_sessions').where(token=row['token']))
            audit(connection, 'cli', 'Users', str(row['user_id']), f'Session {session_id} ended from the server shell')
    return bool(found)


def end_all_sessions(root):
    from .. import qb
    from ..auth import LocalAuth
    from ..writes import shell_transaction
    with shell_transaction(database_path(root)) as connection:
        for row in connection.run(qb.select('evlet_users', 'id')).all():
            LocalAuth.end_sessions(connection, row['id'])


# ---------- API tokens and signing keys (server shell only) ----------

def duration(text):
    """Seconds of 90d, 12h or 30m."""
    match = re.fullmatch(r'([1-9][0-9]{0,4})([dhm])', text or '')
    if match is None:
        raise ValueError('Give the expiry as a number with d, h or m, such as 90d')
    return int(match[1]) * {'d': 86400, 'h': 3600, 'm': 60}[match[2]]


def _auth(root):
    """The agent's LocalAuth over agent.sqlite3, for the shell commands; close app.database after use."""
    app = build(root)
    app.initialize()
    return app


def create_token(root, label, expires=None):
    """An API token (an `evk_` key of the owner, docs/guides/api-keys.md), shown once. Turns tokens on."""
    import time
    settings = read_settings(root)
    if not label or len(label) > 100:
        raise ValueError('Give the token a label of 1 to 100 characters')
    app = _auth(root)
    try:
        with app.database.transaction() as tx:
            owner = owner_id(tx.connection, settings['user'])
        _, token = app.business.auth.create_key(owner, label, {'access': 'write', 'models': None},
                                                expires_at=int(time.time()) + duration(expires) if expires else None)
    finally:
        app.database.close()
    if not settings['auth']['tokens']:
        settings['auth']['tokens'] = True
        save_settings(root, settings)
    return token


def tokens(root):
    app = _auth(root)
    try:
        rows = app.business.auth.keys()
    finally:
        app.database.close()
    return [{'id': row['id'], 'label': row['name'], 'prefix': row['prefix'], 'created': row['created_at'],
             'expires': row.get('expires_at'), 'last_used': row['last_used']} for row in rows]


def revoke_token(root, token_id, connection=None):
    """Revoke a token now. connection: a write transaction already open on agent.sqlite3 (credential_revoke)."""
    from ..auth import AccessError
    if connection is not None:
        import time
        from .. import qb
        try:
            number = int(token_id)
        except ValueError:
            number = 0
        if connection.run(qb.select('evlet_api_keys', 'id').where(id=number, revoked_at=None)).one() is None:
            raise ValueError(f'No token {token_id}')
        connection.run(qb.update('evlet_api_keys', revoked_at=int(time.time())).where(id=number))
        return
    app = _auth(root)
    try:
        app.business.auth.revoke_key(int(token_id))
    except (AccessError, ValueError):
        raise ValueError(f'No token {token_id}. evlet agent token list shows them') from None
    finally:
        app.database.close()


def add_key(root, text, label=''):
    """Trust a public key for signed requests (Evlet Cloud). Turns keys on, and passes the keys to every project."""
    from .signing import key_id, public_key
    public_key(text)
    settings = read_settings(root)
    kid = key_id(text.strip())
    if any(item['id'] == kid for item in settings['keys']):
        return kid
    settings['keys'].append({'id': kid, 'label': label or 'Evlet Cloud', 'key': text.strip(),
                             'added': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')})
    settings['auth']['keys'] = True
    save_settings(root, settings)
    sync_keys(root)
    return kid


def revoke_signing_key(root, kid):
    settings = read_settings(root)
    kept = [item for item in settings['keys'] if item['id'] != kid]
    if len(kept) == len(settings['keys']):
        raise ValueError(f'No key {kid}. evlet agent keys list shows them')
    settings['keys'] = kept
    save_settings(root, settings)
    sync_keys(root)


def trusted_keys(settings):
    return [{'id': item['id'], 'key': item['key'], 'label': item['label']} for item in settings['keys']] if settings['auth']['keys'] else []


def sync_keys(root, folders=None):
    """Write the agent's trusted keys into each project's .evlet/endpoint.json, so Cloud can call a project directly."""
    from . import endpoint
    keys = trusted_keys(read_settings(root))
    for path in (project_folders(root) if folders is None else folders).values():
        if has_endpoint(path):
            current = endpoint.read_settings(path)
            if current.get('trusted_keys', []) != keys:
                endpoint.save_settings(path, {**current, 'trusted_keys': keys})


def identity(root):
    """What GET /_/agent/identity answers: the agent id, its own public key, the Evlet version and the host."""
    from ..framework import version
    from .signing import key_text, make_key
    settings = read_settings(root)
    return {'id': settings['id'], 'key': key_text(make_key(Path(root) / SIGNING_KEY)), 'version': version(), 'host': settings['host']}


def level(root):
    """The agent's settings for signed requests (signing.SignedRequests), read on every request."""
    settings = read_settings(root)
    return {'keys': {item['id']: item['key'] for item in trusted_keys(settings)}, 'audience': settings['id'],
            'secure': bool(settings['host']), 'owner': settings['user'], 'tokens': settings['auth']['tokens'],
            'password': settings['auth']['password'], 'identity': lambda: identity(root)}


# ---------- projects ----------

def project_folders(root):
    """<root>/projects/*/ that hold a project.json, by name."""
    folder = Path(root) / PROJECTS
    if not folder.is_dir():
        return {}
    return {path.name: path for path in sorted(folder.iterdir())
            if path.is_dir() and not path.is_symlink() and not path.name.startswith('.') and (path / 'project.json').is_file()}


def has_endpoint(project):
    from .oplog import exists as endpoint_exists
    return endpoint_exists(project)


def assign_ports(root, folders=None):
    """Give each project with an endpoint its port range, kept in its .evlet/endpoint.json (`ports`, `agent`).

    The endpoint listens on the first port of the range and its instances take the next ones. Returns {name: port}."""
    from . import endpoint
    settings = read_settings(root)
    folders = project_folders(root) if folders is None else folders
    ranges = {}
    for name, path in folders.items():
        if has_endpoint(path):
            ranges[name] = endpoint.read_settings(path).get('ports')
    taken = {tuple(value)[0] for value in ranges.values() if value}
    first = settings.get('first_project_port', FIRST_PROJECT_PORT)
    for name, value in sorted(ranges.items()):
        path = folders[name]
        current = endpoint.read_settings(path)
        if not value:
            start = first
            while start in taken:
                start += PORTS_PER_PROJECT
            taken.add(start)
            value = [start, start + PORTS_PER_PROJECT - 1]
        changed = current.get('ports') != list(value) or current.get('agent') != settings['id'] or current['port'] != value[0]
        if changed:
            current.update(ports=list(value), agent=settings['id'], port=value[0])
            current['instances'] = {}  # given again inside the range by instance_ports
            endpoint.save_settings(path, current)
            endpoint.instance_ports(path)
        ranges[name] = list(value)
    sync_keys(root, folders)
    sync_hosting(root, folders)
    return {name: value[0] for name, value in ranges.items()}


def sync_hosting(root, folders=None):
    """A server in shared-hosting mode (agent.json hosting: shared) puts every project in it: "hosting": "shared" in
    its project.json, so each instance refuses loopback and private addresses for the connections its admins set up
    (docs/operations/production.md#shared-hosting). A standard server leaves each project's own setting alone."""
    from .project import set_project_hosting
    if read_settings(root)['hosting'] != 'shared':
        return
    for path in (project_folders(root) if folders is None else folders).values():
        set_project_hosting(path, 'shared')


def project_hosting(path):
    from ..instances import read_project
    try:
        return (read_project(path) or {}).get('hosting', 'standard')
    except ValueError:
        return None


def project_record(path):
    from ..instances import read_project
    try:
        record = read_project(path) or {}
    except ValueError as exc:
        return {'error': str(exc)}
    return {'id': record.get('id'), 'mode': record.get('mode'), 'created': record.get('created')}


class Supervisor(ProcessSupervisor):
    """The agent's: each project's endpoint as `evlet endpoint --no-link`, in the project folder."""

    label = 'agent'

    def __init__(self, root, ports, **values):
        super().__init__(root, ports, **values)
        self.folders = project_folders(root)

    def start_all(self, names=None):
        """Start every project's endpoint but those project_stop left stopped."""
        from . import endpoint
        if names is None:
            names = [name for name in self.children if not endpoint.read_settings(self.folder(name)).get('stopped')]
        super().start_all(names)

    def folder(self, name):
        if name not in self.folders:
            self.folders = project_folders(self.root)
        return self.folders[name]

    def command(self, child):
        return [self.python, '-P', '-m', 'evlet', '--project', str(self.folder(child.name)), 'endpoint', '--no-link']

    def directory(self, child):
        return self.folder(child.name)

    def shown(self, command):
        return command[3:]

    def environment(self, child):
        environment = super().environment(child)
        environment.pop('EVLET_DELEGATED_PROJECT', None)
        if read_settings(self.root)['hosting'] == 'shared':
            environment['EVLET_SHARED_HOSTING'] = '1'  # the endpoint's instances inherit it
        # One archive root per server: a project's instance_archive goes where the agent's archives_list looks.
        from . import archives
        environment[archives.ENVIRONMENT] = str(archives.root(self.root))
        return environment

    def missing(self, name):
        return f'The agent runs no project named {name}'


def project_call(path, method, route, body=None, *, port=None, timeout=10.0):
    """One call to a project's endpoint on its control channel (/_/project/<route>), on loopback with its token."""
    import urllib.error
    import urllib.request
    from . import endpoint
    from .channel import ChannelError
    port = port or endpoint.read_settings(path)['port']
    request = urllib.request.Request(f'http://127.0.0.1:{port}/_/project/{route}', method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={'Authorization': 'Bearer ' + endpoint.control_token(path),
                                              'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return json.loads(response.read() or b'null')
    except urllib.error.HTTPError as error:
        try:
            data = json.loads(error.read() or b'{}')
        except ValueError:
            data = {}
        raise ChannelError(error.code, f'{path.name}: {data.get("error") or "HTTP " + str(error.code)}') from None
    except (urllib.error.URLError, OSError) as error:
        raise ChannelError(503, f'{path.name} does not answer on port {port} ({getattr(error, "reason", error)})') from None


# ---------- creating and running projects ----------

NAME = re.compile(r'[a-z][a-z0-9_-]{0,47}')


def check_source(settings, url):
    """A Git URL is allowed only under one of the sources in agent.json."""
    if not any(url.startswith(prefix) for prefix in settings.get('sources', [])):
        raise ValueError(f'{url} is not under the sources this server allows (sources in agent.json): '
                         + (', '.join(settings.get('sources', [])) or 'none yet'))


def endpoint_host(settings, project_id, name):
    template = settings.get('project_hosts')
    return template.replace('{id}', project_id.lower()).replace('{name}', name) if template else None


def evlet_command(root, *arguments, out=print, timeout=1800):
    """Run an evlet command for the project at root in a child process (it continues in the project's .venv), printing
    its output through out. App code never runs in the agent's own process."""
    import subprocess
    import sys
    command = [sys.executable, '-P', '-m', 'evlet', '--project', str(root), *arguments]
    out('$ evlet ' + ' '.join(arguments))
    result = subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                            env={key: value for key, value in os.environ.items() if key != 'EVLET_DELEGATED_PROJECT'})
    for line in (result.stdout + result.stderr).splitlines():
        out('  ' + line)
    if result.returncode:
        raise ValueError(f'evlet {arguments[0]} failed (exit {result.returncode})')
    return result.stdout


def create_project(root, name, *, source='blank', apps=(), instance='', out=print):
    """evlet setup under <root>/projects/NAME with its endpoint on, the apps fetched from allowed Git sources and
    installed in a first instance. Returns (path, project id)."""
    from ..instances import read_project
    from . import endpoint
    from .project import atomic_json
    from .setup import setup as make
    from .site import fetched_from
    settings = read_settings(root)
    if not NAME.fullmatch(name or ''):
        raise ValueError('A project name is 1 to 48 lowercase letters, digits, _ and -, starting with a letter')
    path = Path(root) / PROJECTS / name
    if path.exists():
        raise ValueError(f'There is already a project named {name}')
    urls = list(apps)
    if source.startswith('template:'):
        raise ValueError('Project templates are not available yet; use blank or a Git URL from the allowed sources')
    if source != 'blank':
        urls.insert(0, source)
    for url in urls:
        check_source(settings, url)
    if instance and not NAME.fullmatch(instance):
        raise ValueError('An instance name is 1 to 48 lowercase letters, digits, _ and -, starting with a letter')
    out(f'Creating project {name} in {path}')
    make(path)
    record = read_project(path)
    extra = {**({'sources': list(settings['sources'])} if settings.get('sources') else {}),
             **({'hosting': 'shared'} if settings['hosting'] == 'shared' else {})}
    if extra:
        atomic_json(path / 'project.json', {**record, **extra})
    host = endpoint_host(settings, record['id'], name)
    endpoint.create(path, host=host)
    out(f'Endpoint made: {host or "development"}')
    names = []
    for url in urls:
        evlet_command(path, 'app', '--get', url, '--trust', out=out)
        names.append(fetched_from(path, url))
    if instance:
        evlet_command(path, 'instance', instance, out=out)
        for app in names:
            evlet_command(path, 'install', app, '--instance', instance, '--trust', '--no-host', out=out)
    assign_ports(root)
    return path, record['id']


def set_stopped(path, stopped):
    from . import endpoint
    current = endpoint.read_settings(path)
    current.pop('stopped', None)
    endpoint.save_settings(path, {**current, **({'stopped': True} if stopped else {})})


def evlet_versions(root):
    """The agent's Evlet, the newest this minor allows, and each project's Evlet."""
    from ..framework import version
    from .setup import environment_version
    return {'agent': version(), 'available': newest_allowed(version()),
            'projects': {name: environment_version(path) for name, path in project_folders(root).items()}}


def newest_allowed(current):
    """The newest Evlet the agent may upgrade to within its minor, from the package index; None when unknown."""
    import subprocess
    import sys
    from .upgrade import allowed
    requirement = allowed(current)
    result = subprocess.run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--dry-run', '--quiet',
                             '--report', '-', requirement], capture_output=True, text=True, timeout=120)
    try:
        installs = json.loads(result.stdout)['install']
    except (ValueError, KeyError, TypeError):
        return None
    found = [item['metadata']['version'] for item in installs if item['metadata']['name'].lower() == 'evlet']
    return found[0] if found else current


def upgrade_agent(to=None, *, plan=False, out=print, run=None):
    """Upgrade Evlet in the agent's own environment (projects upgrade through their own evlet_upgrade). Returns the
    version installed, or the one planned."""
    import subprocess
    import sys
    from ..framework import version
    from .upgrade import allowed
    current = version()
    if (Path(__file__).resolve().parents[2] / 'pyproject.toml').is_file():
        raise ValueError('The agent runs Evlet from a source checkout; update it with git instead')
    target = to or newest_allowed(current)
    if target is None:
        raise ValueError('The package index does not answer; try again later')
    requirement = allowed(current, target)
    out(f'The agent runs Evlet {current}; {requirement} gives {target}. Projects keep their own Evlet.')
    if plan or target == current:
        out('Nothing to change.' if target == current else 'Plan only: nothing was installed.')
        return target
    run = run or subprocess.run
    result = run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', requirement], capture_output=True, text=True)
    for line in ((result.stdout or '') + (result.stderr or '')).splitlines()[-20:]:
        out('  ' + line)
    if result.returncode:
        raise ValueError('pip could not install it; the agent keeps Evlet ' + current)
    out(f'Installed Evlet {target}. The agent restarts on it now.')
    return target


# ---------- the served application ----------

class Server:
    """ASGI: the one-time sign-in link, the shell's control routes, everything else by the Application.

    The supervisor starts after the Application and stops before it."""

    def __init__(self, app, runtime):
        self.app, self.runtime = app, runtime

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'lifespan':
            await operating.lifespan_around(self.app, scope, receive, send, started=self.runtime.started,
                                            stopping=self.runtime.stopping)
            return
        if scope['type'] == 'http' and scope['path'] == SIGN_IN:
            await self.sign_in(scope, send)
            return
        if scope['type'] == 'http' and scope['path'].startswith('/_/agent/control/'):
            await self.control(scope, receive, send)
            return
        if scope['type'] == 'http' and scope['path'] == '/_/agent/project/caddy':
            await self.project_caddy(scope, receive, send)
            return
        if scope['type'] == 'http' and scope['path'] == TLS_CHECK:
            await self.tls_allowed(scope, send)
            return
        await self.app(scope, receive, send)

    async def tls_allowed(self, scope, send):
        """Caddy's one on-demand TLS ask for the server: loopback only (docs/operations/server-agent.md#caddy)."""
        import ipaddress
        from urllib.parse import parse_qs
        try:
            loopback = ipaddress.ip_address(self.app.business.auth.client_address(scope)).is_loopback
            domain = parse_qs(scope.get('query_string', b'').decode('ascii'), max_num_fields=1).get('domain', [''])[0].lower()
        except (ValueError, UnicodeError):
            loopback, domain = False, ''
        caddy = self.runtime.caddy
        ok = scope['method'] == 'GET' and loopback and caddy is not None and await asyncio.to_thread(caddy.allowed, domain)
        await operating.send_json(send, 200 if ok else 404, {'allowed': domain} if ok else {'error': 'Not served here'})

    async def project_caddy(self, scope, receive, send):
        """A project endpoint's Caddy objects: POST {project, route, policy} pushes them after the agent's checks; GET
        ?project=NAME says whether Caddy holds them. Loopback, no proxy, and that project's control token; 404 otherwise."""
        from urllib.parse import parse_qs
        from . import endpoint
        from .agent_caddy import Refused
        from .caddy import AdminError
        data = await operating.read_body(scope, receive, limit=1_000_000)
        status, result = 404, {'error': 'Route not found'}
        try:
            if scope['method'] == 'POST':
                body = json.loads(data or b'{}')
                name = str(body.get('project', ''))
            else:
                name = parse_qs(scope.get('query_string', b'').decode('ascii', 'replace')).get('project', [''])[0]
                body = None
        except ValueError:
            name, body = '', None
        path = project_folders(self.runtime.root).get(name)
        caddy = self.runtime.caddy
        allowed = scope['method'] in ('GET', 'POST') and path is not None and operating.from_loopback(scope) \
            and (path / endpoint.CONTROL).is_file() and operating.token_matches(scope, endpoint.control_token(path))
        if allowed and caddy is None:
            status, result = 409, {'error': 'The agent pushes nothing to Caddy: caddy_admin is off in agent.json'}
        elif allowed:
            try:
                if body is None:
                    status, result = 200, {'holds': await asyncio.to_thread(caddy.holds, name)}
                else:
                    await asyncio.to_thread(caddy.accept, name, body.get('route'), body.get('policy'))
                    status, result = 200, {'pushed': True}
            except Refused as exc:
                logger.warning('Refused the Caddy routes of project %s: %s', name, exc)
                status, result = 409, {'error': str(exc)}
            except AdminError as exc:
                status, result = 502, {'error': str(exc)}
        await operating.send_json(send, status, result)

    async def sign_in(self, scope, send):
        """GET /_/agent/signin?token=...: a link from evlet agent link or password reset, used once. Through Caddy on a
        public host too: the token comes from someone with the server shell."""
        from ..devlink import sign_in
        if not self.runtime.settings()['auth']['password']:
            status, body, headers = 404, b'Not found', []
        else:
            status, body, headers = await asyncio.to_thread(sign_in, self.app.business, scope, local_only=False)
        response = [(b'content-type', b'text/plain; charset=utf-8'), (b'cache-control', b'no-store'), (b'referrer-policy', b'no-referrer'),
                    (b'x-content-type-options', b'nosniff'), (b'content-length', str(len(body)).encode()), *headers]
        await send({'type': 'http.response.start', 'status': status, 'headers': response})
        await send({'type': 'http.response.body', 'body': body})

    async def control(self, scope, receive, send):
        """GET /_/agent/control/status and GET /_/agent/control/operation?id=N for the shell: loopback, no proxy, the
        control token; 404 otherwise."""
        from urllib.parse import parse_qs
        route = (scope['method'], scope['path'])
        allowed = operating.from_loopback(scope) and operating.token_matches(scope, control_token(self.runtime.root)) \
            and route in (('GET', '/_/agent/control/status'), ('GET', '/_/agent/control/operation'))
        await operating.read_body(scope, receive)
        status, result = 404, {'error': 'Route not found'}
        if allowed:
            try:
                if route[1].endswith('/status'):
                    status, result = 200, await asyncio.to_thread(self.runtime.call, 'agent_status', {})
                else:
                    query = parse_qs(scope.get('query_string', b'').decode('ascii', 'replace'))
                    found = self.runtime.live(self.runtime.log.operation(int(query.get('id', ['0'])[0])))
                    status, result = (200, found) if found else (404, {'error': 'No such operation'})
            except Exception as exc:
                status, result = 422, {'error': operating.refusal(exc)}
        await operating.send_json(send, status, result)


def application(root, *, link=True):
    """The ASGI application `evlet agent` serves, with its runtime."""
    from .agent_tools import Runtime
    root = Path(root)
    settings = read_settings(root)
    runtime = Runtime(root, Supervisor(root, assign_ports(root)))
    address = caddy_address(settings)
    if address is not None:
        from .agent_caddy import AgentCaddy
        runtime.caddy = AgentCaddy(root, address, runtime)
    app = build(root, runtime=runtime)
    runtime.app = app
    from .signing import SignedRequests
    served = SignedRequests(Server(app, runtime), lambda: level(root), lambda: app.business)
    if not settings['host'] and settings['auth']['password']:
        from ..devlink import DevSignIn
        served = DevSignIn(served, announce=link, user=settings['user'])
    return served, runtime


def serve(root, *, link=True):
    """evlet agent: serve the agent on 127.0.0.1 and run the projects' endpoints."""
    from .serve import run_server
    settings = read_settings(root)
    served, runtime = application(root, link=link)
    print(f'Evlet agent {settings["id"]}: {url(settings)}' +
          ('' if settings['host'] is None else f' (it listens on 127.0.0.1:{settings["port"]})'), flush=True)
    for name, child in sorted(runtime.supervisor.children.items()):
        print(f'  project {name}: endpoint on http://127.0.0.1:{child.port}', flush=True)
    run_server(served, host='127.0.0.1', port=settings['port'], lifespan='on', proxy_headers=False)


def ask_running(root, path):
    """GET a control route of the running agent, or None when it does not answer."""
    import urllib.error
    import urllib.request
    settings = read_settings(root)
    request = urllib.request.Request(f'http://127.0.0.1:{settings["port"]}{path}',
                                     headers={'Authorization': 'Bearer ' + control_token(root)})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise ValueError(json.loads(error.read() or b'{}').get('error') or f'The agent answered {error.code}') from None
    except (urllib.error.URLError, OSError):
        return None


# ---------- status ----------

def machine():
    """Disk, memory and load of the server."""
    result = {'load': None, 'memory': None}
    try:
        result['load'] = [round(value, 2) for value in os.getloadavg()]
    except OSError:
        pass
    try:
        pages, size = os.sysconf('SC_PHYS_PAGES'), os.sysconf('SC_PAGE_SIZE')
        result['memory'] = {'total': pages * size}
        try:
            result['memory']['available'] = os.sysconf('SC_AVPHYS_PAGES') * size
        except (ValueError, OSError):
            pass
    except (ValueError, OSError, AttributeError):
        pass
    return result


def status(root, supervisor=None, *, caddy=None):
    """The agent at a glance: what agent_status answers, and evlet agent status prints when the agent is not running."""
    from ..framework import version
    from . import endpoint
    root = Path(root)
    settings = read_settings(root)
    usage = shutil.disk_usage(root)
    projects = []
    for name, path in project_folders(root).items():
        item = {'name': name, **project_record(path), 'endpoint': None, 'host': None, 'state': 'no endpoint', 'health': False,
                'port': None, 'restarts': 0, 'hosting': project_hosting(path), 'isolation': ISOLATION}
        if has_endpoint(path):
            try:
                found = endpoint.read_settings(path)
            except ValueError as exc:
                item['error'] = str(exc)
            else:
                item.update(host=found['host'], port=found['port'], endpoint=endpoint.url(path), ports=found.get('ports'))
                child = supervisor.children.get(name) if supervisor is not None else None
                item['state'] = child.state if child is not None else 'not supervised'
                if child is not None:
                    from .restart import health
                    item['restarts'] = child.restarts
                    item['health'] = child.state == 'running' and health(child.port, None)
        projects.append(item)
    warnings = []
    two_step = operating.two_step_ready(database_path(root)) if database_path(root).is_file() else False
    if settings['host'] and settings['auth']['password'] and not two_step:
        warnings.append('Two-step sign-in is off for the agent owner on a public host. Sign in, open Settings and turn it on.')
    warnings.append('Isolation is shared-user: every project runs as the same Unix user and can read the others\' files. '
                    'Do not put two customers\' own code on one server.')
    from .archives import root as archive_root, size_of
    archives = archive_root(root)
    return {'id': settings['id'], 'host': settings['host'], 'url': url(settings), 'mcp': url(settings) + '/_/mcp',
            'hosting': settings['hosting'], 'archives': {'path': str(archives), 'size': size_of(archives) if archives.is_dir() else 0},
            'auth': modes_on(settings), 'user': settings['user'], 'two_step': two_step, 'version': version(),
            'isolation': ISOLATION, 'disk': {'total': usage.total, 'free': usage.free}, **machine(),
            'caddy': caddy, 'projects': projects, 'warnings': warnings}


# ---------- setup on a server: the one unit and the Caddy site ----------

def service_files(root, account, settings):
    import sys
    root = Path(root)
    if not re.fullmatch(r'[A-Za-z0-9._/@+-]+', str(root)) or not re.fullmatch(r'[a-z_][a-z0-9_-]*', account):
        raise ValueError('The root path and user may only use letters, digits and . _ / @ + -; choose another')
    unit = f'''[Unit]
Description=Evlet agent {settings["id"]}
After=network.target

[Service]
User={account}
WorkingDirectory={root}
ExecStart={sys.executable} -P -m evlet agent --root {root}
Restart=on-failure
UMask=0077
EnvironmentFile=-/etc/evlet/agent.env
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ReadWritePaths={root}

[Install]
WantedBy=multi-user.target
'''
    site = f'''{settings["host"]} {{
\tencode zstd gzip
\treverse_proxy 127.0.0.1:{settings["port"]}
}}
'''
    return unit, site


def global_options(root):
    """Caddy's global options under the agent: the admin API on its socket, the one TLS ask at the agent, strict SNI."""
    from .agent_caddy import global_options as options
    return options(read_settings(root))


TMPFILES = '/etc/tmpfiles.d/evlet-agent.conf'


def install_steps(root, unit, site, account):
    """The privileged steps for a server, in the format of evlet.cli.site.run_privileged."""
    from . import site as sites
    from .agent_caddy import socket_folder
    deploy = Path(root) / 'deploy'
    unit_target = Path(sites.SYSTEMD_DIR) / f'{UNIT}.service'
    site_target = Path(sites.CADDY_DIR) / f'{UNIT}.caddy'
    options_target, options = Path(sites.CADDY_DIR) / sites.GLOBAL_FILE, global_options(root)
    return [
        ('install', str(deploy / 'evlet-agent.tmpfiles'), TMPFILES, socket_folder(account)),
        ['sudo', 'systemd-tmpfiles', '--create', TMPFILES],
        ('install', str(deploy / f'{UNIT}.service'), str(unit_target), unit),
        ('install', str(deploy / f'{UNIT}.caddy'), str(site_target), site),
        ('install', str(deploy / sites.GLOBAL_FILE), str(options_target), options),
        ('import', str(site_target)),
        ('import-first', str(options_target), options),
        ['sudo', 'systemctl', 'daemon-reload'],
        ['sudo', 'systemctl', 'enable', '--now', UNIT],
        ['sudo', 'systemctl', 'restart', 'caddy'],
    ]


def remove_steps(root):
    from . import site as sites
    return [
        ['sudo', 'systemctl', 'disable', '--now', UNIT],
        ['sudo', 'rm', '-f', str(Path(sites.SYSTEMD_DIR) / f'{UNIT}.service'), str(Path(sites.CADDY_DIR) / f'{UNIT}.caddy'), TMPFILES],
        ['sudo', 'systemctl', 'daemon-reload'],
        ['sudo', 'systemctl', 'reload', 'caddy'],
    ]


def write_service_files(root, account, settings):
    from . import proxy, site as sites
    unit, site = service_files(root, account, settings)
    deploy = Path(root) / 'deploy'
    deploy.mkdir(mode=0o755, exist_ok=True)
    proxy.write(deploy / f'{UNIT}.service', unit)
    proxy.write(deploy / f'{UNIT}.caddy', site)
    proxy.write(deploy / sites.GLOBAL_FILE, global_options(root))
    from .agent_caddy import socket_folder
    proxy.write(deploy / 'evlet-agent.tmpfiles', socket_folder(account))
    return unit, site


def setup(root, *, host=None, port=None, user=None, project_hosts=None, password=None, ask_password=None,
          apply=False, account=None, run=None, out=print, pub_key=None, hosting=None):
    """evlet agent setup: the root, agent.json, agent.sqlite3 and, with a host, the unit and Caddy site. Safe to run
    again: what exists is kept, and given options are updated.

    ask_password() is called for a password when password sign-in is on and the owner has none on a public host."""
    from ..identity import new_id
    root = check_root(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    (root / PROJECTS).mkdir(mode=0o700, exist_ok=True)
    made = not exists(root)
    if made:
        settings = {'id': str(new_id()), 'created': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'host': None,
                    'port': PORT, 'user': user or OWNER, 'auth': {'password': pub_key is None, 'tokens': False, 'keys': False},
                    'keys': [], 'project_hosts': None, 'sources': [], 'hosting': 'standard'}
    else:
        settings = read_settings(root)
    if host is not None:
        settings['host'] = host.lower() or None
    if port is not None:
        settings['port'] = port
    if user is not None:
        settings['user'] = user
    if project_hosts is not None:
        if project_hosts and '{id}' not in project_hosts and '{name}' not in project_hosts:
            raise ValueError('--project-hosts needs {id} or {name}, such as {id}.p.example.com')
        settings['project_hosts'] = project_hosts or None
    if hosting is not None:
        if hosting not in ('standard', 'shared'):
            raise ValueError('--hosting is standard or shared')
        settings['hosting'] = hosting
    if pub_key is not None:
        from .signing import key_id, public_key
        public_key(pub_key)
        if not any(item['key'] == pub_key.strip() for item in settings['keys']):
            settings['keys'].append({'id': key_id(pub_key.strip()), 'label': 'Evlet Cloud', 'key': pub_key.strip(),
                                     'added': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')})
        settings['auth']['keys'] = True
    if not modes_on(settings):
        raise ValueError('Turn on at least one way to sign in: password, tokens or keys')
    save_settings(root, settings)
    from .signing import make_key
    make_key(root / SIGNING_KEY)
    initialize(root)
    ensure_owner(root, settings['user'])
    operating.allow_assistants(database_path(root))
    control_token(root)
    out(f'Agent {settings["id"]} in {root}' + (' (made now)' if made else ' (kept)'))
    if password is None and settings['auth']['password'] and settings['host'] and not has_password(root) and ask_password:
        password = ask_password()
    if password:
        set_password(root, password)
        out(f'Password set for {settings["user"]}.')
    if not settings['host']:
        out(f'Development: start it with evlet agent --root {root}; it prints a one-time sign-in link.')
        return settings
    import getpass
    account = account or getpass.getuser()
    unit, site = write_service_files(root, account, settings)
    steps = install_steps(root, unit, site, account)
    from .site import describe, run_privileged
    if not apply:
        out('Run these steps on the server (or run evlet agent setup again with --apply):')
        for step in steps:
            out('  ' + describe(step))
        return settings
    run_privileged(steps, run=run, out=out)
    out(f'The agent answers on {url(settings)}')
    return settings


def remove(root, *, apply=False, stop_projects=False, run=None, out=print):
    """evlet agent remove: stop the agent, uninstall its unit and Caddy site, and move agent.json, agent.sqlite3 and
    its keys into <root>/evlet-archives/. Projects are not touched."""
    root = check_root(root)
    settings = read_settings(root)
    answer = ask_running(root, '/_/agent/control/status')
    running = [item['name'] for item in (answer or {}).get('projects', []) if item.get('state') == 'running']
    if running and not stop_projects:
        raise ValueError('These projects run under the agent: ' + ', '.join(running) +
                         '. Stop them first, or give --stop-projects; removing the agent stops them')
    from .site import describe, run_privileged
    steps = remove_steps(root) if settings['host'] else []
    if steps and not apply:
        out('Run these steps on the server first (or run evlet agent remove again with --apply):')
        for step in steps:
            out('  ' + describe(step))
        return None
    if steps:
        run_privileged(steps, run=run, out=out)
    elif answer is not None:
        raise ValueError('The agent is running. Stop it first (Ctrl+C where evlet agent runs), then remove it')
    target = Path(root) / 'evlet-archives' / f'agent-{settings["id"][-6:].lower()}'
    number = 1
    while target.exists():
        number += 1
        target = target.with_name(f'agent-{settings["id"][-6:].lower()}-{number}')
    target.mkdir(mode=0o700, parents=True)
    # agent.sqlite3 with its side files (agent-sessions.sqlite3 and the others, and their -wal and -shm).
    names = [path.name for path in Path(root).glob('agent*.sqlite3*')] + [SETTINGS, KEY, 'agent.key', 'control', 'deploy']
    for name in names:
        source = Path(root) / name
        if source.exists():
            os.replace(source, target / name)
    atomic_json(target / 'archive.json', {'kind': 'agent', 'id': settings['id'], 'host': settings['host'], 'path': str(root),
                                          'archived': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'by': 'cli'})
    out(f'The agent is removed; its settings and database are kept in {target}.')
    for name, path in project_folders(root).items():
        if has_endpoint(path):
            out(f'  To run {name} on its own: cd {path} && evlet setup --endpoint --endpoint-host HOSTNAME --apply')
    return target

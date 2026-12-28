"""The project endpoint: an Application over project.db that runs the project's instances.

project.db holds credentials and logs only. See docs/operations/project-endpoint.md.
"""

import asyncio
import json
from pathlib import Path
import re

from . import operating
from .oplog import database_path, exists, registry
from .project import atomic_json

SETTINGS = Path('.evlet/endpoint.json')
KEY = Path('.evlet/project-secret.key')
DEV_PORT = 7999
FIRST_INSTANCE_PORT = 8000
UNIT = 'evlet-project'
OWNER = operating.OWNER  # The owner is the framework's built-in Administrator of project.db.


# ---------- settings: .evlet/endpoint.json ----------

def read_settings(root):
    """{'port', 'host', 'instances': {name: port}, 'never_ask': [tool names]}; host is None in development.

    never_ask is edited on the server only; project_tools.ALWAYS_ASK ignores it in production."""
    path = Path(root) / SETTINGS
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'port': DEV_PORT, 'host': None, 'instances': {}, 'never_ask': []}
    except (OSError, ValueError):
        raise ValueError(f'{path} is not valid JSON. Fix it, or remove it and run evlet setup --endpoint again') from None
    if not isinstance(value, dict) or type(value.get('port')) is not int or not isinstance(value.get('instances', {}), dict) \
            or value.get('host') is not None and not isinstance(value['host'], str):
        raise ValueError(f'{path} must hold {{"port": a number, "host": a hostname or null, "instances": {{name: port}}}}')
    never = value.get('never_ask', [])
    if not isinstance(never, list) or not all(isinstance(item, str) for item in never):
        raise ValueError(f'{path}: never_ask must be a list of tool names')
    settings = {'port': value['port'], 'host': value.get('host'), 'instances': dict(value.get('instances', {})), 'never_ask': never}
    protected = value.get('protected_sources', [])
    if not isinstance(protected, list) or not all(isinstance(item, str) and item for item in protected):
        raise ValueError(f'{path}: protected_sources must be a list of source prefixes')
    if protected:
        settings['protected_sources'] = protected  # apps from these sources are never exported (evlet/cli/export.py)
    if 'caddy_admin' in value:
        settings['caddy_admin'] = value['caddy_admin']  # docs/operations/project-endpoint.md#caddy; checked by caddy.admin_address
    ports = value.get('ports')
    if ports is not None:
        # Under a server agent: the port range it gave this project (docs/operations/server-agent.md#projects)
        if not (isinstance(ports, list) and len(ports) == 2 and all(type(item) is int for item in ports) and ports[0] < ports[1]):
            raise ValueError(f'{path}: ports must be [first, last], the range the agent gave this project')
        settings['ports'] = ports
    if value.get('agent') is not None:
        settings['agent'] = str(value['agent'])
    if value.get('stopped') is True:
        settings['stopped'] = True  # Under an agent: project_stop keeps the endpoint stopped, also across agent restarts.
    keys = value.get('trusted_keys')
    if keys is not None:
        # Written by the server agent: the public keys whose signed requests this endpoint accepts (aud = project id).
        if not isinstance(keys, list) or not all(isinstance(item, dict) and isinstance(item.get('id'), str)
                                                 and isinstance(item.get('key'), str) for item in keys):
            raise ValueError(f'{path}: trusted_keys must be a list of {{"id", "key", "label"}}')
        settings['trusted_keys'] = keys
    return settings


def save_settings(root, value):
    (Path(root) / '.evlet').mkdir(exist_ok=True)
    atomic_json(Path(root) / SETTINGS, value)


def instance_names(root):
    folder = Path(root) / 'instances'
    return sorted(path.name for path in folder.iterdir() if path.is_dir() and not path.name.startswith('.')
                  and (path / 'config.py').is_file()) if folder.is_dir() else []


def instance_ports(root):
    """The port of each instance, kept in endpoint.json: its systemd unit's port, else the next free one from 8000.

    Under an agent the ports come from the project's range: the endpoint has the first, the instances the next ones."""
    from .restart import unit_options
    settings = read_settings(root)
    ports = {name: port for name, port in settings['instances'].items() if name in instance_names(root)}
    changed = ports != settings['instances']
    span = settings.get('ports')
    if span:
        ports = {name: port for name, port in ports.items() if span[0] < port <= span[1]}
        changed = ports != settings['instances']
    for name in instance_names(root):
        if name in ports:
            continue
        port = None
        try:
            options = unit_options((Path(root) / 'deploy' / f'evlet-{name}.service').read_text(encoding='utf-8'))
            port = options[2] if options else None
        except (OSError, UnicodeError):
            pass
        taken = {*ports.values(), settings['port']}
        if span or port is None or port in taken:
            port = span[0] + 1 if span else FIRST_INSTANCE_PORT
            while port in taken:
                port += 1
            if span and port > span[1]:
                raise ValueError(f'The project has no free port left in {span[0]}-{span[1]}, the range its agent gave it')
        ports[name], changed = port, True
    if changed:
        save_settings(root, {**settings, 'instances': ports})
    return ports


def url(root):
    settings = read_settings(root)
    return f'https://{settings["host"]}' if settings['host'] else f'http://127.0.0.1:{settings["port"]}'


def running(root):
    """Whether the endpoint answers /health on its port."""
    from .restart import health
    settings = read_settings(root)
    return health(settings['port'], settings['host'])


def describe(root):
    """The Endpoint line of evlet project."""
    if not exists(root):
        return 'none'
    return url(root) + (' (running)' if running(root) else ' (not running; start it with evlet endpoint)')


def two_step_ready(root):
    """Whether the owner has two-step sign-in set up in project.db."""
    return exists(root) and operating.two_step_ready(database_path(root))


def only_signed_requests(root):
    """Whether nobody can sign in to the endpoint: its owner has no password, and it trusts the server agent's keys."""
    return bool(read_settings(root).get('trusted_keys')) and not owner_has_password(root)


# ---------- the Application ----------

def mode(root):
    from ..instances import read_project
    record = read_project(root)
    return record['mode'] if record else 'development'


def build(root, *, runtime=None):
    """The endpoint Application over project.db. runtime (project_tools.Runtime) supplies the services; without it
    the Application has none (setup uses it to create project.db)."""
    settings = read_settings(root)
    production = mode(root) == 'production'
    if production and not settings['host']:
        raise ValueError('This project is in production mode, so its endpoint needs a public host: '
                         'evlet setup --endpoint --endpoint-host project.example.com')
    from .project_tools import endpoints
    return operating.application(database_path(root), registry(), host=settings['host'], port=settings['port'],
                                 production=production, name='Project ' + Path(root).name,
                                 apis=endpoints(runtime) if runtime is not None else (), secret_key=Path(root) / KEY)


def create(root, *, host=None, port=None):
    """Make project.db and endpoint.json; keep both when they exist. Returns whether project.db was made now."""
    root = Path(root)
    settings = read_settings(root)
    settings['host'] = host if host is not None else settings['host']
    settings['port'] = port or settings['port']
    save_settings(root, settings)
    made = not exists(root)
    app = build(root)
    try:
        app.initialize()
    finally:
        app.database.close()
    if made:
        allow_assistants(root)
    instance_ports(root)
    return made


def allow_assistants(root):
    """Let the owner connect MCP clients and call changing tools (each still waits for approval)."""
    operating.allow_assistants(database_path(root))


def set_owner_password(root, password):
    from ..controls import set_password_from_shell
    return set_password_from_shell(database_path(root), OWNER, password)


def owner_has_password(root):
    return operating.owner_has_password(database_path(root))


# ---------- the portal and the supervisor around the Application ----------

PORTAL = Path(__file__).resolve().parent.parent / 'ui' / 'static' / 'project.html'
# The desk's policy (evlet/ui/serving.py): the UI framework positions its layers with inline styles.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")


CUSTOM_APPS_BODY = 1024 * 1024
CONTROL = Path('.evlet/control/endpoint.token')
DOWNLOAD = '/_/project/download/'  # project_tools.DOWNLOAD
CONTROL_PATHS = {('POST', '/_/project/restart'): 'instance_restart', ('POST', '/_/project/upgrade'): 'evlet_upgrade'}
# Reads for the shell and the server agent: GET /_/project/<route> answers the tool.
CONTROL_READS = {('GET', '/_/project/status'): 'project_status'}


def control_token(root):
    """The token evlet restart and evlet upgrade send to the running endpoint. Made on first use, mode 0600."""
    from .channel import _write
    path = Path(root) / CONTROL
    try:
        return path.read_text(encoding='ascii').strip()
    except FileNotFoundError:
        import secrets
        value = secrets.token_urlsafe(32)
        _write(path, value + '\n')
        return value


class Endpoint:
    """ASGI: the portal at /, the TLS ask, the shell's control routes, everything else by the Application.

    The supervisor starts after the Application and stops before it."""

    def __init__(self, app, supervisor, caddy=None, host=None, runtime=None):
        from ..app import TLS_CHECK
        self.app, self.supervisor, self.caddy, self.host, self.tls_check = app, supervisor, caddy, host, TLS_CHECK
        self.runtime = runtime
        from ..app_tools import ROUTE
        self.custom_apps_route = ROUTE

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'lifespan':
            await operating.lifespan_around(self.app, scope, receive, send, started=self.started, stopping=self.stopping)
            return
        if scope['type'] == 'http' and scope['path'] == self.tls_check:
            await self.tls_allowed(scope, send)
            return
        if scope['type'] == 'http' and scope['method'] in ('GET', 'HEAD') and scope['path'] in ('/', '/index.html'):
            await self.portal(scope, send)
            return
        if scope['type'] == 'http' and scope['method'] in ('GET', 'HEAD') and scope['path'].startswith(DOWNLOAD) and self.runtime:
            await self.download(scope, send)
            return
        if scope['type'] == 'http' and scope['path'] == self.custom_apps_route:
            await self.custom_apps(scope, receive, send)
            return
        if scope['type'] == 'http' and scope['path'].startswith('/_/project/'):
            await self.control(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def started(self):
        # Instances with a database; an empty one is started with instance_start once an app is installed.
        root = self.supervisor.root
        self.supervisor.start_all([name for name in self.supervisor.children
                                   if (root / 'instances' / name / 'data/database.sqlite3').is_file()])
        if self.caddy is not None:
            self.caddy.start()

    def stopping(self):
        if self.caddy is not None:
            self.caddy.stop()
        self.supervisor.stop_all()

    async def control(self, scope, receive, send):
        """POST /_/project/restart, POST /_/project/upgrade, GET /_/project/status, GET /_/project/operation?id=N.

        Loopback only, not through a proxy, with the control token; 404 otherwise."""
        from urllib.parse import parse_qs
        route = (scope['method'], scope['path'])
        allowed = self.runtime is not None and operating.from_loopback(scope) \
            and operating.token_matches(scope, control_token(self.supervisor.root)) \
            and (route in CONTROL_PATHS or route in CONTROL_READS or route == ('GET', '/_/project/operation'))
        data = await operating.read_body(scope, receive)
        status, result = 404, {'error': 'Route not found'}
        if allowed:
            try:
                if route in CONTROL_PATHS:
                    body = json.loads(data or b'{}')
                    arguments = {'instance': str(body.get('instance', ''))} if route[1].endswith('restart') else {'to': str(body.get('to') or '')}
                    status, result = 200, await asyncio.to_thread(self.runtime.call, CONTROL_PATHS[route], arguments)
                elif route in CONTROL_READS:
                    status, result = 200, await asyncio.to_thread(self.runtime.call, CONTROL_READS[route], {})
                else:
                    query = parse_qs(scope.get('query_string', b'').decode('ascii', 'replace'))
                    found = self.runtime.live(self.runtime.log.operation(int(query.get('id', ['0'])[0])))
                    status, result = (200, found) if found else (404, {'error': 'No such operation'})
            except Exception as exc:  # a refusal (another operation runs, no such instance) goes back to the shell
                status, result = 422, {'error': operating.refusal(exc)}
        await operating.send_json(send, status, result)

    async def download(self, scope, send):
        """GET /_/project/download/<token>: the zip export_create made, while its link lives; 404 otherwise.

        The token is the credential, as with a one-time sign-in link; the Host check is the portal's."""
        host = dict(scope.get('headers') or ()).get(b'host', b'')
        if host not in self.app.business.auth.hosts:
            await self.app(scope, _no_body, send)
            return
        path = self.runtime.download(scope['path'][len(DOWNLOAD):])
        if path is None:
            body = b'{"error": "This download link is not valid or has expired"}'
            await send({'type': 'http.response.start', 'status': 404, 'headers': [(b'content-type', b'application/json'),
                        (b'cache-control', b'no-store'), (b'content-length', str(len(body)).encode())]})
            await send({'type': 'http.response.body', 'body': body})
            return
        size = path.stat().st_size
        await send({'type': 'http.response.start', 'status': 200, 'headers': [
            (b'content-type', b'application/zip'), (b'content-length', str(size).encode()), (b'cache-control', b'no-store'),
            (b'content-disposition', f'attachment; filename="{path.name}"'.encode()), (b'x-content-type-options', b'nosniff'),
            (b'referrer-policy', b'no-referrer')]})
        if scope['method'] == 'HEAD':
            await send({'type': 'http.response.body', 'body': b''})
            return
        with path.open('rb') as stream:
            while True:
                block = await asyncio.to_thread(stream.read, 2**20)
                more = len(block) == 2**20
                await send({'type': 'http.response.body', 'body': block, 'more_body': more})
                if not more:
                    break

    async def custom_apps(self, scope, receive, send):
        """POST {tool, arguments} from an instance's custom app tools (evlet/app_tools.py).

        Loopback only, not through a proxy; the key the supervisor gave the child says which instance calls. 404 otherwise."""
        from .custom import CustomApps
        instance = next((name for name, child in list(self.supervisor.children.items()) if operating.token_matches(scope, child.key)), None) \
            if self.runtime is not None and scope['method'] == 'POST' and operating.from_loopback(scope) else None
        if instance is None:
            await operating.send_json(send, 404, {'error': 'Route not found'})
            return
        data = await operating.read_body(scope, receive, CUSTOM_APPS_BODY)
        try:
            if len(data) > CUSTOM_APPS_BODY:
                raise ValueError('Send less in one call')
            body = json.loads(data)
            status, result = 200, await asyncio.to_thread(CustomApps(self.runtime).call, instance, body.get('tool'), body.get('arguments'))
        except Exception as exc:  # a refusal goes back to the assistant as the tool's answer
            status, result = 422, {'error': operating.refusal(exc)}
        await operating.send_json(send, status, result)

    async def portal(self, scope, send):
        # The Host check of every page: a request for another host is refused as the Application refuses it.
        host = dict(scope.get('headers') or ()).get(b'host', b'')
        if host not in self.app.business.auth.hosts:
            await self.app(scope, _no_body, send)
            return
        try:
            body, status = PORTAL.read_bytes(), 200
        except OSError:
            body, status = b'The project portal is not built. Run the frontend production build.', 503
        headers = [(b'content-type', b'text/html; charset=utf-8' if status == 200 else b'text/plain; charset=utf-8'),
                   (b'cache-control', b'no-store'), (b'content-security-policy', CSP.encode()), (b'x-content-type-options', b'nosniff'),
                   (b'referrer-policy', b'no-referrer'), (b'x-frame-options', b'DENY'), (b'content-length', str(len(body)).encode())]
        await send({'type': 'http.response.start', 'status': status, 'headers': headers})
        await send({'type': 'http.response.body', 'body': b'' if scope['method'] == 'HEAD' else body})

    async def tls_allowed(self, scope, send):
        """On-demand TLS ask: 200 for the endpoint's host and hosts an instance serves now, else 404. Loopback only."""
        import ipaddress
        from urllib.parse import parse_qs
        from . import caddy
        try:
            loopback = ipaddress.ip_address(self.app.business.auth.client_address(scope)).is_loopback
            domain = parse_qs(scope.get('query_string', b'').decode('ascii'), max_num_fields=1).get('domain', [''])[0].lower()
        except (ValueError, UnicodeError):
            loopback, domain = False, ''
        ok = scope['method'] == 'GET' and loopback and await asyncio.to_thread(caddy.allowed, self.supervisor, self.host, domain)
        body = json.dumps({'allowed': domain} if ok else {'error': 'Not served here'}).encode()
        await send({'type': 'http.response.start', 'status': 200 if ok else 404,
                    'headers': [(b'content-type', b'application/json'), (b'cache-control', b'no-store'),
                                (b'content-length', str(len(body)).encode())]})
        await send({'type': 'http.response.body', 'body': body})


async def _no_body():
    return {'type': 'http.request', 'body': b''}


def application(root, *, link=True):
    """The ASGI application `evlet endpoint` serves, with its runtime (supervisor and operation runner)."""
    from .project_tools import Runtime
    from .supervisor import Supervisor
    root = Path(root)
    if not exists(root):
        raise ValueError(f'This project has no endpoint. Add one with: evlet setup {root} --endpoint')
    development = mode(root) == 'development'
    ports, settings = instance_ports(root), read_settings(root)
    supervisor = Supervisor(root, ports, development=development, address=f'http://127.0.0.1:{settings["port"]}')
    runtime = Runtime(root, supervisor)
    runtime.caddy = caddy_sync(root, supervisor, settings)
    app = build(root, runtime=runtime)
    runtime.app = app
    from .signing import SignedRequests
    served = SignedRequests(Endpoint(app, supervisor, runtime.caddy, settings['host'], runtime), lambda: signed_level(root),
                            lambda: app.business)
    if development and not settings['host']:
        from ..devlink import DevSignIn
        served = DevSignIn(served, announce=link, user=OWNER)
    return served, runtime


def signed_level(root):
    """The endpoint's settings for signed requests from Evlet Cloud (evlet/cli/signing.py), read on every request."""
    from ..instances import read_project
    settings = read_settings(root)
    return {'keys': {item['id']: item['key'] for item in settings.get('trusted_keys', [])},
            'audience': (read_project(root) or {}).get('id'), 'secure': bool(settings['host']), 'owner': OWNER}


def caddy_sync(root, supervisor, settings):
    """The thread that pushes the instances' hosts to Caddy's admin API (evlet/cli/caddy.py), or None without one.

    Under a server agent that owns Caddy, the objects go to the agent, which checks and pushes them."""
    from ..instances import read_project
    from .caddy import CaddySync, admin_address
    from .agent_caddy import AgentTarget, agent_root
    above = agent_root(root)
    if above is not None:
        from .agent import caddy_address, read_settings as agent_settings
        if caddy_address(agent_settings(above)) is None:
            return None
        return CaddySync(supervisor, read_project(root)['id'], AgentTarget(root, above))
    address = admin_address(settings)
    return None if address is None else CaddySync(supervisor, read_project(root)['id'], address)


def serve(root, *, link=True):
    """evlet endpoint: serve the endpoint on 127.0.0.1 and its port, and run the instances."""
    from .serve import run_server
    settings = read_settings(root)
    served, runtime = application(root, link=link)
    where = url(root)
    print(f'Project endpoint: {where}' + ('' if settings['host'] is None else f' (Evlet listens on 127.0.0.1:{settings["port"]})'), flush=True)
    for name, port in sorted(runtime.supervisor.children.items()):
        print(f'  instance {name}: http://127.0.0.1:{port.port}', flush=True)
    run_server(served, host='127.0.0.1', port=settings['port'], lifespan='on', proxy_headers=False)


def shell_operation(root, route, body, out=print, *, poll=0.5):
    """Ask the running endpoint to restart or upgrade and stream its output.

    Returns whether it ended ok, or None when the endpoint does not answer (the CLI then uses systemd)."""
    import time
    import urllib.error
    import urllib.request
    settings = read_settings(root)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def ask(method, path, data=None):
        request = urllib.request.Request(f'http://127.0.0.1:{settings["port"]}{path}', method=method,
                                         data=None if data is None else json.dumps(data).encode(),
                                         headers={'Authorization': 'Bearer ' + control_token(root), 'Content-Type': 'application/json'})
        try:
            with opener.open(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b'{}')
    if not exists(root) or not running(root):
        return None
    status, started = ask('POST', route, body)
    if status != 200:
        raise ValueError(started.get('error') or f'The endpoint answered {status}')
    out(f'The project endpoint runs operation {started["operation"]}; its output:')
    shown = 0
    while True:
        try:
            status, found = ask('GET', f'/_/project/operation?id={started["operation"]}')
        except (urllib.error.URLError, OSError):
            out('The endpoint restarted (an upgrade restarts it on the new Evlet); see evlet project and the operation log.')
            return True
        for line in found.get('output', [])[shown:]:
            out(line)
        shown = len(found.get('output', []))
        if found.get('result') in ('ok', 'failed'):
            if found.get('error'):
                out('Failed: ' + found['error'])
            return found['result'] == 'ok'
        time.sleep(poll)


# ---------- production: the Caddy site and the one systemd unit ----------

def service_files(root, account):
    """The endpoint's systemd unit and Caddy site for production. It is the project's only unit."""
    from .setup import python_in
    root = Path(root)
    settings = read_settings(root)
    if not re.fullmatch(r'[A-Za-z0-9._/@+-]+', str(root)) or not re.fullmatch(r'[a-z_][a-z0-9_-]*', account):
        raise ValueError('The project path and user may only use letters, digits and . _ / @ + -; move the project or choose another user')
    home = any(root.absolute().is_relative_to(base) for base in ('/home', '/root', '/run/user'))
    unit = f'''[Unit]
Description=Evlet project endpoint {root}
After=network.target

[Service]
User={account}
WorkingDirectory={root}
ExecStart={python_in(root)} -P -m evlet endpoint --project {root}
Restart=on-failure
UMask=0077
EnvironmentFile=-/etc/evlet/project.env
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
{'' if home else 'ProtectHome=read-only' + chr(10)}ReadWritePaths={root}

[Install]
WantedBy=multi-user.target
'''
    site = f'''{settings["host"]} {{
\tencode zstd gzip
\treverse_proxy 127.0.0.1:{settings["port"]}
}}
'''
    return unit, site


def install_steps(root, unit, site):
    """The privileged steps for production, in the format of evlet.cli.site.run_privileged."""
    from . import site as sites
    from .caddy import global_options
    deploy = Path(root) / 'deploy'
    unit_target = Path(sites.SYSTEMD_DIR) / f'{UNIT}.service'
    site_target = Path(sites.CADDY_DIR) / f'{UNIT}.caddy'
    # Caddy's global options, once: the admin API on loopback and the one on-demand TLS ask (docs/operations/project-endpoint.md#caddy).
    options_target, options = Path(sites.CADDY_DIR) / sites.GLOBAL_FILE, global_options(root)
    return [
        ('install', str(deploy / f'{UNIT}.service'), str(unit_target), unit),
        ('install', str(deploy / f'{UNIT}.caddy'), str(site_target), site),
        ('install', str(deploy / sites.GLOBAL_FILE), str(options_target), options),
        ('import', str(site_target)),
        ('import-first', str(options_target), options),
        ['sudo', 'systemctl', 'daemon-reload'],
        ['sudo', 'systemctl', 'enable', '--now', UNIT],
        ['sudo', 'systemctl', 'reload', 'caddy'],
    ]


def write_service_files(root, account):
    from . import proxy, site as sites
    from .caddy import global_options
    unit, site = service_files(root, account)
    deploy = Path(root) / 'deploy'
    deploy.mkdir(mode=0o755, exist_ok=True)
    proxy.write(deploy / f'{UNIT}.service', unit)
    proxy.write(deploy / f'{UNIT}.caddy', site)
    proxy.write(deploy / sites.GLOBAL_FILE, global_options(root))
    return unit, site

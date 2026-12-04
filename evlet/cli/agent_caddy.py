"""Caddy under the server agent (docs/operations/server-agent.md#caddy): the agent is Caddy's only writer.

Caddy's admin API listens on a Unix socket only the agent's user can open. Each project endpoint sends its route
objects to the agent; the agent checks that every hostname belongs to that project and every upstream is in the
project's port range, and only then pushes them. The agent also routes each project's endpoint host, and answers
Caddy's one on-demand TLS ask for the whole server.
"""

import json
import logging
from pathlib import Path
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

from . import caddy

logger = logging.getLogger('evlet.caddy')

DEFAULT_ADMIN = 'unix//run/evlet/caddy-admin.sock'
SOCKET_FOLDER = '/run/evlet'
# The handlers a project's route may hold: what caddy.objects builds, nothing that reads files or reaches elsewhere.
HANDLERS = frozenset(('subroute', 'headers', 'static_response', 'reverse_proxy'))
ROUTE_KEYS = frozenset(('@id', 'match', 'handle', 'terminal', 'routes'))
POLICY_KEYS = frozenset(('@id', 'subjects', 'on_demand'))
HOST = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')


class Refused(ValueError):
    """A project's objects that the agent will not push. The message says why."""


def _walk(value, found):
    """Collect handlers, upstream dials and matched hosts anywhere in a route."""
    if isinstance(value, dict):
        if 'handler' in value:
            found['handlers'].add(value['handler'])
            if value['handler'] == 'reverse_proxy' and set(value) - {'handler', 'upstreams'}:
                found['handlers'].add('reverse_proxy with options')
        if 'dial' in value:
            found['dials'].add(value['dial'])
        for key, item in value.items():
            if key == 'host' and isinstance(item, list):
                found['hosts'].update(item)
            else:
                _walk(item, found)
    elif isinstance(value, list):
        for item in value:
            _walk(item, found)


def check(project_id, ports, route, policy, *, taken):
    """Refuse objects a project may not put in Caddy. ports is its [first, last]; taken maps hosts other projects
    (or the agent) hold to their owner. Returns the hosts the objects route."""
    route_id, policy_id = caddy.ids(project_id)
    if route is None:
        return set()
    if not isinstance(route, dict) or not isinstance(policy, dict) or route.get('@id') != route_id or policy.get('@id') != policy_id:
        raise Refused(f'The objects must be {route_id} and {policy_id}')
    if set(policy) - POLICY_KEYS or policy.get('on_demand') is not True or not isinstance(policy.get('subjects'), list):
        raise Refused('The TLS policy may hold its subjects and on_demand only')
    found = {'handlers': set(), 'dials': set(), 'hosts': set()}
    _walk(route.get('handle'), found)
    top = route.get('match')
    if set(route) - ROUTE_KEYS or not (isinstance(top, list) and len(top) == 1 and isinstance(top[0], dict)
                                       and set(top[0]) == {'host'} and isinstance(top[0]['host'], list)):
        raise Refused('The route must match its hosts only')
    hosts = set(top[0]['host'])
    if found['hosts'] - hosts:
        raise Refused('An inner route matches a host the route does not: ' + ', '.join(sorted(found['hosts'] - hosts)))
    if sorted(hosts) != sorted(policy['subjects']):
        raise Refused('The TLS policy must name exactly the route\'s hosts')
    bad = sorted(host for host in hosts if not isinstance(host, str) or not HOST.fullmatch(host))
    if bad:
        raise Refused('Not a hostname: ' + ', '.join(map(str, bad)))
    if found['handlers'] - HANDLERS:
        raise Refused('Handlers the agent does not push: ' + ', '.join(sorted(found['handlers'] - HANDLERS)))
    for dial in found['dials']:
        match = re.fullmatch(r'127\.0\.0\.1:(\d{1,5})', str(dial))
        if not match or not ports or not ports[0] <= int(match[1]) <= ports[1]:
            raise Refused(f'The upstream {dial} is not in this project\'s ports {ports[0]}-{ports[1]}' if ports
                          else 'This project has no port range from the agent')
    others = sorted(host for host in hosts if host in taken)
    if others:
        raise Refused('Hosts that belong to another project or the agent: ' + ', '.join(f'{host} ({taken[host]})' for host in others))
    return hosts


class AgentCaddy:
    """The agent's side: the project objects it pushed and who holds each hostname, and its own route of the projects'
    endpoint hosts (a CaddySync over the endpoints, as an endpoint's is over its instances)."""

    def __init__(self, root, address, runtime):
        self.root, self.runtime = Path(root), runtime
        self.target = caddy.AdminTarget(address)
        self.lock = threading.Lock()
        self.pushed = {}  # project name: (project id, route, policy)
        self.claims = {}  # host: project name
        self.sync = None

    @property
    def address(self):
        return self.target.address

    def reserved(self, name):
        """Hosts project name may not claim: the agent's own, every other project's endpoint host and claims."""
        from . import agent, endpoint
        taken = {}
        own = agent.read_settings(self.root)['host']
        if own:
            taken[own] = 'the agent'
        for other, path in agent.project_folders(self.root).items():
            if other == name or not agent.has_endpoint(path):
                continue
            try:
                host = endpoint.read_settings(path)['host']
            except ValueError:
                continue
            if host:
                taken[host] = other
        taken.update({host: owner for host, owner in self.claims.items() if owner != name})
        return taken

    def accept(self, name, route, policy):
        """Check and push a project's objects. Raises Refused or caddy.AdminError."""
        from . import agent, endpoint
        path = agent.project_folders(self.root).get(name)
        if path is None or not agent.has_endpoint(path):
            raise Refused(f'There is no project named {name} with an endpoint')
        project_id = agent.project_record(path).get('id')
        twins = [other for other, folder in agent.project_folders(self.root).items()
                 if other != name and agent.project_record(folder).get('id') == project_id]
        if not project_id or twins:
            raise Refused(f'Project {name} has the same id as {", ".join(twins)}: a copied project needs a new id' if twins
                          else f'Project {name} has no id in project.json')
        ports = endpoint.read_settings(path).get('ports')
        with self.lock:
            hosts = check(project_id, ports, route, policy, taken=self.reserved(name))
            previous = self.pushed.get(name, (None, None, None))[2]
            self.target.push(project_id, route, policy, previous)
            if route is None:
                self.pushed.pop(name, None)
            else:
                self.pushed[name] = (project_id, route, policy)
            self.claims = {host: owner for host, owner in self.claims.items() if owner != name}
            self.claims.update({host: name for host in hosts})
        logger.info('Caddy routes %d host%s of project %s', len(hosts), '' if len(hosts) == 1 else 's', name)

    def holds(self, name):
        from . import agent
        path = agent.project_folders(self.root).get(name)
        project_id = agent.project_record(path).get('id') if path is not None else None
        return project_id is not None and self.target.holds(project_id)

    # ---------- the agent's own route: each project's endpoint host ----------

    def start(self):
        from . import agent
        settings = agent.read_settings(self.root)
        self.sync = EndpointHosts(self, 'agent-' + settings['id'])
        self.sync.start()

    def stop(self):
        if self.sync is not None:
            self.sync.stop()

    def status(self):
        state = self.sync.status() if self.sync is not None else {'admin': self.address, 'state': 'starting', 'error': None}
        with self.lock:
            return {**state, 'projects': {name: len(policy['subjects']) for name, (_, _, policy) in sorted(self.pushed.items())}}

    # ---------- the one TLS ask ----------

    def allowed(self, domain):
        """Whether Caddy may get a certificate for domain: the agent's host, a project's endpoint host, or a host a
        running project endpoint allows at its own /_/tls-allowed and that no other project holds."""
        from . import agent, endpoint
        if not domain:
            return False
        if domain == agent.read_settings(self.root)['host']:
            return True
        owner = self.claims.get(domain)
        for name, path in agent.project_folders(self.root).items():
            if not agent.has_endpoint(path) or owner is not None and owner != name:
                continue
            try:
                settings = endpoint.read_settings(path)
            except ValueError:
                continue
            if settings['host'] == domain:
                return True
            child = self.runtime.supervisor.children.get(name)
            if child is not None and child.state == 'running' and caddy._local(
                    child.port, '/_/tls-allowed?' + urllib.parse.urlencode({'domain': domain}))[0] == 200:
                return True
        return False


class EndpointHosts(caddy.CaddySync):
    """The agent's route: each supervised project's endpoint host to its endpoint port, pushed straight to Caddy."""

    def __init__(self, owner, object_id, **values):
        super().__init__(owner.runtime.supervisor, object_id, owner.target, **values)
        self.owner = owner

    def collect(self):
        from . import endpoint
        result = {}
        for name, child in list(self.supervisor.children.items()):
            if not child.wanted:
                continue
            try:
                host = endpoint.read_settings(self.owner.runtime.project(name))['host']
            except Exception:  # a project that went away or whose settings broke: no route for it
                continue
            if host:
                result[name] = (child.port, [{'host': host, 'sub': False, 'public': True}])
        return result


# ---------- the endpoint's side: send the objects to the agent ----------

def agent_root(project):
    """The agent root of a project under an agent (<root>/projects/<name>), or None."""
    from . import agent
    root = Path(project).resolve().parent.parent
    return root if Path(project).resolve().parent.name == agent.PROJECTS and agent.exists(root) else None


class AgentTarget:
    """A CaddySync target that relays a project's objects to its agent (POST /_/agent/project/caddy), authenticated
    with the project's control token, which the agent reads from the project folder."""

    def __init__(self, project, root):
        from . import agent
        self.project, self.root = Path(project), Path(root)
        self.address = f'agent {agent.read_settings(root)["id"]}'

    def _call(self, method, data=None, query=''):
        from . import agent, endpoint
        port = agent.read_settings(self.root)['port']
        request = urllib.request.Request(f'http://127.0.0.1:{port}/_/agent/project/caddy' + query, method=method,
                                         data=None if data is None else json.dumps(data).encode(),
                                         headers={'Authorization': 'Bearer ' + endpoint.control_token(self.project),
                                                  'Content-Type': 'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=caddy.TIMEOUT + 5) as response:
                return json.loads(response.read() or b'null')
        except urllib.error.HTTPError as error:
            try:
                reason = json.loads(error.read() or b'{}').get('error')
            except ValueError:
                reason = None
            raise caddy.AdminError(f'The agent refused the routes ({error.code}): {reason or "no reason given"}') from None
        except (OSError, ValueError) as error:
            raise caddy.AdminError(f'The agent does not answer on port {port}: {error}') from None

    def push(self, project_id, route, policy, previous):
        self._call('POST', {'project': self.project.name, 'route': route, 'policy': policy})

    def holds(self, project_id):
        return bool((self._call('GET', query='?' + urllib.parse.urlencode({'project': self.project.name})) or {}).get('holds'))


def global_options(settings, account=None):
    """Caddy's global options under an agent: the admin API on the agent's socket, the one ask at the agent, strict SNI."""
    from . import agent
    address = caddy.admin_address(settings, DEFAULT_ADMIN, sockets=True) or DEFAULT_ADMIN
    listen = address + ('|0660' if address.startswith('unix//') else '')
    if not address.startswith('unix//'):
        listen = urllib.parse.urlsplit(address).netloc
    return f'''# Evlet agent {settings["id"]}: Caddy's global options. The agent is the only writer of Caddy's running config,
# through the admin API on a socket only its user can open; it adds every project's hosts itself.
{{
\tadmin {listen}
\ton_demand_tls {{
\t\task http://127.0.0.1:{settings.get("port", agent.PORT)}/_/tls-allowed
\t}}
\tservers :443 {{
\t\tstrict_sni_host on
\t}}
}}
'''


def socket_folder(account):
    """systemd-tmpfiles line for the admin socket's folder: Caddy owns it, the agent's group can open the socket."""
    return f'd {SOCKET_FOLDER} 2750 caddy {account} -\n'

"""The server agent's tools (docs/operations/server-agent.md#the-agents-tools).

Owner-only @api(tool=True) services of the agent, called at /api/_services/<tool> and through /_/mcp. No tool reads
project files or instance records, none runs a shell, none adds a credential or changes how people sign in, and
none deletes a project. Their docstrings are what MCP clients read.
"""

from pathlib import Path

from ..models import ValidationError
from ..services import Endpoint, api
from . import agent
from .operating import Operations

TIERS = {}
# Tools that always ask for the owner's approval, whatever never_ask says.
ALWAYS_ASK = frozenset(('project_archive', 'project_unarchive', 'agent_upgrade_plan', 'agent_upgrade'))
WARNINGS = {
    'project_archive': 'Archiving {project} stops it and every instance, and moves the whole project into the archives. '
                       'Nothing is deleted; project_unarchive brings it back.',
    'project_unarchive': 'Unarchiving moves the project back and starts it.',
    'agent_upgrade_plan': 'This downloads Evlet packages to plan the agent upgrade.',
    'agent_upgrade': 'This upgrades Evlet in the agent and restarts it; every project endpoint restarts with it.',
}


def tool(tier, method='POST'):
    def decorate(function):
        function.__tier__ = tier
        TIERS[function.__name__] = tier
        return api(method=method, permission=(agent.Agent, 'read'), tool=True)(function)
    return decorate


class Runtime(Operations):
    """What the agent's tools reach: the root, the projects' supervisor and the one operation that may run."""

    def __init__(self, root, supervisor):
        super().__init__(agent.log(root), supervisor)
        self.root = Path(root)
        self.caddy = None

    def settings(self):
        return agent.read_settings(self.root)

    def started(self):
        """Start the endpoint of every project that has one, then keep Caddy in step with them."""
        self.supervisor.start_all()
        if self.caddy is not None:
            self.caddy.start()

    def stopping(self):
        if self.caddy is not None:
            self.caddy.stop()
        self.supervisor.stop_all()

    def finished(self, running):
        if getattr(self, 'restart_agent', False):
            import os
            import sys
            self.supervisor.stop_all()
            os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])

    def endpoint_child(self, name):
        """The supervised endpoint of project name, added when the project was created after the agent started."""
        from . import endpoint
        path = self.project(name)
        if not agent.has_endpoint(path):
            raise ValidationError({'project': f'{name} has no endpoint'})
        if name not in self.supervisor.children:
            agent.assign_ports(self.root)
            self.supervisor.folders = agent.project_folders(self.root)
            self.supervisor.add(name, endpoint.read_settings(path)['port'])
        return self.supervisor.children[name]

    def healthy(self, name, timeout=60.0):
        from .restart import wait_for
        return wait_for(self.endpoint_child(name).port, None, timeout)

    def project(self, name):
        folders = agent.project_folders(self.root)
        if name not in folders:
            raise ValidationError({'project': f'There is no project named {name}'})
        return folders[name]


def endpoints(runtime):
    """The agent's tools as Endpoint objects for Application(apis=...)."""

    @tool('operate', 'GET')
    def agent_status(context):
        """The server at a glance: agent id, host, the sign-in modes that are on, Evlet version, disk, memory and load,
        isolation (shared-user: every project runs as one Unix user), and each project with its id, mode, endpoint
        host, port range and state. warnings lists what the owner should fix."""
        return agent.status(runtime.root, runtime.supervisor, caddy=runtime.caddy.status() if runtime.caddy is not None else None)

    @tool('operate', 'GET')
    def operation_log(context, limit: int = 50, before: int = 0):
        """The newest operations of the agent first: kind, project, origin, result, start and end times and arguments.
        Pass before (an operation id) for older ones; read one with operation_status."""
        if not 1 <= limit <= 200:
            raise ValidationError({'limit': 'Use 1 to 200'})
        rows = runtime.log.operations(limit=limit, before=before)
        for row in rows:
            row['project'] = row.pop('instance')
            row['lines'] = len(row.pop('output'))
            row.pop('before')
            if runtime.active is not None and row['id'] == runtime.active.id:
                row['result'], row['lines'] = 'running', len(runtime.active.lines)
        return {'operations': rows}

    @tool('operate', 'GET')
    def operation_status(context, operation: int):
        """One operation of the agent with its output lines: live while it runs (result 'running'), then as logged."""
        found = runtime.live(runtime.log.operation(operation))
        if found is None:
            raise ValidationError({'operation': f'No operation {operation}'})
        found['project'] = found.pop('instance')
        return found

    @tool('operate', 'GET')
    def credentials_list(context):
        """The sign-in modes that are on, and the API tokens, signing keys and sessions by id and label. Never a
        secret. Only the server shell adds credentials or changes the modes."""
        settings = runtime.settings()
        return {'modes': agent.modes_on(settings), 'tokens': agent.tokens(runtime.root),
                'keys': [{'id': item['id'], 'label': item['label'], 'added': item['added']} for item in settings['keys']],
                'sessions': agent.sessions(runtime.root)}

    @tool('operate')
    def credential_revoke(context, kind: str, id: str):
        """Revoke an API token, a signing key or a session by its id from credentials_list. It only removes access:
        nothing can add a credential through the API. kind is token, key or session."""
        def work(out):
            connection = context._tx.connection
            if kind == 'token':
                agent.revoke_token(runtime.root, id, connection)
            elif kind == 'key':
                agent.revoke_signing_key(runtime.root, id)
            elif kind == 'session':
                if not agent.revoke_session(runtime.root, id, connection):
                    raise ValueError(f'No session {id}')
            else:
                raise ValidationError({'kind': 'Use token, key or session'})
            out(f'Revoked {kind} {id}')
            return {'revoked': {'kind': kind, 'id': id}}
        return runtime.record(context, 'credential_revoke', '', {'kind': kind, 'id': id}, work)

    from .core import Outcome

    @tool('operate')
    def project_create(context, name: str, source: str = 'blank', apps: str = '', instance: str = ''):
        """Create a project under the agent with its endpoint on: name; source blank or a Git URL from the sources this
        server allows (sources in agent.json); apps, more Git URLs from those sources, comma-separated; instance, a
        first instance with the apps installed. The endpoint gets its host from project_hosts and starts. Answers the
        project id and endpoint URL when the operation ends; returns an operation to follow."""
        urls = tuple(item.strip() for item in apps.split(',') if item.strip())
        settings = runtime.settings()
        if not agent.NAME.fullmatch(name or ''):
            raise ValidationError({'name': 'Use 1 to 48 lowercase letters, digits, _ and -, starting with a letter'})
        if name in agent.project_folders(runtime.root) or (runtime.root / agent.PROJECTS / name).exists():
            raise ValidationError({'name': f'There is already a project named {name}'})
        for url in ((source,) if source not in ('blank',) and not source.startswith('template:') else ()) + urls:
            try:
                agent.check_source(settings, url)
            except ValueError as exc:
                raise ValidationError({'source': str(exc)}) from None

        def work(out):
            from . import endpoint
            path, project_id = agent.create_project(runtime.root, name, source=source, apps=urls, instance=instance, out=out)
            child = runtime.endpoint_child(name)
            runtime.supervisor.start(name)
            ok = runtime.healthy(name)
            out(f'Project {name} ({project_id}): endpoint {endpoint.url(path)} ' + ('answers' if ok else 'did not answer within 60 s'))
            out(f'Endpoint on 127.0.0.1:{child.port}')
            return Outcome(ok, ('project_create',), tuple(out.lines))
        return runtime.launch(context, 'project_create', name, {'name': name, 'source': source, 'apps': list(urls), 'instance': instance}, work)

    def supervised(kind, action):
        def call(context, project):
            child = runtime.endpoint_child(project)

            def work(out):
                if action in ('start', 'restart'):
                    agent.set_stopped(runtime.project(project), False)
                getattr(runtime.supervisor, action)(project)
                if action == 'stop':
                    agent.set_stopped(runtime.project(project), True)
                out(f'{project}: {child.state} on port {child.port}')
                ok = action == 'stop' or runtime.healthy(project)
                if not ok:
                    out(f'{project} did not answer /health within 60 seconds')
                return Outcome(ok, (action,), tuple(out.lines))
            return runtime.launch(context, kind, project, {'project': project}, work)
        return call

    @tool('operate')
    def project_start(context, project: str):
        """Start the project's endpoint, which starts its instances, and wait until it answers. Returns an operation."""
        return supervised('project_start', 'start')(context, project)

    @tool('operate')
    def project_stop(context, project: str):
        """Stop the project's endpoint and with it every instance. It stays stopped, also when the agent restarts, until
        project_start. Returns an operation."""
        return supervised('project_stop', 'stop')(context, project)

    @tool('operate')
    def project_restart(context, project: str):
        """Stop the project's endpoint and its instances and start them again. Returns an operation."""
        return supervised('project_restart', 'restart')(context, project)

    @tool('operate', 'GET')
    def evlet_versions(context):
        """The agent's Evlet, the newest version it may upgrade to within its minor, and each project's Evlet. Projects
        upgrade through their own evlet_upgrade on their endpoint."""
        return agent.evlet_versions(runtime.root)

    @tool('operate')
    def agent_upgrade_plan(context, to: str = ''):
        """What upgrading the agent's Evlet would do: the version now and the one it would get. Always asks. Returns an
        operation."""
        def work(out):
            agent.upgrade_agent(to or None, plan=True, out=out)
            return Outcome(True, ('plan',), tuple(out.lines))
        return runtime.launch(context, 'agent_upgrade_plan', '', {'to': to}, work)

    @tool('operate')
    def agent_upgrade(context, to: str = ''):
        """Upgrade Evlet in the agent's environment and restart the agent; project endpoints restart with it and keep
        their own Evlet. Always asks. Returns an operation."""
        from ..framework import version

        def work(out):
            installed = agent.upgrade_agent(to or None, out=out)
            runtime.restart_agent = installed != version()
            return Outcome(True, ('upgrade',), tuple(out.lines))
        return runtime.launch(context, 'agent_upgrade', '', {'to': to}, work)

    from . import archives

    def live_projects():
        return {record['id']: path for path in agent.project_folders(runtime.root).values()
                if (record := agent.project_record(path)).get('id')}

    @tool('operate', 'GET')
    def archives_list(context):
        """The archives of this server, as evlet archives lists them: kind, id, name, where it came from, when and by
        whom it was archived, size and state. Ids come from inside each archive."""
        return {'archives': [{key: value for key, value in item.to_dict().items() if key not in ('path', 'content')}
                             for item in archives.scan(archives.root(runtime.root))]}

    @tool('operate')
    def project_archive(context, project: str, reason: str = ''):
        """Stop the project's endpoint and every instance, take a final backup of each, and move the whole project into
        the archives. Nothing is deleted: project_unarchive brings it back. Always asks. Returns an operation."""
        path = runtime.project(project)
        origin = runtime.origin(context)

        def work(out):
            if project in runtime.supervisor.children:
                runtime.supervisor.stop(project)
                out(f'{project}: endpoint stopped')
            if runtime.caddy is not None:
                runtime.caddy.accept(project, None, None)  # its routes leave Caddy before the folder goes
            found = archives.archive_project(path, archives=archives.root(runtime.root), by=origin, reason=reason, out=out)
            runtime.supervisor.children.pop(project, None)
            runtime.supervisor.folders = agent.project_folders(runtime.root)
            out(f'Archive {found.id} in {found.path}')
            return Outcome(True, ('archive',), tuple(out.lines))
        return runtime.launch(context, 'project_archive', project, {'project': project, 'reason': reason}, work)

    @tool('operate')
    def project_unarchive(context, archive: str):
        """Move an archived project back under the agent (by its archive id from archives_list, or an unambiguous
        prefix), rebuild its environment and start it with the same ids. Refused while the same id is live. Always
        asks. Returns an operation."""
        try:
            found = archives.find(archive, archives.root(runtime.root))
        except ValueError as exc:
            raise ValidationError({'archive': str(exc)}) from None
        if found.kind != 'project':
            raise ValidationError({'archive': f'{found.id} is an {found.kind}; the project endpoint restores instances'})

        def work(out):
            destination = runtime.root / agent.PROJECTS / Path(found.original or found.name).name
            path = archives.unarchive(found.id, archives=archives.root(runtime.root), to=destination, live=live_projects(), out=out)
            name = path.name
            agent.sync_hosting(runtime.root)
            child = runtime.endpoint_child(name)
            agent.set_stopped(path, False)
            runtime.supervisor.start(name)
            ok = runtime.healthy(name)
            out(f'{name}: {child.state} on port {child.port}' + ('' if ok else '; it did not answer within 60 s'))
            return Outcome(ok, ('unarchive',), tuple(out.lines))
        return runtime.launch(context, 'project_unarchive', found.name, {'archive': found.id}, work)

    functions = (agent_status, operation_log, operation_status, credentials_list, credential_revoke, project_create,
                 project_start, project_stop, project_restart, archives_list, project_archive, project_unarchive,
                 evlet_versions, agent_upgrade_plan, agent_upgrade)
    return tuple(Endpoint(function.__name__, function, function.__api__['method'], function.__api__['permission'], tool=True,
                          ask=approval(runtime.root, function.__name__))
                 for function in functions)


def approval(root, name):
    """A tool's ask hook: ALWAYS_ASK always asks; never_ask in agent.json skips the approval; else the usual one."""
    def ask(arguments):
        if name in ALWAYS_ASK:
            project = arguments.get('project', '') if isinstance(arguments, dict) else ''
            return {'warning': WARNINGS[name].format(project=project)}
        return False if name in agent.read_settings(root).get('never_ask', []) else None
    return ask

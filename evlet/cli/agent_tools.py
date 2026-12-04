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
ALWAYS_ASK = frozenset()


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

    functions = (agent_status, operation_log, operation_status)
    return tuple(Endpoint(function.__name__, function, function.__api__['method'], function.__api__['permission'], tool=True,
                          ask=approval(runtime.root, function.__name__))
                 for function in functions)


def approval(root, name):
    """A tool's ask hook: ALWAYS_ASK always asks; never_ask in agent.json skips the approval; else the usual one."""
    def ask(arguments):
        if name in ALWAYS_ASK:
            return {'warning': 'This tool always asks.'}
        return False if name in agent.read_settings(root).get('never_ask', []) else None
    return ask

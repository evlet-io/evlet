"""What the levels that operate the level below share (docs/concepts/levels.md).

The project endpoint operates instances and the server agent operates projects. Each is an Application over its own
credentials-and-log database with one owner account, runs one operation at a time and logs it, and answers a control
channel on loopback with a token. This module holds those parts; evlet/cli/endpoint.py and the agent build on it.
"""

from contextlib import nullcontext
import asyncio
import hmac
import ipaddress
import json
import threading

from ..models import ValidationError
from .channel import ChannelError
from .oplog import CURRENT, Running, now

OWNER = 'admin'  # The owner is the framework's built-in Administrator of the level's database.


# ---------- the Application over a credentials-and-log database ----------

def application(path, registry, *, host, port, production, name, apis=(), secret_key=None, two_step=None):
    """An Application over the database at path, with the owner's sign-in.

    A host means HTTPS behind Caddy (`__Host-` cookie, trusted loopback proxy); production requires two-step sign-in
    and turns Docs off; two_step, when given, decides two-step sign-in instead."""
    from types import SimpleNamespace
    from ..app import Application
    from ..auth import LocalAuth, Security
    from ..database import Database
    from ..routing import Docs, resolve_routes
    from ..secrets import SecretKey
    routes = resolve_routes(instance_config=SimpleNamespace(name='project', domain=host),
                            routes_module={'docs': Docs(enabled=not production)}, port=port)
    database = Database(path, registry)
    auth = LocalAuth(database, origins=routes.origins(), secure_cookies=bool(host),
                     cookie_name='__Host-evlet_session' if host else 'evlet_session',
                     trusted_proxies=('127.0.0.1', '::1') if host else (),
                     security=Security(admin_two_step=production if two_step is None else two_step, admin_sign_in=True))
    app = Application(database, auth=auth, routes=routes, apis=apis, name=name)
    if secret_key is not None:
        app.business.secret_key = SecretKey(secret_key)
    return app


def allow_assistants(path):
    """Let the owner connect MCP clients and call changing tools (each still waits for approval)."""
    from .. import qb
    from ..writes import shell_transaction
    with shell_transaction(path) as connection:
        connection.run(qb.update('evlet_users', allow_mcp=1).where(qb.eq('username', OWNER)))
        connection.run(qb.insert('evlet_overrides', kind='setting', key='mcp.allow_writes', value='true')
                       .on_conflict('kind', 'key').do_update(value='true'))


def owner_has_password(path):
    from contextlib import closing
    from .. import qb
    from ..writes import read_file
    with closing(read_file(path)) as connection:
        row = connection.run(qb.select('evlet_users', 'password').where(qb.eq('username', OWNER))).one()
    return row is not None and row['password'] != ''


def two_step_ready(path):
    """Whether the owner has two-step sign-in set up in the database at path."""
    from contextlib import closing
    from .. import qb
    from ..writes import read_file
    with closing(read_file(path)) as connection:
        if not connection.table_exists('evlet_user_profile'):
            return False
        row = connection.run(qb.select(qb.table('evlet_users', 'u'), 'p.two_step_secret')
                             .join(qb.table('evlet_user_profile', 'p'), qb.eq('p.user_id', qb.col('u.id')))
                             .where(qb.eq('u.username', OWNER))).one()
    return row is not None and row['two_step_secret'] is not None


# ---------- one operation at a time, logged ----------

class Operations:
    """The one operation that may run at a level, logged in log (an oplog.Log). supervisor, when given, pauses
    children for an operation that needs them stopped."""

    def __init__(self, log, supervisor=None):
        self.log, self.supervisor = log, supervisor
        self.app = None
        self.lock = threading.Lock()
        self.active = None
        self.thread = None

    @staticmethod
    def origin(context):
        if getattr(context, 'origin', None):
            return context.origin  # the CLI through the control channel
        access = getattr(context.user, 'access', None)
        if access is not None and access.origin == 'cloud':
            return 'cloud'  # a request signed by Evlet Cloud (evlet/cli/signing.py)
        return 'mcp' if access is not None else 'portal'

    def call(self, name, arguments, origin='cli'):
        """Run a tool for the server shell as the owner, outside any request, logged with origin."""
        from types import SimpleNamespace
        endpoint = next(item for item in self.app.business.apis if item.name == name)
        return endpoint.function(SimpleNamespace(origin=origin, user=None, readonly=True, _tx=None), **arguments)

    def launch(self, context, kind, subject, arguments, work, *, pause=()):
        """Log the start of an operation and run work(out) in a thread; work returns an Outcome. Returns its id."""
        with self.lock:
            if self.active is not None:
                raise ValidationError({'operation': f'Operation {self.active.id} ({self.active.kind}) is running. '
                                                    'Wait for it to finish, then try again.'})
            running = Running(origin=self.origin(context))
            running.kind, running.started = kind, now()
            # A POST service holds a write transaction on the database for its request: the start row goes through it.
            running.id = self.log.begin(kind, subject, arguments, running.origin, running.started,
                                        tx=None if context.readonly else context._tx)
            self.active = running
        self.thread = threading.Thread(target=self.run, args=(running, subject, work, pause), name=f'evlet-{kind}', daemon=True)
        self.thread.start()
        return {'operation': running.id, 'result': 'started'}

    def record(self, context, kind, subject, arguments, work):
        """Run a short change in this request, logged as one operation. A failure answers {'result': 'failed', 'error': ...}
        instead of raising, so its log rows are kept."""
        running = Running(origin=self.origin(context))
        running.kind, running.started = kind, now()
        running.id = self.log.begin(kind, subject, arguments, running.origin, running.started, tx=context._tx)
        token = CURRENT.set(running)
        try:
            value, ok, error = work(running), True, ''
        except (ValueError, OSError, ChannelError) as exc:
            value, ok, error = None, False, getattr(exc, 'message', None) or str(exc) or type(exc).__name__
            if isinstance(exc, ValidationError):
                error = '; '.join(f'{key}: {message}' for key, message in exc.errors.items())
            running(f'Failed: {error}')
        finally:
            CURRENT.reset(token)
        self.log.end(running.id, kind=kind, subject=subject, origin=running.origin, started=running.started, ok=ok,
                     output=running.lines, error=error, tx=context._tx)
        return {'operation': running.id, 'result': 'ok', **(value or {})} if ok else \
            {'operation': running.id, 'result': 'failed', 'error': error}

    def paused(self, names):
        return self.supervisor.paused(names) if names and self.supervisor is not None else nullcontext()

    def run(self, running, subject, work, pause):
        token = CURRENT.set(running)
        ok, before, error = False, None, ''
        try:
            with self.paused(pause):
                outcome = work(running)
            ok, before = outcome.ok, outcome.before
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            running(f'Failed: {error}')
        finally:
            CURRENT.reset(token)
            try:
                self.log.end(running.id, kind=running.kind, subject=subject, origin=running.origin, started=running.started,
                             ok=ok, output=running.lines, before=before, error=error)
            finally:
                with self.lock:
                    self.active = None
        self.finished(running)

    def finished(self, running):
        """Called after an operation's end row is written, in its thread."""

    def wait(self, timeout=None):
        """Wait for the operation running in a thread (tests and shutdown)."""
        if self.thread is not None:
            self.thread.join(timeout)

    def live(self, found):
        """found (a logged operation) with the live state of the one running now."""
        active = self.active
        if found is not None and active is not None and active.id == found['id']:
            found.update(result='running', output=list(active.lines))
        return found


# ---------- the control channel: loopback, not through a proxy, with a token ----------

def from_loopback(scope):
    """Whether the request comes from this machine directly: a loopback client and no proxy header."""
    headers = dict(scope.get('headers') or ())
    try:
        loopback = ipaddress.ip_address((scope.get('client') or ('',))[0]).is_loopback
    except ValueError:
        loopback = False
    return loopback and b'forwarded' not in headers and b'x-forwarded-for' not in headers


def token_matches(scope, token):
    """Whether the request sends `Authorization: Bearer <token>`."""
    sent = dict(scope.get('headers') or ()).get(b'authorization', b'').decode('latin-1')
    return bool(token) and sent.startswith('Bearer ') and hmac.compare_digest(sent[7:].encode(), token.encode())


async def read_body(scope, receive, limit=4096):
    """The request body of a POST, read up to just past limit bytes."""
    data = bytearray()
    while scope['method'] == 'POST':
        message = await receive()
        data.extend(message.get('body', b''))
        if len(data) > limit or not message.get('more_body'):
            break
    return bytes(data)


async def send_json(send, status, value):
    body = json.dumps(value, default=str).encode()
    await send({'type': 'http.response.start', 'status': status, 'headers': [(b'content-type', b'application/json'),
                (b'cache-control', b'no-store'), (b'content-length', str(len(body)).encode())]})
    await send({'type': 'http.response.body', 'body': body})


def refusal(exc):
    """The message of a refused control call (another operation runs, no such instance)."""
    errors = getattr(exc, 'errors', None)
    return '; '.join(map(str, errors.values())) if isinstance(errors, dict) else str(exc)


async def lifespan_around(app, scope, receive, send, *, started, stopping):
    """Relay the ASGI lifespan to app, calling started() after its startup and stopping() before its shutdown, each
    in a thread."""
    async def relay(message):
        if message['type'] == 'lifespan.startup.complete':
            await asyncio.to_thread(started)
        await send(message)

    async def incoming():
        message = await receive()
        if message['type'] == 'lifespan.shutdown':
            await asyncio.to_thread(stopping)
        return message
    await app(scope, incoming, relay)

"""The project tools the portal and MCP clients call on the project endpoint (docs/operations/project-endpoint.md#the-project-tools).

Each is an owner-only @api(tool=True) service with a tier. Develop tools refuse in production; the mode is read
from project.json on every call and only the server shell changes it. Their docstrings are what MCP clients read.
"""

import os
from pathlib import Path

from ..app import PROVISION_BODY
from ..auth import AccessError
from ..models import ValidationError
from ..services import Endpoint, api
from .channel import ChannelError
from .operating import Operations
from .oplog import Project, operations, project_log

TIERS = {}
# Tools that always ask for the owner's approval in production; backup_restore, the archive tools and export_create in both modes.
ALWAYS_ASK = frozenset(('app_install', 'app_update_plan', 'app_update', 'evlet_upgrade_plan', 'evlet_upgrade', 'backup_restore',
                        'instance_archive', 'instance_unarchive', 'export_create', 'instance_provision'))
ASK_IN_DEVELOPMENT = frozenset(('backup_restore', 'instance_archive', 'instance_unarchive', 'export_create'))
PRODUCTION_REFUSAL = 'Not available in production'
ARCHIVE_WARNING = ('Archiving {instance} stops it, writes a final backup and moves its folder, with its database, files and '
                   'secret.key, to the server\'s archives. It is no longer served. Nothing is deleted: instance_unarchive '
                   'brings it back.')
UNARCHIVE_WARNING = ('Unarchiving {archive} moves the archived instance back into this project; once started it serves '
                     'its hosts again.')
EXPORT_WARNING = ('Exporting {scope} writes one zip with its app sources, database and files{key}, and answers a download link '
                  'that works for one hour. Anyone who has the link can download the zip.')
# The download links export_create answers: /_/project/download/<token>, valid this long, kept in the endpoint's memory.
DOWNLOAD = '/_/project/download/'
DOWNLOAD_SECONDS = 3600
EXPORTS = Path('.evlet/exports')
RESTORE_WARNING = ('Restoring {backup} replaces every database file of {instance}. Every change made in {instance} since '
                   'that backup was written is lost. A safety copy of the replaced files is kept.')


def tool(tier, method='POST'):
    """A project tool: an owner-only service offered to MCP clients, with its tier."""
    def decorate(function):
        function.__tier__ = tier
        TIERS[function.__name__] = tier
        return api(method=method, permission=(Project, 'read'), tool=True)(function)
    return decorate


class Runtime(Operations):
    """What the tools reach: the project folder, the supervisor and the one operation that may run."""

    def __init__(self, root, supervisor):
        super().__init__(project_log(root), supervisor)
        self.root = Path(root)
        self.restart_endpoint = False
        self.caddy = None  # the CaddySync of an endpoint that pushes routes to Caddy (evlet/cli/caddy.py)
        self.downloads = {}  # SHA-256 of a download token: (zip path, expiry time)

    # ---------- export downloads ----------

    def exports(self):
        """The folder export_create writes into, after removing the zips whose link has expired."""
        import time
        folder = self.root / EXPORTS
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.lock:
            for key, (_, expires) in list(self.downloads.items()):
                if expires <= time.time():
                    del self.downloads[key]
            offered = {path for path, _ in self.downloads.values()}
        for path in folder.glob('*.zip'):
            if path not in offered and path.stat().st_mtime + DOWNLOAD_SECONDS <= time.time():
                path.unlink(missing_ok=True)
        return folder

    def offer(self, path):
        """A download link for path, valid for DOWNLOAD_SECONDS: (url, expiry as ISO text). Only its hash is kept."""
        import hashlib
        import secrets
        import time
        from .endpoint import url
        token = secrets.token_urlsafe(32)
        expires = time.time() + DOWNLOAD_SECONDS
        with self.lock:
            self.downloads[hashlib.sha256(token.encode()).hexdigest()] = (Path(path), expires)
        return url(self.root) + DOWNLOAD + token, time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(expires))

    def download(self, token):
        """The zip a live download token names, or None."""
        import hashlib
        import hmac
        import time
        digest = hashlib.sha256(token.encode('utf-8', 'replace')).hexdigest()
        with self.lock:
            for key, (path, expires) in self.downloads.items():
                if hmac.compare_digest(key, digest):
                    return path if expires > time.time() and path.is_file() else None
        return None

    def manage(self, instance, method, route, body=None, query=None):
        """A call on the running instance's management channel."""
        from . import channel
        child = self.child(instance)
        if child.state != 'running':
            raise ChannelError(409, f'{instance} is {child.state}; start it with instance_start')
        return channel.call(self.root, instance, child.port, method, route, body, query=query)

    def running(self, instance):
        child = self.supervisor.children.get(instance)
        return child is not None and child.state == 'running'

    def finished(self, running):
        if self.restart_endpoint:
            self.reload()

    def reload(self):
        """After evlet_upgrade: stop the children and replace this process with the same command on the new Evlet."""
        import sys
        self.supervisor.stop_all()
        os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])

    # ---------- instances ----------

    def instance(self, name):
        from .endpoint import instance_names
        if name not in instance_names(self.root):
            raise ValidationError({'instance': f'There is no instance named {name}'})
        return name

    def child(self, name):
        """The supervised child of an instance, added when the instance was created after the endpoint started."""
        from .endpoint import instance_ports
        self.instance(name)
        if name not in self.supervisor.children:
            self.supervisor.add(name, instance_ports(self.root)[name])
        return self.supervisor.children[name]

    def healthy(self, name, timeout=60.0):
        from ..instances import read_instance
        from .restart import wait_for
        domain = read_instance(self.root / 'instances' / name).domain
        return wait_for(self.child(name).port, domain, timeout)

    def backup_file(self, instance, name):
        from . import core
        for path in core.backup_list(self.root, instance).value:
            if path.name == name:
                return path
        raise ValidationError({'backup': f'{instance} has no backup named {name}. backup_list names them'})


def instance_status(runtime, name):
    """One instance in project_status: its id, name, host, Evlet version, apps, process state and health."""
    import sqlite3
    from ..instances import instance_identity, read_instance
    from .core import lock_state
    from .restart import health
    path = runtime.root / 'instances' / name
    result = {'name': name, 'id': None, 'host': None, 'version': None, 'apps': {}, 'custom_apps': [], 'status': 'stopped', 'health': False,
              'port': None, 'restarts': 0, 'error': None}
    try:
        identity = instance_identity(path)
        result['id'] = identity['id'] if identity else None
        domain = read_instance(path).domain
    except (OSError, ValueError, SyntaxError, sqlite3.Error) as exc:
        result['error'], domain = str(exc), None
    lock = lock_state(runtime.root, name)
    if lock:
        result['apps'] = {app: entry['version'] for app, entry in lock['apps'].items()}
        result['custom_apps'] = sorted(app for app, entry in lock['apps'].items() if entry.get('custom'))
        result['version'] = (lock.get('evlet') or {}).get('version')
    child = runtime.supervisor.children.get(name)
    if child is not None:
        result.update(status=child.state, port=child.port, restarts=child.restarts)
        result['host'] = domain or f'http://127.0.0.1:{child.port}'
        result['health'] = child.state == 'running' and health(child.port, domain)
    return result


def endpoints(runtime):
    """The project tools of runtime as Endpoint objects for Application(apis=...)."""
    from . import core

    @tool('operate', 'GET')
    def project_status(context):
        """The project at a glance: its id, mode and endpoint, the MCP address, and each instance with its id, host,
        Evlet version, installed apps, process status and health. Also the operation running now, if any, and caddy:
        whether the endpoint's last push of routes to Caddy's admin API worked (null without one), and archived: the
        instances archived from this project, by archive id (instance_unarchive brings one back)."""
        from ..instances import read_project
        from .endpoint import instance_names, two_step_ready, url
        record = read_project(runtime.root) or {}
        active = runtime.active
        return {'id': record.get('id'), 'created': record.get('created'), 'mode': record.get('mode'), 'endpoint': url(runtime.root),
                'mcp': url(runtime.root) + '/_/mcp', 'two_step': two_step_ready(runtime.root),
                'instances': [instance_status(runtime, name) for name in instance_names(runtime.root)],
                'running': {'operation': active.id, 'kind': active.kind} if active else None,
                'tools': {name: tier for name, tier in TIERS.items() if tier == 'operate' or record.get('mode') != 'production'},
                'caddy': runtime.caddy.status() if runtime.caddy is not None else None,
                'archived': archived_instances(record.get('id'))}

    @tool('operate', 'GET')
    def operation_log(context, limit: int = 50, before: int = 0):
        """The newest operations first: kind, instance, origin (portal, mcp or cli), result, start and end times and
        arguments. Pass before (an operation id) for older ones. Read one operation's output with operation_status."""
        if not 1 <= limit <= 200:
            raise ValidationError({'limit': 'Use 1 to 200'})
        rows = operations(runtime.root, limit=limit, before=before)
        for row in rows:
            row['lines'] = len(row.pop('output'))
            row.pop('before')
            if runtime.active is not None and row['id'] == runtime.active.id:
                row['result'], row['lines'] = 'running', len(runtime.active.lines)
        return {'operations': rows}

    @tool('operate', 'GET')
    def operation_status(context, operation: int):
        """One operation with its output lines: live while it runs (result 'running'), then as logged. result is
        'ok', 'failed', or 'started' for one run by another process (the CLI) that has not ended or was interrupted."""
        from .oplog import operation as read
        found = read(runtime.root, operation)
        if found is None:
            raise ValidationError({'operation': f'No operation {operation}'})
        active = runtime.active
        if active is not None and active.id == operation:
            found.update(result='running', output=list(active.lines))
        return found

    @tool('operate', 'GET')
    def instance_logs(context, instance: str, lines: int = 200):
        """The last lines an instance's process printed, kept by the endpoint since it started (2,000 at most). They
        can hold values from records and settings that tracebacks print."""
        if not 1 <= lines <= 2000:
            raise ValidationError({'lines': 'Use 1 to 2000'})
        return {'instance': instance, 'lines': runtime.supervisor.logs(runtime.child(instance).name, lines)}

    def supervised(kind, action):
        def work(instance):
            def run(out):
                getattr(runtime.supervisor, action)(instance)
                child = runtime.supervisor.children[instance]
                out(f'{instance}: {child.state} on port {child.port}')
                ok = action == 'stop' or runtime.healthy(instance)
                if not ok:
                    out(f'{instance} did not answer /health within 60 seconds; read instance_logs.')
                return core.Outcome(ok, (action,), tuple(out.lines), before=core.lock_state(runtime.root, instance),
                                    after=core.lock_state(runtime.root, instance))
            return run
        return lambda context, instance: runtime.launch(context, kind, runtime.child(instance).name, {'instance': instance},
                                                        work(instance))

    @tool('operate')
    def instance_restart(context, instance: str):
        """Stop the instance's process and start it again, then wait until it answers /health. Needs no sudo.
        Returns an operation to follow."""
        return supervised('instance_restart', 'restart')(context, instance)

    @tool('operate')
    def instance_stop(context, instance: str):
        """Stop the instance's process. It stays stopped, also after a crash, until instance_start. Returns an operation."""
        return supervised('instance_stop', 'stop')(context, instance)

    @tool('operate')
    def instance_start(context, instance: str):
        """Start the instance's process and wait until it answers /health. Returns an operation to follow."""
        return supervised('instance_start', 'start')(context, instance)

    @tool('operate')
    def backup_create(context, instance: str, with_files: bool = False):
        """Back up the instance's database files as one set, while it keeps serving. with_files adds the uploaded files."""
        runtime.instance(instance)
        return runtime.launch(context, 'backup_create', instance, {'instance': instance, 'with_files': with_files},
                              lambda out: core.backup_create(runtime.root, instance, with_files=with_files, out=out))

    @tool('operate', 'GET')
    def backup_list(context, instance: str):
        """The instance's backup sets, newest first, by name: what backup_restore takes."""
        runtime.instance(instance)
        found = core.backup_list(runtime.root, instance).value
        return {'instance': instance, 'backups': [{'name': path.name, 'bytes': path.stat().st_size} for path in found]}

    @tool('operate')
    def backup_restore(context, instance: str, backup: str, confirm: bool = False):
        """Destructive: replace every database file of the instance with a backup set from backup_list. Every change
        made in the instance since that backup is lost. It always asks: without confirm=true it only answers with what
        will be lost. The instance is stopped for the restore and started again."""
        runtime.instance(instance)
        source = runtime.backup_file(instance, backup)
        if not confirm:
            raise ValidationError({'confirm': RESTORE_WARNING.format(backup=backup, instance=instance) +
                                              ' Call backup_restore again with confirm true to restore.'})
        return runtime.launch(context, 'backup_restore', instance, {'instance': instance, 'backup': backup},
                              lambda out: core.backup_restore(runtime.root, instance, str(source), yes=True, out=out),
                              pause=(instance,))

    @tool('operate')
    def app_update_plan(context, instance: str, app: str, ref: str):
        """What updating an installed app to ref (a tag, branch or commit of its Git source) would do: the new commits
        and the migration plan. It fetches and builds the app at ref (running its code), so it asks like app_update;
        the instance's data is not changed. Returns an operation to follow."""
        runtime.instance(instance)
        return runtime.launch(context, 'app_update_plan', instance, {'instance': instance, 'app': app, 'ref': ref},
                              lambda out: core.app_update_plan(runtime.root, instance, app, ref, trust=True, out=out))

    @tool('operate')
    def app_update(context, instance: str, app: str, ref: str):
        """Update an installed app to ref from its recorded Git source: migration plan, backup, stop, migrate, start and
        a health check. If a step fails, the previous version and the backup come back. Returns an operation to follow."""
        runtime.instance(instance)
        child = runtime.child(instance)
        was_running = child.wanted

        def work(out):
            return core.app_update(runtime.root, instance, app, ref, trust=True, out=out,
                                   stop=lambda: runtime.supervisor.stop(instance),
                                   start=(lambda: runtime.supervisor.start(instance)) if was_running else None,
                                   healthy=(lambda: runtime.healthy(instance)) if was_running else None)
        return runtime.launch(context, 'app_update', instance, {'instance': instance, 'app': app, 'ref': ref}, work)

    @tool('operate')
    def app_install(context, instance: str, source: str):
        """Install an app in the instance: source is a Git URL (fetched like evlet app --get) or, in development, the
        name of an app in apps/. In production only URLs that start with one of the sources in project.json are taken.
        The instance is stopped for the install and started again. Returns an operation to follow."""
        runtime.instance(instance)
        allowed(runtime.root, source)

        def work(out):
            name = source
            if '/' in source or ':' in source:
                from .site import fetched_from
                name = fetched_from(runtime.root, source) or core.app_fetch(runtime.root, source, trust=True, out=out).value.name
            return core.install_app(runtime.root, instance, name, trust=True, hosts='skip', out=out)
        return runtime.launch(context, 'app_install', instance, {'instance': instance, 'source': source}, work, pause=(instance,))

    def upgrade(plan, to, out):
        from .endpoint import instance_names
        names = [name for name in instance_names(runtime.root) if (runtime.root / 'instances' / name / 'data/database.sqlite3').is_file()]
        if not names:
            raise ValidationError({'instance': 'No instance has a database yet; there is nothing to upgrade'})
        return core.upgrade_evlet(runtime.root, names[0], to=to or None, yes=not plan, confirm=(lambda question: False) if plan else None,
                                  all_instances=True, supervised=True, out=out)

    @tool('operate')
    def evlet_upgrade_plan(context, to: str = ''):
        """Stage a newer Evlet (to: a version; default the newest of this minor) and show each instance's migration
        plan for it. It downloads and stages packages, so it asks; no instance is changed. Returns an operation to follow."""
        return runtime.launch(context, 'evlet_upgrade_plan', '', {'to': to}, lambda out: upgrade(True, to, out))

    @tool('operate')
    def evlet_upgrade(context, to: str = ''):
        """Upgrade the project's Evlet: stage it, plan, stop every instance, back them up, migrate and start them again.
        The endpoint restarts itself on the new version afterwards. Returns an operation to follow."""
        def work(out):
            outcome = upgrade(False, to, out)
            if outcome.ok:
                out('The endpoint restarts on the new Evlet now.')
                runtime.restart_endpoint = True
            return outcome
        return runtime.launch(context, 'evlet_upgrade', '', {'to': to}, work, pause=tuple(runtime.supervisor.children))

    @tool('operate')
    def export_create(context, instance: str = '', with_secret_key: bool = False):
        """Export the project, or one instance with the apps it needs, to one zip: app sources, project.json, and each
        instance's settings, database (one snapshot taken while it serves), files and sites. Never .venv, builds,
        backups, credentials or tokens; secret.key only with with_secret_key. Refused, naming the apps, when an app in
        scope is proprietary. It always asks. Returns an operation; its output ends with a download link valid for one hour."""
        from . import export
        if instance:
            runtime.instance(instance)
        try:
            export.check(runtime.root, instance or None)
        except export.Proprietary as exc:
            raise ValidationError({'instance' if instance else 'project': str(exc)}) from None

        def work(out):
            outcome = core.export_create(runtime.root, instance or None, to=runtime.exports(), with_secret_key=with_secret_key, out=out)
            link, expires = runtime.offer(outcome.value)
            out(f'Download: {link} (until {expires} UTC)')
            return outcome
        return runtime.launch(context, 'export_create', instance, {'instance': instance, 'with_secret_key': with_secret_key}, work)

    # ---------- operate: hosts from data ----------

    @tool('operate')
    def host_add(context, instance: str, host: str, target: str):
        """Add a host from data to the instance, served by target (APP.FRONTEND, or a site's name) once its DNS points
        here; it is checked at once. Needs no restart. Through the running instance, else straight to its database."""
        runtime.instance(instance)
        arguments = {'instance': instance, 'host': host, 'target': target}
        if runtime.running(instance):
            return runtime.record(context, 'host_add', instance, arguments,
                                  lambda out: runtime.manage(instance, 'POST', 'hosts/add', {'host': host, 'target': target}))
        return runtime.record(context, 'host_add', instance, arguments,
                              lambda out: {'output': list(core.host_add(runtime.root, instance, host, target, live=True, out=out).messages)})

    @tool('operate')
    def host_remove(context, instance: str, host: str):
        """Remove a host from data from the instance; it stops being served within a second."""
        runtime.instance(instance)
        arguments = {'instance': instance, 'host': host}
        if runtime.running(instance):
            return runtime.record(context, 'host_remove', instance, arguments,
                                  lambda out: runtime.manage(instance, 'POST', 'hosts/remove', {'host': host}))

        def work(out):
            from . import hosts
            hosts.remove_live(runtime.root, instance, host, out=out)
            return {'removed': host}
        return runtime.record(context, 'host_remove', instance, arguments, work)

    @tool('operate')
    def host_check(context, instance: str, host: str = ''):
        """Check the DNS of the instance's hosts from data (host, or all but disabled ones); a pending host whose A or
        AAAA record points here becomes active and is served. Lists each host with its status."""
        runtime.instance(instance)
        arguments = {'instance': instance, 'host': host}
        if runtime.running(instance):
            return runtime.record(context, 'host_check', instance, arguments,
                                  lambda out: runtime.manage(instance, 'POST', 'hosts/check', {'hosts': [host] if host else None}))

        def work(out):
            from . import hosts
            hosts.check(runtime.root, instance, [host] if host else (), out=out)
            return {'output': list(out.lines)}
        return runtime.record(context, 'host_check', instance, arguments, work)

    # ---------- develop: project files ----------

    @tool('develop', 'GET')
    def files_list(context, path: str = 'apps'):
        """The files and folders under path: apps/ or a folder inside it, or 'instances' for the config.py and routes.py
        of each instance. Nothing else of the project is reachable (.venv, .evlet, data/, keys, dot folders, links)."""
        from . import project_files
        try:
            return project_files.listing(runtime.root, path)
        except ValueError as exc:
            raise ValidationError({'path': str(exc)}) from None

    @tool('develop', 'GET')
    def file_read(context, path: str):
        """Read a UTF-8 text file in apps/, or an instance's config.py or routes.py (up to 1 MiB)."""
        from . import project_files
        try:
            return project_files.read(runtime.root, path)
        except ValueError as exc:
            raise ValidationError({'path': str(exc)}) from None

    def checked(path):
        from . import project_files
        try:
            project_files.inside(runtime.root, path)
        except ValueError as exc:
            raise ValidationError({'path': str(exc)}) from None

    @tool('develop')
    def file_write(context, path: str, text: str):
        """Write a UTF-8 text file (up to 64 KiB per call) in apps/, making its folders, or replace an instance's
        config.py or routes.py. An app's code changes reload the instance in development."""
        from . import project_files
        checked(path)
        return runtime.record(context, 'file_write', '', {'path': path, 'bytes': len(text.encode())},
                              lambda out: project_files.write(runtime.root, path, text))

    @tool('develop')
    def file_delete(context, path: str):
        """Delete a file in apps/, or an instance's routes.py."""
        from . import project_files
        checked(path)
        return runtime.record(context, 'file_delete', '', {'path': path}, lambda out: project_files.delete(runtime.root, path))

    # ---------- develop: apps, migrations, builds, tests ----------

    @tool('develop')
    def app_create(context, name: str):
        """Scaffold a new app in apps/NAME (evlet app NAME). Returns an operation to follow."""
        return runtime.launch(context, 'app_create', '', {'name': name}, lambda out: core.app_create(runtime.root, name, out=out))

    @tool('develop')
    def app_fetch(context, url: str):
        """Fetch an app from a Git URL into apps/ (evlet app --get URL), then prepare and build it. Returns an operation."""
        from ..packages import validate_url
        try:
            validate_url(url)
        except ValueError as exc:
            raise ValidationError({'url': str(exc)}) from None
        return runtime.launch(context, 'app_fetch', '', {'url': url}, lambda out: core.app_fetch(runtime.root, url, trust=True, out=out))

    @tool('develop')
    def makemigration(context, app: str, instance: str, name: str = 'changes'):
        """Write the app's next migration from its models, compared with what the instance has (evlet makemigration).
        Returns an operation to follow; its output names the file."""
        runtime.instance(instance)
        return runtime.launch(context, 'makemigration', instance, {'app': app, 'instance': instance, 'name': name},
                              lambda out: core.make_migration(runtime.root, app, instance, name=name, trust=True, out=out))

    @tool('develop')
    def migrate(context, instance: str):
        """Apply the pending migrations of the instance's apps and Evlet (evlet migrate), after a backup. The instance
        stops for it and starts again. A destructive step is refused here. Returns an operation to follow."""
        runtime.instance(instance)
        return runtime.launch(context, 'migrate', instance, {'instance': instance},
                              lambda out: core.migrate(runtime.root, instance, trust=True, out=out), pause=(instance,))

    @tool('develop')
    def build(context):
        """Build a versioned generation of the project's apps (evlet build), without activating it. Returns an operation."""
        return runtime.launch(context, 'build', '', {}, lambda out: core.build(runtime.root, trust=True, out=out))

    @tool('develop')
    def tests_run(context, target: str = '', seconds: int = core.TESTS_SECONDS):
        """Run pytest in the project's .venv on apps/, or on target (an app, or a test path inside apps/), for at most
        seconds (up to 900). Returns an operation; its output is pytest's last 400 lines and its result whether it passed."""
        from . import project_files
        if not 1 <= seconds <= 900:
            raise ValidationError({'seconds': 'Use 1 to 900'})
        try:
            project_files.inside(runtime.root, 'apps/' + target if target else 'apps', roots=('apps',))
        except ValueError as exc:
            raise ValidationError({'target': str(exc)}) from None
        return runtime.launch(context, 'tests_run', '', {'target': target, 'seconds': seconds},
                              lambda out: core.tests_run(runtime.root, target, seconds=seconds, out=out))

    # ---------- develop: instances ----------

    @tool('develop')
    def instance_create(context, name: str):
        """Make a new empty instance (evlet instance NAME) with its own port. Install an app in it with app_install, then
        start it with instance_start. Returns an operation to follow."""
        def work(out):
            from .endpoint import instance_ports
            outcome = core.instance_create(runtime.root, name, out=out)
            port = instance_ports(runtime.root)[name]
            runtime.supervisor.add(name, port)
            out(f'{name} will serve on 127.0.0.1:{port}')
            return outcome
        return runtime.launch(context, 'instance_create', name, {'name': name}, work)

    # ---------- operate: a customer's instance ----------

    @tool('operate')
    def instance_provision(context, name: str, apps: str, host: str = '', email: str = '', site_host: str = '', files: str = '{}'):
        """Make a new instance for a customer in one step, also in production: create it with its public host, install
        apps (comma-separated names of apps already in this project's apps/), start it, set its owner's email address and
        publish a first website from files on site_host: a JSON object of path and text, or {"base64": ...} for a font
        or a picture; 4 MB in all. A step that fails takes the new instance away again. Then call instance_signin_link for the owner. Returns an operation to follow."""
        from . import provision
        names = [item.strip() for item in apps.split(',') if item.strip()]
        pages = provision.contents(json_argument('files', files, (dict,)))
        provision.check(runtime.root, name, names, host=host, site_host=site_host, files=pages)
        arguments = {'name': name, 'apps': names, 'host': host, 'site_host': site_host, 'files': sorted(pages)}
        return runtime.launch(context, 'instance_provision', name, arguments,
                              lambda out: provision.provision(runtime, name, names, host=host, email=email, site_host=site_host,
                                                              files=pages, out=out))

    instance_provision.__text_limit__ = PROVISION_BODY  # files; the request itself is bounded (evlet/app.py)

    @tool('operate')
    def instance_signin_link(context, instance: str):
        """A one-time link, valid for 30 minutes, that signs the owner of a new instance in to choose their first password.
        Refused once they have one. The link is in the answer only, never in the operation log."""
        runtime.instance(instance)
        return runtime.record(context, 'instance_signin_link', instance, {'instance': instance},
                              lambda out: runtime.manage(instance, 'POST', 'signin-link', {}))

    # ---------- operate: archives ----------

    @tool('operate')
    def instance_archive(context, instance: str, reason: str = ''):
        """Stop the instance and archive it: a final backup, then its folder (database, files, secret.key) moves to the
        server's archives. Nothing is deleted; instance_unarchive brings it back. It always asks for the owner's
        approval. Returns an operation to follow; its output names the archive id."""
        runtime.instance(instance)
        by = 'mcp' if runtime.origin(context) == 'mcp' else 'portal' if runtime.origin(context) == 'portal' else 'cli'

        def work(out):
            child = runtime.supervisor.children.get(instance)
            serving = child is not None and child.wanted
            if child is not None:
                runtime.supervisor.stop(instance)
            try:
                outcome = core.instance_archive(runtime.root, instance, yes=True, by=by, reason=reason, out=out)
            except BaseException:
                if serving:
                    runtime.supervisor.start(instance)  # nothing moved: serve it again
                raise
            runtime.supervisor.children.pop(instance, None)
            if runtime.caddy is not None:
                runtime.caddy.tick()  # its hosts leave Caddy now, not on the next poll
            return outcome
        return runtime.launch(context, 'instance_archive', instance, {'instance': instance, 'reason': reason}, work)

    @tool('operate')
    def instance_unarchive(context, archive: str, name: str = ''):
        """Bring an instance archived from this project back, by its archive id (instance_archive's output, or
        project_status's archived list), under its old name or name. Start it with instance_start. Refuses when that
        folder exists or the same instance id is live. It always asks for the owner's approval. Returns an operation."""
        def work(out):
            from .endpoint import instance_ports
            outcome = core.instance_unarchive(runtime.root, archive, name=name or None, out=out)
            restored = outcome.value.name
            port = instance_ports(runtime.root)[restored]
            runtime.supervisor.add(restored, port)
            out(f'{restored} will serve on 127.0.0.1:{port}; start it with instance_start')
            return outcome
        return runtime.launch(context, 'instance_unarchive', name, {'archive': archive, 'name': name}, work)

    # ---------- develop: Controls overrides, app settings and site files, through the running instance ----------

    def json_argument(name, value, kinds):
        import json
        try:
            parsed = json.loads(value)
        except ValueError:
            raise ValidationError({name: 'Send JSON'}) from None
        if not isinstance(parsed, kinds):
            raise ValidationError({name: 'Send ' + ' or '.join({dict: 'a JSON object', list: 'a JSON list'}.get(kind, 'JSON') for kind in kinds)})
        return parsed

    @tool('develop')
    def controls_override_set(context, instance: str, kind: str, key: str, value: str):
        """Set one Controls override of the running instance, as an admin would in Controls: kind ('setting', 'perm',
        ...), key and value as JSON ('null' resets it to the file value). Audited on the instance as project."""
        runtime.instance(instance)
        parsed = json_argument('value', value, (dict, list, str, int, float, bool, type(None)))
        return runtime.record(context, 'controls_override_set', instance, {'instance': instance, 'kind': kind, 'key': key},
                              lambda out: runtime.manage(instance, 'POST', 'overrides', {'changes': [{'kind': kind, 'key': key, 'value': parsed}]}) and {})

    @tool('develop')
    def settings_set(context, instance: str, app: str, values: str):
        """Change an app's settings in the running instance: values is a JSON object of setting names and values
        (null resets one to its default). Audited on the instance as project."""
        runtime.instance(instance)
        parsed = json_argument('values', values, (dict,))
        return runtime.record(context, 'settings_set', instance, {'instance': instance, 'app': app, 'keys': sorted(parsed)},
                              lambda out: {'saved': runtime.manage(instance, 'POST', 'settings', {'app': app, 'values': parsed}).get('saved')})

    @tool('develop')
    def site_files_write(context, instance: str, site: str, files: str = '{}', delete: str = '[]'):
        """Write files to the draft of one of the running instance's sites: files is a JSON object of path and UTF-8
        text; delete a JSON list of paths to remove. The site serves them once published (site_publish)."""
        import base64
        runtime.instance(instance)
        written, removed = json_argument('files', files, (dict,)), json_argument('delete', delete, (list,))
        if not all(isinstance(value, str) for value in written.values()):
            raise ValidationError({'files': 'Each file is text'})
        body = {'site': site, 'files': {path: base64.b64encode(text.encode()).decode() for path, text in written.items()}, 'delete': removed}
        return runtime.record(context, 'site_files_write', instance, {'instance': instance, 'site': site, 'files': sorted(written), 'delete': removed},
                              lambda out: runtime.manage(instance, 'POST', 'sites/files', body))

    @tool('develop')
    def site_publish(context, instance: str, site: str, note: str = ''):
        """Publish the draft of a site of the running instance as a new release, served within a second."""
        runtime.instance(instance)
        return runtime.record(context, 'site_publish', instance, {'instance': instance, 'site': site, 'note': note},
                              lambda out: runtime.manage(instance, 'POST', 'sites/publish', {'site': site, 'note': note}))

    @tool('develop')
    def site_rollback(context, instance: str, site: str, release: str = ''):
        """Serve an earlier release of a site again: release, or the one before the current one."""
        runtime.instance(instance)
        return runtime.record(context, 'site_rollback', instance, {'instance': instance, 'site': site, 'release': release},
                              lambda out: runtime.manage(instance, 'POST', 'sites/rollback', {'site': site, 'release': release}))

    # ---------- operate: a customer's sites, for the hosting service acting for the customer ----------

    @tool('operate', 'GET')
    def hosted_site_read(context, instance: str, site: str, path: str = '', release: str = ''):
        """One of the running instance's sites: the files of its draft and its releases, or with path the text of one file
        (of the draft, or of a release). Only while the instance allows its hosting service to (sites.hosting)."""
        runtime.instance(instance)
        try:
            if path:
                return runtime.manage(instance, 'GET', 'sites/file', query={'site': site, 'path': path, 'release': release})
            return {**runtime.manage(instance, 'GET', 'sites/files', query={'site': site}),
                    **runtime.manage(instance, 'GET', 'sites/releases', query={'site': site})}
        except ChannelError as exc:
            raise AccessError(exc.status if exc.status in (403, 409, 422) else 502, exc.message) from None

    @tool('operate')
    def hosted_site_write(context, instance: str, site: str, by: str, files: str = '{}', delete: str = '[]'):
        """Write files to the draft of one of the running instance's sites, for its customer by: files is a JSON object of
        path and text, or {"base64": ...} for a picture; delete a JSON list of paths. Served once published."""
        import base64
        from . import provision
        runtime.instance(instance)
        written, removed = json_argument('files', files, (dict,)), json_argument('delete', delete, (list,))
        body = {'site': site, 'by': by, 'delete': removed,
                'files': {path: base64.b64encode(content).decode() for path, content in provision.contents(written).items()}}
        return runtime.record(context, 'hosted_site_write', instance, {'instance': instance, 'site': site, 'by': by, 'files': sorted(written), 'delete': removed},
                              lambda out: runtime.manage(instance, 'POST', 'sites/files', body))

    @tool('operate')
    def hosted_site_publish(context, instance: str, site: str, by: str, note: str = ''):
        """Publish the draft of a site of the running instance as a new release, for its customer by."""
        runtime.instance(instance)
        return runtime.record(context, 'hosted_site_publish', instance, {'instance': instance, 'site': site, 'by': by, 'note': note},
                              lambda out: runtime.manage(instance, 'POST', 'sites/publish', {'site': site, 'by': by, 'note': note}))

    @tool('operate')
    def hosted_site_rollback(context, instance: str, site: str, by: str, release: str = ''):
        """Serve an earlier release of a site of the running instance again, for its customer by: release, or the one before the current one."""
        runtime.instance(instance)
        return runtime.record(context, 'hosted_site_rollback', instance, {'instance': instance, 'site': site, 'by': by, 'release': release},
                              lambda out: runtime.manage(instance, 'POST', 'sites/rollback', {'site': site, 'by': by, 'release': release}))

    functions = (project_status, operation_log, operation_status, instance_logs, instance_restart, instance_stop,
                 instance_start, backup_create, backup_list, backup_restore, app_update_plan, app_update, app_install,
                 evlet_upgrade_plan, evlet_upgrade, export_create, host_add, host_remove, host_check,
                 files_list, file_read, file_write, file_delete, app_create, app_fetch, makemigration, migrate, build,
                 tests_run, instance_create, instance_provision, instance_signin_link, instance_archive, instance_unarchive,
                 hosted_site_read, hosted_site_write, hosted_site_publish, hosted_site_rollback, controls_override_set, settings_set, site_files_write,
                 site_publish, site_rollback)
    return tuple(Endpoint(function.__name__, function, function.__api__['method'], function.__api__['permission'], tool=True,
                          available=(lambda: develop_refusal(runtime.root)) if function.__tier__ == 'develop' else None,
                          ask=approval(runtime.root, function.__name__))
                 for function in functions)


def archived_instances(project_id):
    """The archives of this project's instances: id, name, archived at and by, reason and size."""
    from . import archives
    if not project_id:
        return []
    return [{'archive': item.id, 'name': item.name, 'archived_at': item.archived_at, 'by': item.by, 'reason': item.reason,
             'size': item.size} for item in archives.scan() if item.kind == 'instance' and item.project == project_id]


def production(root):
    """Whether project.json says production, read on every call. A missing project.json counts as production: every
    evlet command writes it first, so a missing one was removed, and that must not unlock the develop tools."""
    from ..instances import read_project
    record = read_project(root)
    return record is None or record['mode'] == 'production'


def develop_refusal(root):
    """Why a develop tool may not run now: in production it may not."""
    return PRODUCTION_REFUSAL if production(root) else None


def approval(root, name):
    """A tool's ask hook: always ask for ALWAYS_ASK in production and ASK_IN_DEVELOPMENT in both modes; never for
    endpoint.json's never_ask; else the usual approval."""
    def ask(arguments):
        instance = arguments.get('instance', '') if isinstance(arguments, dict) else ''
        if name in ASK_IN_DEVELOPMENT or name in ALWAYS_ASK and production(root):
            warning = {'backup_restore': RESTORE_WARNING.format(backup=arguments.get('backup', ''), instance=instance),
                       'instance_archive': ARCHIVE_WARNING.format(instance=instance),
                       'instance_unarchive': UNARCHIVE_WARNING.format(archive=arguments.get('archive', '') if isinstance(arguments, dict) else ''),
                       'export_create': EXPORT_WARNING.format(scope=f'instance {instance}' if instance else 'the project',
                                                              key=', and secret.key' if arguments.get('with_secret_key') else '')
                       }.get(name, 'Production: this tool always asks.')
            return {'warning': warning}
        from .endpoint import read_settings
        return False if name in read_settings(root)['never_ask'] else None
    return ask



def allowed(root, source):
    """Refuse an app source the mode does not allow: production takes only URLs under project.json's sources."""
    from ..instances import read_project
    from ..packages import validate_url
    from .project import valid_name
    record = read_project(root) or {}
    is_url = '/' in source or ':' in source
    if is_url:
        try:
            validate_url(source)
        except ValueError as exc:
            raise ValidationError({'source': str(exc)}) from None
    if not production(root):
        if not is_url:
            try:
                valid_name(source)
            except ValueError as exc:
                raise ValidationError({'source': str(exc)}) from None
            if not (Path(root) / 'apps' / source).is_dir():
                raise ValidationError({'source': f'There is no app named {source} in apps/'})
        return
    sources = record.get('sources') or []
    if not isinstance(sources, list) or not all(isinstance(item, str) and item for item in sources):
        raise ValidationError({'source': 'project.json sources must be a list of URL prefixes'})
    if not is_url or not any(source.startswith(prefix) for prefix in sources):
        raise ValidationError({'source': 'In production apps are installed only from the sources in project.json: '
                                         + (', '.join(sources) or 'none are listed') + '. Edit project.json on the server to add one.'})

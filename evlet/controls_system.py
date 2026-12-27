"""Controls system pages: installed apps, routing, jobs, the attention list and the audit log."""

import inspect
import json
import re
import socket
import ssl
from threading import Lock
import time

from . import qb
from .auth import AccessError, User
from .hosts import bounded
from .models import ValidationError

PAGE = 50
PROXY_LATER = 'Proxy config and host checks arrive with sub-hosts. Until then, use evlet routes on the server.'
CHECK_SECONDS = 10
DNS = ('points here', 'may point here', 'points elsewhere', 'no A or AAAA record')


def certificate(host, timeout=5):
    """Whether the host serves a valid certificate on 443, and until when."""
    try:
        with socket.create_connection((host, 443), timeout=timeout) as raw, \
                ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
            return {'certificate': 'valid', 'expires': int(ssl.cert_time_to_seconds(tls.getpeercert()['notAfter']))}
    except (OSError, ValueError, KeyError):
        return {'certificate': 'missing', 'expires': None}


class System:
    def __init__(self, controls):
        self.controls = controls
        self.path, self.started = None, {}
        self.checked, self.check_lock = {}, Lock()
        # When this process started serving, for the System page.
        self.boot = time.time()

    def load(self, path):
        """The instance folder (instances/<name>) and the apps.lock this process started with."""
        if path is None:
            return
        from .instances import read_lock
        self.path, self.started = path, read_lock(path)['apps']

    def instance_name(self):
        return None if self.path is None else self.path.name

    def project_id(self):
        """The id in the project's project.json, or None outside a project or before it has one."""
        if self.path is None:
            return None
        from .instances import read_project
        try:
            record = read_project(self.path.parent.parent)
        except (OSError, ValueError):
            return None
        return record['id'] if record else None

    def project_mode(self):
        """"development" or "production" from the project's project.json, or None outside a project."""
        if self.path is None:
            return None
        from .instances import read_project
        try:
            record = read_project(self.path.parent.parent)
        except (OSError, ValueError):
            return None
        return record.get('mode', 'development') if record else None

    # ---------- system ----------

    def overview(self):
        """GET /api/_controls/system, for the System page: the runtime, the framework migration ledger and the
        backups on disk. Read only: migrating, backing up and restoring stay server-shell commands (docs/cli.md),
        so the page shows them as commands to copy."""
        import platform
        from . import framework
        with self.controls.database._connection() as connection:
            applied = {row['name']: row for row in connection.run(
                qb.select('evlet_framework_migrations', 'name', 'evlet_version', 'applied_at').order_by('position')).all()} \
                if connection.table_exists('evlet_framework_migrations') else {}
        steps = [{'name': step.name, 'summary': step.summary, 'applied_at': applied[step.name]['applied_at'] if step.name in applied else None,
                  'evlet_version': applied[step.name]['evlet_version'] if step.name in applied else None} for step in framework.STEPS]
        name = self.instance_name()
        return {'python': platform.python_version(), 'evlet': framework.version(), 'started': int(self.boot), 'mode': self.project_mode(),
                'instance': name, 'migrations': steps, 'backups': self.backups(),
                'commands': {'backup': f'evlet backup --instance {name}', 'migrate': f'evlet migrate {name} --plan --trust',
                             'ids': f'evlet ids check {name}', 'restore': f'evlet restore <backup> --instance {name}'} if name else None}

    def backups(self):
        """The backup sets in the instance's data/backups, newest first: name, time, bytes and the archive kept with it.
        None for an application without an instance folder (it has no evlet backup)."""
        if self.path is None:
            return None
        from .writes import files
        folder = self.path / 'data' / 'backups'
        if not folder.is_dir() or folder.is_symlink():
            return []
        result = []
        for main in folder.glob('*.sqlite3'):
            if not re.fullmatch(r'\d{8}T\d{6,12}Z\.sqlite3', main.name) or main.is_symlink():
                continue
            archive = next((kind for kind in ('files', 'sites') if (folder / f'{main.stem}-{kind}.tar.gz').is_file()), None)
            members = [item for item in files(main) if item.is_file()]
            if archive:
                members.append(folder / f'{main.stem}-{archive}.tar.gz')
            result.append({'name': main.name, 'at': int(main.stat().st_mtime), 'bytes': sum(item.stat().st_size for item in members),
                           'archive': archive, 'restore': f'evlet restore instances/{self.instance_name()}/data/backups/{main.name} --instance {self.instance_name()}'})
        return sorted(result, key=lambda row: row['name'], reverse=True)[:PAGE]

    def write_audit(self, actor, area, target, detail, before=None, after=None):
        with self.controls.database.transaction() as tx:
            self.controls.audit(tx.connection, actor, area, target, detail, before, after)

    # ---------- apps ----------

    def updates(self):
        """Per app: a newer source waiting to be migrated, and whether the server still runs an older one."""
        if self.path is None:
            return {}
        from .instances import read_lock
        from .packages import app_source, custom_sources, portable_lock_entry
        try:
            state = read_lock(self.path)
            locked, custom = state['apps'], custom_sources(self.path.parent.parent, self.path, state)
        except ValueError:
            return {}
        result = {}
        for name, entry in locked.items():
            entry = portable_lock_entry(name, entry)
            try:
                package = app_source(self.path.parent.parent, name, custom)
                update = None if package.locked() == entry else {'from': entry['version'], 'to': package.version, 'error': None}
            except (OSError, ValueError) as exc:
                update = {'from': entry['version'], 'to': None, 'error': str(exc)}
            started = self.started.get(name)
            result[name] = {'update': update, 'restart': started is not None and portable_lock_entry(name, started) != entry}
        return result

    def apps(self):
        rows = self.controls.routes.rows() if self.controls.routes else ()
        updates = self.updates()
        result = []
        for app in self.controls.apps:
            source = self.started.get(app['id'], {}).get('source') or f"apps/{app['id']}"
            frontends = [{'name': row.serves, 'path': row.path, 'host': row.host, 'realm': row.realm}
                         for row in rows if row.serves.startswith(app['id'] + '.')]
            result.append({key: app[key] for key in ('id', 'title', 'version', 'models', 'connectors', 'permissions', 'schedules')}
                          | {'source': source, 'frontends': frontends} | updates.get(app['id'], {'update': None, 'restart': False}))
        return result

    # ---------- routing ----------

    @staticmethod
    def proxy():
        """evlet proxy, when this release has it."""
        try:
            from .cli import proxy
        except ImportError:
            return None
        return proxy

    def routing(self):
        from .routing import PLANNED, RESERVED
        routes, proxy = self.controls.routes, self.proxy()
        subs = routes.sub_hosts()
        result = {
            'rows': [{'host': row.host, 'path': row.path, 'serves': row.serves, 'realm': row.realm, 'source': row.source, 'locked': row.locked}
                     for row in routes.rows()],
            'planned': ['/' + name for name, status in RESERVED.items() if status == PLANNED],
            'hosts': [{'host': host, 'primary': host == routes.primary, 'sub': host in subs, 'realm': routes.realm(host),
                       **({'data': True} if host in routes.data_hosts() else {})} for host in routes.hosts()],
            'primary': routes.primary, 'proxy': None, 'proxy_error': None if proxy else PROXY_LATER,
            'data_hosts': self.data_hosts(),
        }
        if proxy is not None:
            name = self.instance_name() or '<name>'
            try:
                trusted = self.controls.business.auth.trusted_proxies
                result['proxy'] = {'caddy': proxy.caddy(routes, routes.port, name, trusted), 'nginx': proxy.nginx(routes, routes.port, name, trusted)}
            except ValueError as exc:
                result['proxy_error'] = str(exc)
        return result

    def data_hosts(self):
        from .hosts import list_hosts
        return list_hosts(self.controls.business) if self.controls.business.live_routes is not None else []

    def data_host(self, actor, method, host, action, body):
        """/api/_controls/routing/hosts[/<host>[/check|/status]]: hosts kept as data (evlet.hosts), admins only.

        GET lists, POST adds {host, target}, DELETE removes, POST .../check checks DNS, POST .../status sets
        {status: "disabled" | "pending"}. Changes are audited. Returns the list."""
        from . import hosts
        if actor.role != 'admin':
            raise AccessError(403, 'Only admins change hosts.')
        business = self.controls.business
        if business.live_routes is None:
            raise AccessError(404, 'Route not found')
        try:
            if method == 'GET' and host is None:
                pass
            elif method == 'POST' and host is None:
                body = body if isinstance(body, dict) else {}
                hosts.add_host(business, str(body.get('host', '')).strip().lower(), body.get('target'), actor=actor.username)
            elif method == 'DELETE' and host and not action:
                hosts.remove_host(business, host, actor=actor.username)
            elif method == 'POST' and host and action == 'check':
                self._limit(actor)
                hosts.check_hosts(business, [host], actor=actor.username)
            elif method == 'POST' and host and action == 'status':
                hosts.set_host_status(business, host, (body or {}).get('status') if isinstance(body, dict) else None, actor=actor.username)
            else:
                raise AccessError(405, 'Method not allowed')
        except ValueError as exc:
            raise ValidationError({'host': str(exc)}) from None
        return {'items': self.data_hosts()}

    def _limit(self, actor):
        with self.check_lock:
            now = time.monotonic()
            if now - self.checked.get(actor.id, -CHECK_SECONDS) < CHECK_SECONDS:
                raise AccessError(429, 'Hosts were just checked. Try again in a few seconds.')
            self.checked[actor.id] = now

    def check_hosts(self, actor):
        """The evlet proxy --check DNS report per host, and the certificate of each host that points here."""
        proxy, routes = self.proxy(), self.controls.routes
        if proxy is None:
            raise AccessError(409, PROXY_LATER)
        self._limit(actor)
        options = {'resolve': bounded(socket.getaddrinfo)} if 'resolve' in inspect.signature(proxy.check).parameters else {}
        try:
            report, ok = proxy.check(routes, **options)
        except ValueError as exc:
            raise AccessError(409, str(exc)) from None
        lines, hosts = report.splitlines(), []
        for host in routes.hosts():
            line = next((item for item in lines if item.startswith(host + ' ') and item.endswith(DNS)), '')
            status = next((item for item in DNS if line.endswith(item)), None)
            records = line[len(host):len(line) - len(status)].strip() if status else ''
            found = {'host': host, 'records': '' if records == '-' else records, 'dns': status}
            # Behind NAT a host that may point here is checked too; its certificate shows whether it does.
            hosts.append(found | (certificate(host) if status in DNS[:2] else {'certificate': None, 'expires': None}))
        notes = [item for item in lines if not any(item.startswith(host + ' ') and item.endswith(DNS) for host in routes.hosts())]
        return {'hosts': hosts, 'notes': notes, 'ok': ok}

    # ---------- jobs ----------

    def queue(self):
        jobs = self.controls.business.jobs
        if jobs is None:
            raise AccessError(404, 'This instance has no background jobs.')
        return jobs

    def schedule_names(self):
        if self.controls.business.jobs is None:
            return []
        with self.controls.database._connection() as connection:
            if not connection.columns('evlet_schedules'):
                return []
            return [row[0] for row in connection.run(qb.select('evlet_schedules', 'name').order_by('name'))]

    def apply_schedule(self, name, active):
        """Pause or resume a schedule after its override is saved. A schedule that is gone has nothing to apply."""
        try:
            self.queue().set_schedule_active(name, active)
        except (AccessError, ValueError):
            pass

    def failed_jobs(self):
        if self.controls.business.jobs is None:
            return 0
        with self.controls.database._connection() as connection:
            return connection.run(qb.select('evlet_jobs', qb.count()).where(state='failed')).value()

    def jobs(self):
        jobs = self.controls.business.jobs
        if jobs is None:
            return {'available': False, 'schedules': [], 'jobs': []}
        owner = {name: app['id'] for app in self.controls.apps for name in app['schedules']}
        with self.controls.database._connection() as connection:
            rows = connection.run(qb.select(qb.table('evlet_schedules', 's'), 's.name', 's.task', 's.interval', 's.next_run', 's.enabled', 'c.expression', 'c.timezone')
                                  .join('evlet_calendar_schedules', qb.eq('c.name', qb.col('s.name')), alias='c', left=True)
                                  .where(qb.or_(qb.is_null('c.retired'), qb.eq('c.retired', 0))).order_by('s.name')).all()
            # Interval schedules an app stopped declaring are retired too.
            retired = {row[0] for row in connection.run(qb.select('evlet_app_schedules', 'name').where(retired=1)).all()} \
                if connection.table_exists('evlet_app_schedules') else set()
        rows = [row for row in rows if row['name'] not in retired]
        settings = self.controls.settings
        schedules = [{'name': row['name'], 'task': row['task'], 'every': None if row['expression'] else row['interval'],
                      'expression': row['expression'], 'timezone': row['timezone'], 'next_run': row['next_run'], 'active': bool(row['enabled']),
                      'paused': settings.get(f"schedule.{row['name']}.active") is False, 'app': owner.get(row['name'])} for row in rows]
        labels = {self.controls.registry.name_for(model): name for name, model in self.controls.models().items()}
        recent = [{**row, 'model': labels.get(row['model'], row['model'])} for row in jobs.recent()[:PAGE]]
        return {'available': True, 'schedules': schedules, 'jobs': recent}

    def set_schedule(self, actor, name, body):
        """Pause or resume: saved at once as the setting override schedule.<name>.active."""
        if not isinstance(body, dict) or set(body) != {'active'} or type(body['active']) is not bool:
            raise ValidationError({'active': 'Use true or false'})
        if name not in self.schedule_names():
            raise AccessError(404, 'Schedule not found')
        self.controls.save(actor, {'changes': [{'kind': 'setting', 'key': f'schedule.{name}.active', 'value': None if body['active'] else False}]})
        return self.jobs()

    def run_schedule(self, actor, name):
        """Run now: one job for the schedule's task, as the schedule would enqueue it."""
        jobs = self.queue()
        with self.controls.database.transaction() as tx:
            row = tx.connection.run(qb.select('evlet_schedules').where(name=name)).one()
            if row is None:
                raise AccessError(404, 'Schedule not found')
            if not row['enabled']:
                raise AccessError(409, f'{name} is paused. Resume it first.')
            model = self.controls.registry.models.get(row['model']) if row['model'] else None
            try:
                receipt = jobs.enqueue(tx, row['task'], json.loads(row['payload']), user=None if row['actor'] is None else User(row['actor'], '', ''),
                                       target=None if model is None else (model, row['record_id']))
            except ValueError as exc:
                raise AccessError(409, str(exc)) from None
            self.controls.audit(tx.connection, actor.username, 'Jobs', name, f'Run now · job #{receipt.id}')
        return {'job': receipt.id, **self.jobs()}

    def retry(self, actor, job_id):
        """Retry a failed job. It keeps its idempotency key."""
        try:
            self.queue().retry(job_id)
        except ValueError:
            raise AccessError(409, 'Only failed jobs can be retried.') from None
        self.write_audit(actor.username, 'Jobs', f'Job #{job_id}', 'Retried')
        return self.jobs()

    # ---------- attention ----------

    def attention(self, apps, failed):
        from .controls import SCHEDULE
        items = []
        add = lambda icon, page, title, text: items.append({'tone': 'amber', 'icon': icon, 'page': page, 'title': title, 'text': text})
        for app in apps:
            if app['update'] and app['update']['error']:
                add('package', 'apps', f"The {app['title']} app can't be read", app['update']['error'])
            elif app['update']:
                add('package', 'apps', f"{app['title']} {app['update']['to']} is waiting to be migrated",
                    f'Stop the server, then run evlet migrate {self.instance_name()} on the server. It takes a backup first.')
            elif app['restart']:
                add('package', 'apps', f"Restart the server to load the new {app['title']}",
                    f"The database is migrated. The server still runs {app['version']}, the version it started with.")
        for problem in self.controls.problems:
            kind, key, error = problem['kind'], problem['key'], problem['error']
            schedule = SCHEDULE.fullmatch(key) if kind == 'setting' else None
            if kind == 'perm' and key == 'all':
                add('lock', 'permissions', 'Every role but admin is denied', error)
            elif kind == 'perm':
                add('lock', 'permissions', f"No access for {key.replace('|', ' on ')} until this is fixed", error)
            elif kind == 'field':
                add('lock', 'models', f'{key} is read only for everyone until this is fixed', error)
            elif schedule:
                add('clock', 'overrides', f'The pause of {schedule[1]} no longer applies', error)
            elif kind == 'setting':
                add('lock', 'security', f'{key} uses its strictest value until this is fixed', error)
            elif problem.get('ignored'):
                add('layers', 'models', f'Part of the {key} layout is ignored', error)
            elif kind == 'naming' and error.startswith('Series '):
                add('hash', 'naming', f'A {key} naming series is skipped', error)
            else:
                add('layers', 'naming' if kind == 'naming' else 'models', f'The {key} {kind} override no longer applies. The app file is used.', error)
        reason = self.controls.business.settings.two_step_problem()
        if reason:
            roles = ', '.join(self.controls.business.settings.required_roles())
            add('lock', 'security', f'Two-step sign-in is unavailable for {roles}', reason)
        if failed:
            add('clock', 'jobs', f"{failed} job{'s' if failed != 1 else ''} failed", 'Retry them from Jobs once the cause is fixed.')
        return items

    # ---------- audit ----------

    def audit(self, query):
        """A page of the audit log, newest first: area, a search over who, what and the detail, and ids before a cursor."""
        area, text, before = query.get('area', ''), query.get('q', '').strip().lower(), query.get('before')
        if len(area) > 40:
            raise ValidationError({'area': 'Choose an area from the list.'})
        if len(text) > 100:
            raise ValidationError({'q': 'Search with at most 100 characters.'})
        query = qb.select('evlet_audit', 'id', 'at', 'actor', 'area', 'target', 'detail')
        if area:
            query = query.where(area=area)
        if text:
            query = query.where(qb.or_(qb.contains_ci('actor', text), qb.contains_ci('target', text), qb.contains_ci('detail', text)))
        if before is not None:
            if not re.fullmatch(r'[1-9][0-9]{0,18}', before) or int(before) > 2**63 - 1:
                raise ValidationError({'before': 'Use the next value from the previous page.'})
            query = query.where(qb.lt('id', int(before)))
        with self.controls.database._connection() as connection:
            rows = [dict(row) for row in connection.run(query.order_by('-id').limit(PAGE + 1))]
            areas = [row[0] for row in connection.run(qb.select('evlet_audit', 'area').distinct().order_by('area'))]
        return {'items': rows[:PAGE], 'next': rows[PAGE - 1]['id'] if len(rows) > PAGE else None, 'areas': areas}

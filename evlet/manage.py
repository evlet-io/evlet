"""The management channel: how the project endpoint reaches a running instance.

Loopback only, not behind a proxy, with the management token; 404 otherwise. Never reads or writes records.
See docs/operations/project-endpoint.md#the-management-channel.
"""

import base64
import hashlib
import hmac
import ipaddress
import json
from pathlib import Path
import re
from urllib.parse import parse_qs

from .auth import ADMINISTRATOR

PREFIX = '/_/manage/'  # evlet.app.MANAGE
ACTOR = 'project'
# Every route, as (method, path). The route-walk test checks that nothing else accepts the token.
ROUTES = (
    ('GET', 'health'), ('GET', 'version'), ('GET', 'lock'), ('GET', 'id'),
    ('GET', 'overrides'), ('POST', 'overrides'), ('GET', 'settings'), ('POST', 'settings'),
    ('GET', 'hosts'), ('GET', 'hosts/served'), ('POST', 'hosts/add'), ('POST', 'hosts/remove'), ('POST', 'hosts/check'),
    ('GET', 'sites'), ('GET', 'sites/files'), ('GET', 'sites/file'), ('GET', 'sites/releases'), ('POST', 'sites/files'),
    ('POST', 'sites/publish'), ('POST', 'sites/rollback'), ('POST', 'provision'), ('POST', 'signin-link'),
)
DEVELOPMENT_ONLY = {'overrides', 'settings'}
# In production these need the instance's setting sites.hosting, which its admin can turn off.
HOSTING = {('POST', 'sites/files'), ('POST', 'sites/publish'), ('POST', 'sites/rollback'), ('GET', 'sites/file')}
TOKEN = re.compile(r'[A-Za-z0-9_-]{32,128}')


def digest(token):
    return hashlib.sha256(token.encode('ascii')).hexdigest()


class Manage:
    """The channel of one instance: key is the path of control.key, mode() the project's mode, lock the apps.lock path."""

    def __init__(self, key, *, mode, lock):
        self.key, self.mode, self.lock = Path(key), mode, Path(lock)

    def authorized(self, scope):
        """Whether scope comes from loopback, directly, with this instance's token."""
        headers = dict(scope.get('headers') or ())
        if b'forwarded' in headers or b'x-forwarded-for' in headers:
            return False
        try:
            if not ipaddress.ip_address((scope.get('client') or ('',))[0]).is_loopback:
                return False
        except ValueError:
            return False
        sent = headers.get(b'authorization', b'').decode('latin-1')
        if not sent.startswith('Bearer ') or not TOKEN.fullmatch(sent[7:]):
            return False
        try:
            stored = self.key.read_text(encoding='ascii').strip()
        except (OSError, UnicodeError):
            return False
        return hmac.compare_digest(stored, digest(sent[7:]))

    def dispatch(self, application, scope, body):
        from .app import HTTPError
        from .auth import AccessError
        route = (scope['method'], scope['path'].removeprefix(PREFIX))
        if application.business is None or not self.authorized(scope) or route not in ROUTES:
            raise HTTPError(404, 'Route not found')
        if route[0] == 'POST' and route[1] in DEVELOPMENT_ONLY and self.mode() != 'development':
            raise AccessError(403, 'Not available in production')
        if route in HOSTING and self.mode() != 'development':
            application.business.controls.refresh()
            if not application.business.controls.settings['sites.hosting']:
                raise AccessError(403, "Not available in production: this instance keeps its sites to itself (Controls, sites.hosting)")
        query = {key: values[0] for key, values in parse_qs(scope.get('query_string', b'').decode('ascii', 'replace')).items()}
        try:
            return 200, getattr(self, 'do_' + route[0].lower() + '_' + route[1].replace('/', '_').replace('-', '_'))(application.business, body or {}, query), []
        except (ValueError, LookupError) as exc:
            from .models import ValidationError
            if isinstance(exc, ValidationError):
                raise
            raise HTTPError(422, str(exc)) from None

    # ---------- reads ----------

    def do_get_health(self, business, body, query):
        business.database.check()
        return {'status': 'ok'}

    def do_get_version(self, business, body, query):
        from .framework import state
        return state()

    def do_get_lock(self, business, body, query):
        try:
            return json.loads(self.lock.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {'apps': {}}

    def do_get_id(self, business, body, query):
        from .framework import instance_identity
        with business.database._connection() as connection:
            identity = instance_identity(connection)
        return {**(identity or {}), 'project': business.controls.system.project_id(), 'mode': self.mode()}

    def do_get_overrides(self, business, body, query):
        return business.controls.overrides()

    def do_get_settings(self, business, body, query):
        settings = business.settings
        return {'apps': {app: settings.shared(app) for app in sorted(settings.apps) if settings.apps[app]['settings'] is not None}}

    def do_get_hosts(self, business, body, query):
        from .hosts import list_hosts
        return {'hosts': list_hosts(business)}

    def do_get_hosts_served(self, business, body, query):
        """The hosts this instance serves now, for the endpoint's Caddy routes.

        Uses the same route table as /_/tls-allowed, so the two never disagree."""
        if business.live_routes is not None:
            business.live_routes.refresh()  # one indexed read: a host made active a moment ago is listed now
        routes = business.routes
        if not routes.primary:
            return {'hosts': []}
        subs = set(routes.sub_hosts())
        return {'hosts': [{'host': host, 'sub': host in subs, 'public': routes.public(host)} for host in routes.hosts()]}

    def do_get_sites(self, business, body, query):
        from .sites import list_sites
        return {'sites': list_sites(business)}

    def do_get_sites_files(self, business, body, query):
        from .sites import list_files
        return {'site': query.get('site', ''), 'files': list_files(business, query.get('site', ''))}

    def do_get_sites_file(self, business, body, query):
        from .sites import file_text, read_file
        path = text(query, 'path')
        return file_text(path, read_file(business, text(query, 'site'), path, release=query.get('release') or None))

    def do_get_sites_releases(self, business, body, query):
        from .sites import list_releases
        return {'site': query.get('site', ''), 'releases': list_releases(business, query.get('site', ''))}

    # ---------- writes, audited as `project` ----------

    def do_post_overrides(self, business, body, query):
        return business.controls.save(project_user(), body)

    def do_post_settings(self, business, body, query):
        app = body.get('app')
        if not isinstance(app, str) or app not in business.settings.apps:
            raise ValueError('Name an app with settings')
        return business.settings.save_app(project_user(), app, {'values': body.get('values')})

    def do_post_hosts_add(self, business, body, query):
        from .hosts import add_host, check_hosts
        host, target = text(body, 'host'), text(body, 'target')
        add_host(business, host, target, actor=ACTOR)
        return {'host': check_hosts(business, [host], actor=ACTOR)[0]}

    def do_post_hosts_remove(self, business, body, query):
        from .hosts import remove_host
        remove_host(business, text(body, 'host'), actor=ACTOR)
        return {'removed': body['host']}

    def do_post_hosts_check(self, business, body, query):
        from .hosts import check_hosts
        hosts = body.get('hosts')
        if hosts is not None and (not isinstance(hosts, list) or not all(isinstance(item, str) for item in hosts)):
            raise ValueError('hosts is a list of host names')
        return {'hosts': check_hosts(business, hosts or None, actor=ACTOR)}

    def do_post_sites_files(self, business, body, query):
        from .sites import delete_file, write_files
        site, files, remove = text(body, 'site'), body.get('files') or {}, body.get('delete') or []
        if not isinstance(files, dict) or not isinstance(remove, list) or not files and not remove:
            raise ValueError('Send files as {path: base64 content} and/or delete as a list of paths')
        try:
            contents = {path: base64.b64decode(value, validate=True) for path, value in files.items() if isinstance(value, str)}
        except ValueError:
            raise ValueError('Each file is base64 encoded') from None
        if len(contents) != len(files):
            raise ValueError('Each file is base64 encoded')
        written = write_files(business, site, contents, actor=actor(body)) if contents else []
        for path in remove:
            delete_file(business, site, text({'path': path}, 'path'), actor=actor(body))
        return {'site': site, 'written': written, 'deleted': remove}

    def do_post_sites_publish(self, business, body, query):
        from .sites import publish
        return publish(business, text(body, 'site'), actor=actor(body), note=body.get('note') or '')

    def do_post_sites_rollback(self, business, body, query):
        from .sites import rollback
        return rollback(business, text(body, 'site'), body.get('release') or None, actor=actor(body))


    # ---------- a new instance, until its owner has chosen a password (docs/operations/project-endpoint.md) ----------

    def do_post_provision(self, business, body, query):
        """The owner's email address, and a first website published on its own host. Refused once the owner has signed in."""
        from .controls import set_email_from_shell
        from .sites import create_site, publish
        require_new_owner(business)
        if body.get('email'):
            set_email_from_shell(Path(business.database.path), ADMINISTRATOR, text(body, 'email'))
        business.controls.save(project_user(), {'changes': [{'kind': 'setting', 'key': 'sites.hosting', 'value': True}]})
        host = None
        if body.get('host'):
            site = text(body, 'site')
            # Its forms may call the public endpoints that the installed apps offer to websites (ApiScope).
            create_site(business, site, actor=ACTOR, routing='pages', api=business.routes.api_scopes())
            self.do_post_sites_files(business, {'site': site, 'files': body.get('files')}, query)
            publish(business, site, actor=ACTOR, note='First website')
            host = self.do_post_hosts_add(business, {'host': body['host'], 'target': site}, query)['host']
        return {'host': host}

    def do_post_signin_link(self, business, body, query):
        """A one-time link that signs the owner in to choose their first password."""
        from .app import SIGN_IN
        from .devlink import SIGN_IN_MINUTES, issue
        require_new_owner(business)
        routes = business.routes
        origin = f'https://{routes.primary}' if routes.primary else f'http://127.0.0.1:{routes.port}'
        token, _ = issue(business.database, ADMINISTRATOR, minutes=SIGN_IN_MINUTES)
        with business.database.transaction() as tx:
            business.controls.audit(tx.connection, ACTOR, 'Users', ADMINISTRATOR, 'Made a first sign-in link', None, {'minutes': SIGN_IN_MINUTES})
        return {'link': f'{origin}{SIGN_IN}?token={token}', 'minutes': SIGN_IN_MINUTES}


def require_new_owner(business):
    """Refuse once the built-in Administrator has a password: from then on the instance belongs to its owner."""
    from . import qb
    with business.database._connection() as connection:
        row = connection.run(qb.select('evlet_users', 'password').where(username=ADMINISTRATOR, role='admin', active=1)).one()
    if row is None or row['password'] != '':
        raise ValueError('The owner of this instance has already chosen a password')


def project_user():
    """Who a management write is: the project, with the admin role, and no account (its id is 0)."""
    from .auth import User
    return User(0, ACTOR, 'admin', system=ACTOR)


def actor(body):
    """Who the audit names for a site change: the project, and the person at the hosting service it acts for."""
    return f"{ACTOR} ({text(body, 'by')})" if body.get('by') else ACTOR


def text(body, key):
    value = body.get(key)
    if not isinstance(value, str) or not value or len(value) > 500:
        raise ValueError(f'Send {key}')
    return value

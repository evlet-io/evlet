"""An instance's routes.py at start-up and the evlet routes, proxy and link-user commands that read it."""

import re

import pytest

from evlet.cli import proxy
from evlet.cli.install import install
from evlet.cli.main import main
from evlet.instances import load_runtime
from support import http
from support_web import page_config as config, runtime


ROUTES = '''HOST           PATH        SERVES           SIGN-IN   SOURCE
erp.acme.com   /controls   evlet.controls   control   locked
erp.acme.com   /settings   evlet.settings   desk      locked
erp.acme.com   /app        evlet.desk       desk      locked
erp.acme.com   /reports    evlet.reports    desk      locked
erp.acme.com   /login      evlet.login      public    locked
erp.acme.com   /assets     evlet.assets     public    locked
erp.acme.com   /health     evlet.health     public    locked
erp.acme.com   /api/*      evlet.api        desk      locked
erp.acme.com   /           evlet.desk       desk      framework
'''


def test_instance_routes_py_resolves_on_start_and_prints_with_evlet_routes(project, capsys, tmp_path):
    install(project, 'acme', app_name='notes', trust=True)
    instance = project / 'instances/acme'
    main(['routes', 'acme', '--project', str(project)])
    assert '/docs       evlet.docs       desk      framework' in capsys.readouterr().out
    (instance / 'routes.py').write_text('from evlet import Host, ControlsAccess\n\n'
                                        'primary = Host("erp.acme.com")\ncontrols = ControlsAccess(allow_ips=("10.0.0.0/8",))\n')
    main(['routes', 'acme', '--project', str(project)])
    assert capsys.readouterr().out == ROUTES
    application = runtime(project)
    try:
        auth = application.business.auth
        assert auth.origins == set(application.routes.origins()) == {'https://erp.acme.com'} and auth.secure_cookies
        assert auth.hosts == {value.encode() for value in application.routes.authorities()}
        assert application.routes.controls.allow_ips == ('10.0.0.0/8',)
        host = {b'host': b'erp.acme.com', b'origin': b'https://erp.acme.com'}
        assert http(application, 'GET', '/api/auth/session', headers=host)[1]['application']['docs'] is None
        assert http(application, 'GET', '/docs', headers=host)[0] == 404
        assert http(application, 'GET', '/', headers={b'host': b'127.0.0.1:8000'})[0] == 403
    finally:
        application.database.close()
    with pytest.raises(ValueError, match='Development serving requires a local instance'):
        load_runtime(project, 'acme', development=True)
    with pytest.raises(SystemExit) as exit:
        main(['dev', '--instance', 'acme', '--project', str(project)])
    assert exit.value.code == 1 and 'Development serving requires a local instance' in capsys.readouterr().err
    (instance / 'routes.py').unlink()
    with pytest.raises(ValueError, match='Configure an HTTPS domain'):
        load_runtime(project, 'acme', public=True)
    with pytest.raises(SystemExit):
        main(['serve', 'acme', '--host', '0.0.0.0', '--project', str(project)])
    assert 'Configure an HTTPS domain' in capsys.readouterr().err
    (instance / 'routes.py').write_text('from evlet import Host\nprimary = Host("erp.acme.com")\n')
    config = instance / 'config.py'
    config.write_text(config.read_text().replace('domain=None', 'domain="www.acme.com"'))
    with pytest.raises(ValueError, match='sets domain www.acme.com but instances/acme/routes.py sets primary erp.acme.com'):
        runtime(project)
    (instance / 'routes.py').write_text('from evlet import Host\nprimay = Host("www.acme.com")\n')
    with pytest.raises(ValueError, match="instances/acme/routes.py: unknown name 'primay'"):
        runtime(project)
    # routes.py must be a regular file inside the instance.
    (instance / 'routes.py').unlink()
    (tmp_path / 'routes.py').write_text('paths = {}\n')
    (instance / 'routes.py').symlink_to(tmp_path / 'routes.py')
    with pytest.raises(ValueError, match='symbolic link: routes.py'):
        runtime(project)


def test_instance_app_frontend_on_a_reserved_path_fails_boot(project):
    package = project / 'apps/notes/notes'
    hooks = package / 'hooks.py'
    hooks.write_text('from evlet import Frontend\n' + hooks.read_text().replace('migrations=migrations)', 'migrations=migrations, frontends=(Frontend("settings", path="/settings"),))'))
    with pytest.raises(ValueError, match='^notes.settings wants /settings on localhost, which is reserved for the framework. Move it in instances/acme/routes.py.$'):
        install(project, 'acme', app_name='notes', trust=True)


PORTAL_ROUTES = '''HOST              PATH        SERVES                 SIGN-IN   SOURCE
erp.acme.com      /controls   evlet.controls         control   locked
erp.acme.com      /settings   evlet.settings         desk      locked
erp.acme.com      /app        evlet.desk             desk      locked
erp.acme.com      /reports    evlet.reports          desk      locked
erp.acme.com      /login      evlet.login            public    locked
erp.acme.com      /assets     evlet.assets           public    locked
erp.acme.com      /health     evlet.health           public    locked
erp.acme.com      /api/*      evlet.api              desk      locked
erp.acme.com      /board      notes.board            desk      app notes
erp.acme.com      /           -> /board              desk      routes.py
portal.acme.com   /           notes.portal           portal    routes.py
portal.acme.com   /api/*      notes.items (scoped)   portal    routes.py
'''

CADDY = '''# Evlet reads client addresses from X-Forwarded-For only from trusted proxies. Add this line to Instance(...)
# in instances/acme/config.py, then restart Evlet:
#     trusted_proxies=("127.0.0.1", "::1"),

{
\tservers :443 {
\t\tstrict_sni_host on
\t}
}

erp.acme.com {
\t@internal {
\t\tpath /_/*
\t\tnot path /_/mcp /_/oauth/authorize /_/oauth/token /_/oauth/register /_/oauth/revoke /_/mail/callback /_/mail/continue.js /_/oidc/start /_/oidc/callback /_/oidc/finish /_/signin
\t}
\trespond @internal 404
\theader Strict-Transport-Security "max-age=31536000"
\treverse_proxy 127.0.0.1:8000
}

portal.acme.com {
\t@internal {
\t\tpath /_/*
\t\tnot path /_/mcp /_/oauth/authorize /_/oauth/token /_/oauth/register /_/oauth/revoke /_/mail/callback /_/mail/continue.js /_/oidc/start /_/oidc/callback /_/oidc/finish /_/signin
\t}
\trespond @internal 404
\t@primary_only path_regexp (?i)^/(controls|docs)(/|$)
\trespond @primary_only 404
\theader Strict-Transport-Security "max-age=31536000"
\treverse_proxy 127.0.0.1:8000
}
'''


def write_portal(project):
    package = project / 'apps/notes/notes'
    (package / 'frontends.py').write_text('from evlet import Frontend\n\nboard = Frontend("board", path="/board", title="Board")\n'
                                          'portal = Frontend("portal", kind="static", dist="portal/dist", path="/portal", auth="portal")\n')
    hooks = package / 'hooks.py'
    hooks.write_text(hooks.read_text().replace('from .migrations import migrations', 'from .migrations import migrations\nfrom .frontends import board, portal')
                     .replace('migrations=migrations)', 'migrations=migrations, frontends=(board, portal))'))
    (package / 'portal/dist').mkdir(parents=True)
    (package / 'portal/dist/index.html').write_text('<html><head></head><body>Notes portal</body></html>')
    frontends = package / 'frontends.py'
    frontends.write_text(frontends.read_text().replace('auth="portal")', 'auth="portal", api=("notes.items",))'))
    hooks = package / 'hooks.py'
    hooks.write_text('from evlet import ApiScope\n' + hooks.read_text().replace('frontends=(board, portal))', 'frontends=(board, portal), api_scopes=(ApiScope("items", models=models),))'))
    (project / 'instances/acme/routes.py').write_text('from evlet import Host\nfrom notes.frontends import board, portal\n\n'
                                                       'primary = Host("erp.acme.com", root=board)\nhosts = (Host("portal.acme.com", root=portal),)\n')


def test_routes_proxy_and_link_user_commands(project, capsys, tmp_path, hashed):
    write_portal(project)
    install(project, 'acme', app_name='notes', trust=True)
    main(['routes', 'acme', '--project', str(project)])
    assert capsys.readouterr().out == PORTAL_ROUTES
    main(['proxy', 'acme', '--caddy', '--project', str(project)])
    assert capsys.readouterr().out == CADDY
    main(['proxy', 'acme', '--nginx', '--project', str(project)])
    nginx = capsys.readouterr().out
    assert nginx.count('location ~* ^/(controls|docs)(/|$) { return 404; }') == 1 and 'server_name erp.acme.com portal.acme.com;' in nginx
    assert nginx.count('location ^~ /_/ { return 404; }') == 2 and 'proxy_http_version 1.1;' in nginx and 'proxy_read_timeout 3600s;' in nginx
    assert 'trusted_proxies' in nginx
    target = tmp_path / 'Caddyfile'
    main(['proxy', 'acme', '--caddy', '--write', str(target), '--project', str(project)])
    out = capsys.readouterr().out
    assert target.read_text() == CADDY and 'Reload the proxy yourself' in out
    assert 'Add this line to Instance(...) in instances/acme/config.py, then run evlet restart acme:\n    trusted_proxies=("127.0.0.1", "::1"),' in out
    assert target.stat().st_mode & 0o777 == 0o644
    with pytest.raises(SystemExit):
        main(['proxy', 'acme', '--caddy', '--port', '70000', '--project', str(project)])
    assert 'port between 1 and 65535' in capsys.readouterr().err
    application = runtime(project)
    try:
        report, ok = proxy.check(application.routes, ['203.0.113.5'], resolve=lambda host, port, proto: [(0, 0, 0, '', ('203.0.113.5' if host == 'erp.acme.com' else '198.51.100.7', 0))])
        # This server has no public address, so a record elsewhere warns and setup goes on.
        assert ok and re.search(r'erp\.acme\.com +203\.0\.113\.5 +points here', report) and re.search(r'portal\.acme\.com +198\.51\.100\.7 +may point here', report)
        assert 'portal.acme.com points at 198.51.100.7. If that is not this server, fix its A record. Ports 80 and 443 must be open.' in report
        # It stops only for a host without a record.
        assert not proxy.check(application.routes, ['203.0.113.5'], resolve=lambda *args, **kwargs: [])[1]
        assert proxy.check(application.routes, ['203.0.113.5'], resolve=lambda *args, **kwargs: [(0, 0, 0, '', ('203.0.113.5', 0))])[1]
        status, page, _ = http(application, 'GET', '/anything', headers={b'host': b'portal.acme.com'})
        assert status == 200 and b'Notes portal' in page and config(page)['realm'] == 'portal'
        assert http(application, 'GET', '/controls', headers={b'host': b'portal.acme.com'})[0] == 404
        primary = {b'host': b'erp.acme.com'}
        status, _, headers = http(application, 'GET', '/', headers=primary)
        assert status == 302 and headers[b'location'] == b'/board'
        assert http(application, 'GET', '/board/unknown', headers=primary)[0] == 404
        assert http(application, 'GET', '/portal', headers=primary)[0] == 404
        status, page, _ = http(application, 'GET', '/board/notesitem/new', headers=primary)
        assert status == 200 and config(page)['frontend'] == 'notes.board' and config(page)['base'] == '/board'
        from notes.models import NotesItem
        item = application.database.create(NotesItem, title='First')
        with application.database.transaction() as tx:
            tx.connection.execute('INSERT INTO evlet_users(username,password,role) VALUES (?,?,?) ON CONFLICT(username) DO UPDATE SET password=excluded.password', ('buyer', hashed, 'portal'))
    finally:
        application.database.close()
    main(['link-user', 'acme', 'buyer', 'notesitem', str(item.id), '--project', str(project)])
    assert capsys.readouterr().out == f'Linked buyer to notesitem {item.id}\n'
    with pytest.raises(SystemExit):
        main(['link-user', 'acme', 'nobody', 'notesitem', str(item.id), '--project', str(project)])
    assert 'No account named nobody' in capsys.readouterr().err
    application = runtime(project)
    try:
        assert application.business.auth.user_links(2) == (('notesitem', item.id),)
    finally:
        application.database.close()
    main(['link-user', 'acme', 'buyer', 'notesitem', str(item.id), '--remove', '--project', str(project)])
    assert capsys.readouterr().out.startswith('Unlinked buyer')

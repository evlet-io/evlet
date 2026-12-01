"""evlet host add/remove/list, safe edits of routes.py, and the host evlet install offers for a suggested_host."""

import functools
import re
import shutil

import pytest

from evlet.cli import hosts, proxy, site
from evlet.cli.instance import set_domain
from evlet.cli.main import main
from support import http
from support_cli import copy_project, new_project, runtime, template, write_site


def site_on_a_domain(root):
    write_site(root)
    set_domain(root, 'acme', 'erp.acme.com')


@pytest.fixture
def dns(monkeypatch):
    monkeypatch.setattr(proxy, 'check', functools.partial(proxy.check, resolve=lambda host, port, proto: [(0, 0, 0, '', ('203.0.113.7', 443))]))
    monkeypatch.setattr(site, 'site_answers', lambda host: f'https://{host} answers (status 200).')


@pytest.fixture
def web(tmp_path, dns):
    """The notes app with a static site that suggests the host www, on the instance acme with the domain erp.acme.com."""
    return new_project(tmp_path / 'project', prepare=site_on_a_domain)


@pytest.fixture(scope='module')
def _served(tmp_path_factory):
    return template(tmp_path_factory, 'served', prepare=site_on_a_domain, install=True)


@pytest.fixture
def served(tmp_path, dns, _served):
    """web, with notes installed and no host taken."""
    return copy_project(_served, tmp_path / 'project')


def routes_text(root):
    return (root / 'instances/acme/routes.py').read_text()


def test_install_with_yes_takes_the_suggested_host_and_serves_the_site_on_it(web, capsys):
    main(['install', 'notes', '--instance', 'acme', '--trust', '--yes', '--project', str(web)])
    out = capsys.readouterr().out
    assert routes_text(web) == 'from evlet import Host\n\nhosts = (\n    Host("www.erp.acme.com", root="notes.www"),\n)\n'
    assert 'Added www.erp.acme.com to instances/acme/routes.py, served by notes.www' in out
    assert 'Next: evlet host add acme www.erp.acme.com --root notes.www --apply' in out
    app = runtime(web)
    try:
        assert app.routes.public('www.erp.acme.com')
        status, page, _ = http(app, 'GET', '/about/', headers={b'host': b'www.erp.acme.com'})
        assert status == 200 and b'About' in page and b'evlet-config' not in page
    finally:
        app.database.close()
    # Already served: nothing more to offer.
    assert hosts.suggest(web, 'acme', {'notes'}, yes=True) == []


def test_install_without_a_terminal_prints_the_command_and_no_host_skips_it(web, capsys):
    main(['install', 'notes', '--instance', 'acme', '--trust', '--project', str(web)])
    assert ('notes.www suggests the host www.erp.acme.com. Serve it with: evlet host add acme www.erp.acme.com --root notes.www'
            in capsys.readouterr().out)
    assert not (web / 'instances/acme/routes.py').exists()
    main(['install', 'notes', '--instance', 'acme', '--trust', '--no-host', '--project', str(web)])
    assert 'suggests' not in capsys.readouterr().out
    questions = []
    assert hosts.suggest(web, 'acme', {'notes'}, ask=lambda text: questions.append(text) or 'no') == []
    assert 'Press Enter for www.erp.acme.com' in questions[0] and not (web / 'instances/acme/routes.py').exists()
    assert hosts.suggest(web, 'acme', {'notes'}, ask=lambda text: 'acme.example') == ['acme.example']
    assert 'Host("acme.example", root="notes.www")' in routes_text(web)


def test_routes_py_edits_append_keep_the_rest_and_refuse_what_they_cannot_merge(tmp_path):
    path = tmp_path / 'acme'
    path.mkdir()
    target = path / 'routes.py'
    target.write_text('"""Acme routes."""\nfrom evlet import Docs\nfrom crm.frontends import portal\n\ndocs = Docs(enabled=False)\n')
    assert hosts.add_host_line(path, 'www.acme.com', 'site.www')
    assert target.read_text() == ('"""Acme routes."""\nfrom evlet import Docs\nfrom crm.frontends import portal\nfrom evlet import Host\n\n'
                                  'docs = Docs(enabled=False)\n\nhosts = (\n    Host("www.acme.com", root="site.www"),\n)\n')
    assert not hosts.add_host_line(path, 'www.acme.com', 'site.www')
    with pytest.raises(ValueError, match='already serves www.acme.com with root site.www'):
        hosts.add_host_line(path, 'www.acme.com', 'site.other')
    target.write_text(target.read_text().replace('    Host("www.acme.com", root="site.www"),\n',
                                                 '    Host("portal.acme.com", root=portal, also_on_primary=True),\n'
                                                 '    Host("www.acme.com", root="site.www"),\n'))
    assert hosts.add_host_line(path, 'docs.acme.com', 'site.docs')
    text = target.read_text()
    assert text.count('from evlet import Host') == 1 and 'Host("portal.acme.com", root=portal, also_on_primary=True),\n    Host("www.acme.com"' in text
    assert text.endswith('    Host("docs.acme.com", root="site.docs"),\n)\n')
    assert hosts.remove_host_line(path, 'www.acme.com') and not hosts.remove_host_line(path, 'www.acme.com')
    assert 'www.acme.com' not in target.read_text() and 'docs.acme.com' in target.read_text()
    for hand_edited in ('hosts = make_hosts()\n', 'hosts = ()\nhosts += (Host("a.acme.com"),)\n', 'hosts = (\n    Host("a.acme.com", root="x.y"),  # ours\n)\n',
                        'hosts = (*OTHER, Host("a.acme.com"))\n', 'if True:\n    hosts = ()\n'):
        target.write_text('from evlet import Host\n' + hand_edited)
        with pytest.raises(ValueError, match='cannot change safely. Edit it yourself: add Host\\("b.acme.com", root="x.y"\\)'):
            hosts.add_host_line(path, 'b.acme.com', 'x.y')
        assert target.read_text() == 'from evlet import Host\n' + hand_edited
    target.unlink()
    assert not hosts.remove_host_line(path, 'www.acme.com')


def test_host_add_checks_dns_writes_caddy_and_applies_with_sudo(served, capsys, monkeypatch, tmp_path):
    command = ['host', 'add', 'acme', 'www.acme.com', '--root', 'notes.www', '--project', str(served)]
    main(command)
    out = capsys.readouterr().out
    assert re.search(r'www\.acme\.com +203\.0\.113\.7 ', out) and 'Host("www.acme.com", root="notes.www")' in routes_text(served)
    caddy = (served / 'deploy/evlet-acme.caddy').read_text()
    assert 'www.acme.com {' in caddy and 'erp.acme.com {' in caddy and '@primary_only' not in caddy and 'strict_sni_host' not in caddy
    assert 'strict_sni_host on' in (served / 'deploy/evlet-global.caddy').read_text()
    assert 'sudo systemctl restart evlet-acme' in out and 'sudo systemctl reload caddy' in out and 'Or run the same command again with --apply' in out
    # --apply runs the same steps, each shown first.
    monkeypatch.setattr(shutil, 'which', lambda name: '/usr/bin/' + name)
    caddyfile = tmp_path / 'Caddyfile'
    caddyfile.write_text('import /etc/caddy/evlet-global.caddy\nimport /etc/caddy/evlet-acme.caddy\n')
    monkeypatch.setattr(site, 'CADDYFILE', str(caddyfile))
    ran = []
    monkeypatch.setattr(site.subprocess, 'run', lambda args, **values: ran.append(args))
    main(command + ['--apply'])
    out = capsys.readouterr().out
    assert 'already serves www.acme.com with notes.www' in out and 'https://www.acme.com answers' in out
    assert ['sudo', 'systemctl', 'restart', 'evlet-acme'] in ran and ran[-1] == ['sudo', 'systemctl', 'reload', 'caddy']
    assert out.count('$ sudo') == len(ran)
    main(['host', 'list', 'acme', '--project', str(served)])
    listed = capsys.readouterr().out.splitlines()
    assert listed[1].split() == ['erp.acme.com', 'evlet.desk', 'desk'] and listed[2].split() == ['www.acme.com', 'notes.www', 'public']
    main(['host', 'remove', 'acme', 'www.acme.com', '--routes-only', '--project', str(served)])
    assert 'Restart the instance to stop serving it: evlet restart acme' in capsys.readouterr().out and 'www.acme.com' not in routes_text(served)
    with pytest.raises(SystemExit):
        main(['host', 'remove', 'acme', 'www.acme.com', '--project', str(served)])
    assert 'does not list www.acme.com' in capsys.readouterr().err


@pytest.mark.parametrize('host, root, message', [
    ('www.acme.com', 'notes.missing', 'not a frontend of an installed app'),
    ('erp.acme.com', 'notes.www', 'primary host'),
    ('shop.localhost', 'notes.www', 'public lowercase hostname'),
    ('WWW.acme.com', 'notes.www', 'public lowercase hostname'),
    ('www.acme.com', 'notes.www', 'no usable A or AAAA record'),
])
def test_host_add_refuses_before_writing(served, capsys, monkeypatch, host, root, message):
    if message.startswith('no usable'):
        monkeypatch.setattr(proxy, 'check', functools.partial(proxy.check, resolve=lambda *args, **kwargs: []))
    with pytest.raises(SystemExit):
        main(['host', 'add', 'acme', host, '--root', root, '--project', str(served)])
    assert message in capsys.readouterr().err
    assert not (served / 'instances/acme/routes.py').exists() and not (served / 'deploy').exists()


def test_with_on_demand_tls_host_add_changes_only_routes_py(served, capsys):
    main(['host', 'add', 'acme', 'www.acme.com', '--root', 'notes.www', '--routes-only', '--project', str(served)])
    out = capsys.readouterr().out
    assert 'on-demand TLS' in out and 'evlet restart acme' in out and not (served / 'deploy').exists()
    with pytest.raises(SystemExit):
        main(['host', 'add', 'acme', 'www.acme.com', '--root', 'notes.www', '--routes-only', '--apply', '--project', str(served)])


def test_a_routes_py_that_no_longer_starts_is_put_back(served):
    target = served / 'instances/acme/routes.py'
    target.write_text('from evlet import Host\n\nhosts = ()\n')
    with pytest.raises(ValueError):
        hosts._checked(served, 'acme', lambda: hosts.add_host_line(served / 'instances/acme', 'www.acme.com', 'notes.nothing'))
    assert target.read_text() == 'from evlet import Host\n\nhosts = ()\n'

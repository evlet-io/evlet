"""The route table: reserved paths, clashes, routes.py names, host matching, redirects, origins and the printed table."""

import dataclasses
import re

import pytest

from evlet import AppDefinition, ControlsAccess, Docs, Frontend, Host, Instance
from evlet.routing import RESERVED, host_name, reserved, resolve_routes


def app(name, *frontends):
    return name, AppDefinition(frontends=frontends)


def test_two_apps_with_the_same_default_path_fail_naming_both():
    with pytest.raises(ValueError, match=r'^crm\.portal and sales\.portal both want /portal on erp\.acme\.com\. Move one in instances/acme/routes\.py\.$'):
        resolve_routes([app('crm', Frontend('portal', path='/portal')), app('sales', Frontend('portal', path='/portal'))],
                       Instance('acme', domain='erp.acme.com'))


@pytest.mark.parametrize('path', ['/app', '/api', '/docs', '/controls', '/settings', '/reports', '/report', '/kb', '/files', '/ws'])
def test_frontend_on_a_reserved_path_fails(path):
    with pytest.raises(ValueError, match=f'^crm.crm wants {re.escape(path)} on localhost, which is reserved for the framework. Move it in instances/acme/routes.py.$'):
        resolve_routes([app('crm', Frontend('crm', path=path))], Instance('acme'))
    for invalid in ('/_internal', '/.well-known', '/API'):
        with pytest.raises(ValueError, match='one-segment default path'):
            Frontend('crm', path=invalid)


def test_reserved_paths_match_per_segment_and_ignore_case():
    assert reserved('/API/x') == reserved('/api') == 'locked'
    assert reserved('/Docs/topic') == 'framework' and reserved('/search') == 'reserved'
    assert reserved('/_/mcp') == reserved('/_anything') == 'locked'
    assert reserved('/apis') is None and reserved('/applications') is None and reserved('/crm') is None
    assert 'controls' in RESERVED and 'reports' in RESERVED
    with pytest.raises(TypeError):
        RESERVED['crm'] = 'locked'
    resolve_routes([app('crm', Frontend('apis', path='/apis'))])


def test_routes_py_moves_frontends_and_redirects_the_root():
    crm, portal = Frontend('crm', path='/crm'), Frontend('portal', path='/portal', auth='portal')
    table = resolve_routes([app('crm', crm, portal)], Instance('acme'), {'primary': Host('erp.acme.com', root=crm), 'paths': {crm: '/sales'}})
    assert [(row.path, row.serves, row.source) for row in table.rows()[-3:]] == [
        ('/sales', 'crm.crm', 'routes.py'), ('/portal', 'crm.portal', 'app crm'), ('/', '-> /sales', 'routes.py')]
    assert table.match(b'erp.acme.com', '/sales/deals') == ('crm.crm', '/sales', '/deals')
    assert table.match(b'erp.acme.com', '/crm') == ('evlet.desk', '/', '/crm')
    assert table.match(b'erp.acme.com:443', '/crm') is None and table.authorities() == ('erp.acme.com',)
    assert table.match(b'portal.acme.com', '/sales') is None
    assert table.redirect(b'erp.acme.com', '/') == '/sales' and table.redirect(b'erp.acme.com', '/x') is None
    assert table.origins() == ('https://erp.acme.com',) and table.hosts() == ('erp.acme.com',)
    with pytest.raises(ValueError, match='both want /portal'):
        resolve_routes([app('crm', crm, portal)], None, {'paths': {crm: '/portal'}})
    with pytest.raises(ValueError, match='crm.crm wants /app on localhost, which is reserved'):
        resolve_routes([app('crm', crm)], None, {'paths': {crm: '/app'}})
    with pytest.raises(ValueError, match='no installed app registers'):
        resolve_routes([app('crm', crm)], None, {'paths': {Frontend('other', path='/other'): '/x'}})
    with pytest.raises(ValueError, match='must be a .localhost name in development'):
        resolve_routes([app('crm', crm, portal)], None, {'hosts': (Host('portal.acme.com', root=portal),)})


def test_instance_domain_and_routes_primary_must_agree():
    with pytest.raises(ValueError, match='config.py sets domain erp.acme.com but instances/acme/routes.py sets primary www.acme.com'):
        resolve_routes((), Instance('acme', domain='erp.acme.com'), {'primary': Host('www.acme.com')})
    assert resolve_routes((), Instance('acme', domain='erp.acme.com'), {'primary': Host('erp.acme.com')}).primary == 'erp.acme.com'
    assert resolve_routes((), None, {'primary': Host('erp.acme.com')}).origins() == ('https://erp.acme.com',)


def test_docs_are_on_in_development_and_off_with_a_domain_unless_routes_py_says_so():
    assert resolve_routes().docs and resolve_routes((), Instance('acme')).docs
    assert not resolve_routes((), Instance('acme', domain='erp.acme.com')).docs
    assert not resolve_routes((), None, {'primary': Host('erp.acme.com')}).docs
    assert resolve_routes((), Instance('acme', domain='erp.acme.com'), {'docs': Docs(enabled=True)}).docs
    assert not resolve_routes((), Instance('acme'), {'docs': Docs(enabled=False)}).docs
    assert resolve_routes((), Instance('acme', domain='a.b')).match(b'a.b', '/docs') == ('evlet.desk', '/', '/docs')
    with pytest.raises(ValueError, match='one free segment'):
        Docs(path='/settings')


def test_route_table_is_frozen():
    table = resolve_routes([app('crm', Frontend('crm', path='/crm'))])
    with pytest.raises(dataclasses.FrozenInstanceError):
        table.primary = 'evil.example'
    with pytest.raises(dataclasses.FrozenInstanceError):
        table.rows()[0].path = '/x'
    with pytest.raises(TypeError):
        table._segments['/x'] = 'crm.crm'
    assert isinstance(table.rows(), tuple) and isinstance(table.origins(), tuple)


def test_declarations_validate_their_fields():
    for kwargs in ({'path': '/'}, {'path': '/a/b'}, {'path': 'crm'}, {'path': '/Crm'}, {}, {'path': '/x', 'kind': 'vue'},
                   {'path': '/x', 'auth': 'staff'}, {'path': '/x', 'kind': 'static'}, {'path': '/x', 'kind': 'static', 'dist': '../dist'},
                   {'path': '/x', 'kind': 'server'}, {'path': '/x', 'dist': 'dist'}, {'path': '/x', 'csp': {'connect-src': ('https://a.b',)}},
                   {'path': '/x', 'kind': 'static', 'dist': 'dist', 'csp': {'script-src': ('https://a.b',)}}):
        with pytest.raises(ValueError):
            Frontend('crm', **kwargs)
    Frontend('portal', kind='static', dist='portal/dist', path='/portal', auth='portal', api=('crm.portal',), csp={'connect-src': ('https://maps.example.com',)})
    Frontend('site', kind='server', handler=lambda request: None, path='/site', auth=None)
    with pytest.raises(ValueError):
        Host('https://erp.acme.com')
    with pytest.raises(ValueError):
        ControlsAccess(allow_ips=('not an ip',))
    assert ControlsAccess(allow_ips=('10.0.0.1/8',)).allow_ips == ('10.0.0.0/8',)
    with pytest.raises(ValueError, match='Register Frontend'):
        AppDefinition(frontends=('crm',))


@pytest.mark.parametrize('value', ['erp.acme.com', b'127.0.0.1:8000', 'localhost:1', '[::1]:8000', 'a-b.example:65535'])
def test_host_headers_are_normalized_strictly(value):
    assert host_name(value) is not None


@pytest.mark.parametrize('value', ['', 'ERP.acme.com', 'user@erp.acme.com', 'erp.acme.com/x', 'erp.acme.com?x', 'erp.acme.com#x',
                                   'erp.acme.com:', 'erp.acme.com:0', 'erp.acme.com:65536', 'erp.acme.com:80x', 'erp..acme.com',
                                   'erp acme', '[::1', '[nothost]:80', '-erp.com', None, b'\xff'])
def test_invalid_host_headers_match_nothing(value):
    assert host_name(value) is None
    assert resolve_routes().match(value, '/app/x') is None


@pytest.mark.parametrize('names, message', [
    ({'primay': Host('erp.acme.com')}, "unknown name 'primay'"),
    ({'doc': Docs(enabled=False)}, "unknown name 'doc'"),
    ({'control': ControlsAccess()}, "unknown name 'control'"),
    ({'path': {}}, "unknown name 'path'"),
    ({'hosts': None}, 'hosts must be a tuple of Host'),
    ({'hosts': ('portal.acme.com',)}, 'hosts must be a tuple of Host'),
    ({'controls': {}}, 'controls must be ControlsAccess'),
    ({'paths': None}, 'paths must be a dict'),
    ({'paths': []}, 'paths must be a dict'),
    ({'primary': 'erp.acme.com'}, 'primary must be Host'),
    ({'docs': False}, 'docs must be Docs'),
])
def test_routes_py_rejects_unknown_names_and_wrong_types(names, message):
    with pytest.raises(ValueError, match=re.escape(f'instances/acme/routes.py: {message}')):
        resolve_routes((), Instance('acme'), names)


def test_routes_py_skips_imports_and_private_names():
    import os
    namespace = {'__builtins__': {}, '_helper': 1, 'os': os, 'Host': Host, 'crm': Frontend('crm', path='/crm'),
                 'reserved': reserved, 'docs': Docs(enabled=False)}
    assert not resolve_routes((), Instance('acme'), namespace).docs


TABLE = '''HOST           PATH        SERVES           SIGN-IN   SOURCE
erp.acme.com   /controls   evlet.controls   control   locked
erp.acme.com   /settings   evlet.settings   desk      locked
erp.acme.com   /app        evlet.desk       desk      locked
erp.acme.com   /reports    evlet.reports    desk      locked
erp.acme.com   /login      evlet.login      public    locked
erp.acme.com   /assets     evlet.assets     public    locked
erp.acme.com   /health     evlet.health     public    locked
erp.acme.com   /api/*      evlet.api        desk      locked
erp.acme.com   /sales      crm.crm          desk      routes.py
erp.acme.com   /portal     crm.portal       portal    app crm
erp.acme.com   /           -> /sales        desk      routes.py'''


def test_frontends_and_root_resolve_into_rows():
    crm, portal = Frontend('crm', path='/crm'), Frontend('portal', kind='static', dist='portal/dist', path='/portal', auth='portal')
    table = resolve_routes([app('crm', crm, portal)], Instance('acme'), {'primary': Host('erp.acme.com', root=crm), 'paths': {crm: '/sales'}})
    assert table.text() == TABLE


def test_sub_host_declarations_are_checked():
    from evlet import ApiScope
    from examples.playground.models import Customer, Invoice
    shop = Frontend('shop', kind='static', dist='dist', path='/shop', auth='portal', api=('shop.orders',))
    desk = Frontend('desk', path='/desk')
    definition = AppDefinition(frontends=(shop, desk), api_scopes=(ApiScope('orders', models=(Customer,)),))

    def resolve(hosts, primary=None):
        return resolve_routes([('shop', definition)], None, {'hosts': hosts, **({'primary': primary} if primary else {})})
    table = resolve((Host('shop.acme.com', root=shop),), Host('erp.acme.com'))
    assert table.origins() == ('https://erp.acme.com', 'https://shop.acme.com') and table.realms() == {'https://shop.acme.com': 'portal'}
    assert table.match(b'shop.acme.com', '/assets/x.js') == ('shop.shop', '/', '/assets/x.js')
    assert table.match(b'erp.acme.com', '/shop') == ('evlet.desk', '/', '/shop')
    assert table.redirect(b'shop.acme.com', '/') is None and table.scopes(b'erp.acme.com') is None
    also = resolve((Host('shop.acme.com', root=shop, also_on_primary=True),), Host('erp.acme.com'))
    assert also.match(b'erp.acme.com', '/shop/x') == ('shop.shop', '/shop', '/x')
    for hosts, message in (((Host('shop.localhost'),), 'needs root='), ((Host('desk.localhost', root=desk),), 'evlet frontends stay on the primary host'),
                           ((Host('shop.localhost', root=shop), Host('shop.localhost', root=shop)), 'listed twice')):
        with pytest.raises(ValueError, match=message):
            resolve(hosts)
    with pytest.raises(ValueError, match='uses API scope shop.orders, which no installed app defines'):
        resolve_routes([('shop', AppDefinition(frontends=(shop,)))])
    with pytest.raises(ValueError, match='pairs of its own models'):
        ApiScope('orders', models=(Customer,), actions=((Invoice, 'send'),))
    with pytest.raises(ValueError, match='extras'):
        ApiScope('bad', models=(Invoice,), extras=('everything',))
    with pytest.raises(ValueError, match='Register ApiScope'):
        AppDefinition(api_scopes=('orders',))


def test_docs_paths_are_checked():
    for path in ('/app', '/api', '/_x', '/settings'):
        with pytest.raises(ValueError):
            Docs(path=path)
    with pytest.raises(ValueError, match='crm.help and evlet.docs both want /help|evlet.docs and crm.help both want /help'):
        resolve_routes([app('crm', Frontend('help', path='/help'))], None, {'docs': Docs(path='/help')})
    table = resolve_routes((), None, {'docs': Docs(path='/help', roles=('admin',))})
    assert [row.path for row in table.rows() if row.serves == 'evlet.docs'] == ['/help']

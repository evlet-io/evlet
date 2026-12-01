"""Serving the built browser UI: which paths get the shell, security headers, assets, fonts, the PWA files and the config block."""

import json
from pathlib import Path
import re
import struct

import pytest

from evlet.ui import serving
from evlet.ui.serving import CSP, STATIC, static_response
from support import ROOT, client, http
from support_web import page_config

SHELL = b'<div id="evlet-app">'
FRAMES = b"frame-ancestors 'none'"
# A link on another site, an email or a search result: the browser's top-level navigation headers.
LINK = {b'sec-fetch-site': b'cross-site', b'sec-fetch-mode': b'navigate', b'sec-fetch-dest': b'document', b'x-evlet-request': b''}
REJECTED = {'error': 'Cross-site request rejected'}
BROWSER_FETCH = {b'cookie': b'', b'x-evlet-request': b'', b'sec-fetch-site': b'same-origin', b'sec-fetch-mode': b'cors'}


def test_the_ui_is_built():
    assert (STATIC / 'index.html').is_file() and list((STATIC / 'assets').glob('*.js'))


def expected(app, path):
    """Which browser paths get a page: the built-in pages, generated screens of known models, known reports and assets."""
    builtin = path in ('/', '/login', '/docs') or path.startswith(('/docs/', '/assets/'))
    generated = re.fullmatch(r'/app/([a-z][a-z0-9_]*)(?:/(new|[1-9][0-9]{0,15})(/view)?)?', path)
    report = path.startswith('/reports/') and path.removeprefix('/reports/') in app.business.forms.reports
    report = report or (path == '/reports' and bool(app.business.forms.reports))
    return bool(builtin or (generated and generated[1] in app.registry.models) or report) and static_response(path) is not None


PATHS = (
    '/', '/login', '/docs', '/docs/', '/docs/components', '/settings/accounts', '/demo/projects', '/demo/layouts',
    '/app/customer', '/app/customer/new', '/app/customer/12', '/app/customer/12/view', '/app/project/3',
    '/reports/tickets', '/assets/evlet-icon-blue.svg',
    '/missing', '/app', '/app/', '/app/unknown', '/app/customer/0', '/app/customer/abc', '/app/customer/12/edit',
    '/APP/customer', '/Login', '/login/x', '/Docs', '/docsx', '/settings', '/settings/other', '/controls',
    '/controls/users',
    '/assets', '/assets/missing.js', '/assets/../app.py', '/reports', '/reports/unknown',
    '/files/x', '/_/mcp', '/demo', '/demo/projects/1', '/apis', '/report/x', '/kb',
)


def test_each_browser_path_gets_the_shell_or_a_404(secured):
    secured.business.forms.reports['tickets'] = object()
    assert {path for path in PATHS if expected(secured, path)} >= {'/', '/docs/components', '/app/customer/12', '/reports/tickets'}
    for path in PATHS:
        status, payload, headers = http(secured, 'GET', path)
        assert (status == 200) == expected(secured, path), path
        if status == 200 and not path.startswith('/assets/'):
            assert SHELL in payload and FRAMES in headers[b'content-security-policy'], path
    # Unknown browser paths get the app's not-found page; unknown assets stay plain JSON 404s.
    status, payload, headers = http(secured, 'GET', '/missing')
    assert status == 404 and SHELL in payload and FRAMES in headers[b'content-security-policy']
    status, payload, _ = http(secured, 'GET', '/assets/missing.js')
    assert status == 404 and isinstance(payload, dict)
    assert http(secured, 'GET', '/health')[0] == 200 and http(secured, 'GET', '/api/customer')[0] == 401
    assert http(secured, 'GET', '/docs', headers={b'host': b'evil.example'})[0] == 403


def test_pages_that_need_a_session_redirect(secured):
    # Accounts moved to Controls, which sends anonymous visitors to sign in.
    assert http(secured, 'GET', '/settings/accounts')[2][b'location'] == b'/controls/users'
    assert http(secured, 'GET', '/controls')[2][b'location'] == b'/login?next=/controls'
    # /app names no screen; the desk root lands a signed-in person on their start page.
    for path in ('/app', '/app/'):
        status, _, headers = http(secured, 'GET', path)
        assert status == 302 and headers[b'location'] == b'/', path


def test_record_pages_take_text_ids_in_any_case_and_old_decimal_ids(secured):
    for path in ('/app/customer/01hff1w8vgqwf', '/app/customer/01hff1w8vgqwf/view', '/app/customer/01HFF1W8VGQWF',
                 '/app/customer/0lhffiw8vgqwf', '/app/customer/42'):
        status, payload, _ = http(secured, 'GET', path)
        assert status == 200 and SHELL in payload, path
    # Too long, too short, past 63 bits, not base32, an unknown model or an unknown screen.
    for path in ('/app/customer/01hff1w8vgqwfx', '/app/customer/01hff1w8vgqw', '/app/customer/zzzzzzzzzzzzz',
                 '/app/customer/01hff1w8vgqw_', '/app/customer/0000000000000', '/app/unknown/01hff1w8vgqwf', '/app/customer/01hff1w8vgqwf/edit'):
        assert http(secured, 'GET', path)[0] == 404, path


def test_links_from_other_sites_open_pages(secured):
    for path in ('/app/customer', '/app/customer/12', '/login', '/docs', '/'):
        status, payload, headers = http(secured, 'GET', path, headers=LINK)
        assert status == 200 and SHELL in payload and FRAMES in headers[b'content-security-policy'], path
    # Older browsers send no Sec-Fetch-Dest; HEAD is a page load without the body.
    assert http(secured, 'GET', '/app/customer', headers={key: value for key, value in LINK.items() if key != b'sec-fetch-dest'})[0] == 200
    assert http(secured, 'HEAD', '/app/customer', headers=LINK)[:2] == (200, b'')
    # The SameSite=Strict cookie does not come with that navigation: pages that need a session send the visitor to sign in.
    assert http(secured, 'GET', '/controls/users', headers=LINK)[2][b'location'] == b'/login?next=/controls/users'


def test_other_sites_cannot_read_frame_or_write(secured):
    for path in ('/api/customer', '/api/auth/session', '/api/schema'):
        assert http(secured, 'GET', path, headers=LINK)[:2] == (403, REJECTED), path
    # Frames, fetches and subresources are not top-level navigations.
    for changed in ({b'sec-fetch-dest': b'iframe'}, {b'sec-fetch-dest': b'frame'}, {b'sec-fetch-dest': b'embed'},
                    {b'sec-fetch-dest': b'empty', b'sec-fetch-mode': b'cors'}, {b'sec-fetch-mode': b'no-cors'},
                    {b'sec-fetch-mode': b'nested-navigate'}, {b'sec-fetch-mode': None}):
        headers = {key: value for key, value in {**LINK, **changed}.items() if value is not None}
        assert http(secured, 'GET', '/app/customer', headers=headers)[:2] == (403, REJECTED), changed
    for method, path in (('POST', '/app/customer'), ('POST', '/api/auth/login'), ('POST', '/api/customer'), ('PUT', '/app/customer'),
                         ('DELETE', '/api/customer/12')):
        assert http(secured, method, path, {'username': 'admin'}, headers={**LINK, b'x-evlet-request': b'1'})[:2] == (403, REJECTED), path
    # An unknown host or a repeated navigation header is refused for links too.
    assert http(secured, 'GET', '/app/customer', headers={**LINK, b'host': b'evil.example'})[0] == 403
    assert http(secured, 'GET', '/app/customer', headers={**LINK, b'Sec-Fetch-Dest': b'iframe'})[0] == 403


def test_python_page_routes_are_gone(secured):
    c = client(secured)
    assert c('GET', '/api/ui')[0] == c('GET', '/api/ui/resolve?path=/app/customer')[0] == 404


def test_app_definitions_accept_only_an_empty_views_argument():
    from evlet import AppDefinition
    assert AppDefinition(views=()).views == ()
    for options in ({'views': (object(),)}, {'ui': object()}):
        with pytest.raises(ValueError, match='removed in Evlet 0.4'):
            AppDefinition(**options)


def stylesheet():
    return '\n'.join(path.read_text() for path in (STATIC / 'assets').glob('*.css'))


def test_fonts_are_bundled_and_served_from_assets(secured):
    css = stylesheet()
    # IBM Plex Sans and JetBrains Mono come from /assets, never from another host, and swap in when loaded.
    fonts = sorted(set(re.findall(r'url\((?:/assets/)?([^)/]+\.woff2)\)', css)))
    assert len(fonts) == 12 and 'fonts.googleapis.com' not in css and 'font-display:swap' in css.replace(' ', '')
    assert all(name in css for name in ('font-family:IBM Plex Sans;', 'font-family:JetBrains Mono;', 'ui-monospace', 'system-ui'))
    for name in fonts:
        status, payload, headers = http(secured, 'GET', '/assets/' + name)
        assert status == 200 and payload[:4] == b'wOF2' and headers[b'content-type'] == b'font/woff2'
        assert headers[b'content-security-policy'].startswith(b"default-src 'self'")


def test_the_built_stylesheet_keeps_table_and_prompt_widths():
    css = stylesheet()
    # List and child tables are as wide as their columns; in a wider frame the last column takes the rest.
    assert 'min-width:100%' in css.split('.dt.fixed,table.g{', 1)[1].split('}', 1)[0]
    assert 'width:auto!important' in css.split('.dt.fixed col:last-child,table.g col:last-child{', 1)[1].split('}', 1)[0]
    # A prompt's field grid steps down with the dialog's own width, at the record page's main column steps.
    source = (ROOT / 'frontend/src/evlet/app/screens.css').read_text().replace(' ', '')
    assert '.prompt.modal-b{container-type:inline-size;}' in source
    assert 'DOC_MAIN_STEPS = { m: 640, s: 520, xs: 360 }' in (ROOT / 'frontend/src/evlet/ui/doc.ts').read_text()
    for width, columns in (('639px', 'repeat(3,minmax(0,1fr))'), ('519px', 'repeat(2,minmax(0,1fr))'), ('359px', '1fr')):
        assert f'@container(max-width:{width}){{.prompt.ev-cmp-grid.fs-g{{grid-template-columns:{columns}' in source


def test_the_generated_caddyfile_sends_the_same_browser_headers():
    from evlet.deployment import deployment_files
    caddy = deployment_files(['app.example.com'])['Caddyfile']
    assert f'Content-Security-Policy "{CSP}"' in caddy and 'frame-ancestors' in caddy and 'Strict-Transport-Security' in caddy


def test_the_content_policy_and_its_image_origins():
    assert serving.content_policy() == CSP == (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; connect-src 'self'; "
        "frame-src 'self' blob:; worker-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    assert "img-src 'self' data:;" in serving.content_policy('')
    limited = serving.content_policy('https://cdn.example.com  https://img.example.com:8443')
    assert "img-src 'self' https://cdn.example.com https://img.example.com:8443 data:;" in limited and 'https:;' not in limited
    assert "img-src 'self' https://cdn.example.com data:;" in serving.content_policy(['https://cdn.example.com'])
    for bad in ('http://cdn.example.com', 'https://*.example.com', 'https://cdn.example.com/x', "'unsafe-inline'", 'https:', 'https://CDN.example.com'):
        with pytest.raises(ValueError):
            serving.content_policy(bad)


@pytest.fixture
def shell(tmp_path, monkeypatch):
    """A stand-in index.html and a known version."""
    (tmp_path / 'index.html').write_text('<!doctype html><html lang="en"><head><title>Evlet</title></head><body></body></html>')
    monkeypatch.setattr(serving, 'STATIC', tmp_path)
    monkeypatch.setattr(serving, 'version', lambda: '9.8.7')


def test_the_version_is_shown_only_after_sign_in(secured, shell):
    for path in ('/login', '/docs'):
        status, page, headers = http(secured, 'GET', path)
        assert status == 200 and page_config(page)['version'] == '' and b'9.8.7' not in page
        assert not any(b'9.8.7' in value for value in headers.values())
    c = client(secured, 'editor')
    for path in ('/docs', '/app/customer', '/settings/appearance'):
        status, page, _ = c('GET', path)
        assert status == 200 and page_config(page)['version'] == '9.8.7'
    block = serving.config_block({'base': '/'})
    assert json.loads(block[len(b'<script id="evlet-config" type="application/json">'):-len(b'</script>')])['version'] == '9.8.7'


@pytest.fixture
def assets(tmp_path, monkeypatch):
    monkeypatch.setattr(serving, 'STATIC', tmp_path)
    folder = tmp_path / 'assets'
    folder.mkdir()
    for name, body in {'evlet-sw.js': b'/* worker */', 'other.js': b'/* ordinary asset */',
                       'evlet-offline.html': b'<html><head></head><body>Offline</body></html>',
                       'evlet.webmanifest': b'{"name":"Evlet"}', 'icon.png': b'\x89PNG'}.items():
        (folder / name).write_bytes(body)
    return folder


def test_only_the_bundled_worker_gets_root_scope(assets):
    status, content, headers = static_response('/assets/evlet-sw.js')
    assert status == 200 and content.content == b'/* worker */'
    assert dict(headers)[b'service-worker-allowed'] == b'/' and dict(headers)[b'cache-control'] == b'no-cache'
    assert b'service-worker-allowed' not in dict(static_response('/assets/other.js')[2])
    assert static_response('/assets/../secret.js') is None
    assert dict(static_response('/assets/evlet.webmanifest')[2])[b'content-type'] == b'application/manifest+json'
    assert dict(static_response('/assets/icon.png')[2])[b'content-type'] == b'image/png'


def test_the_offline_page_carries_no_configuration_or_theme(assets):
    status, content, headers = static_response('/assets/evlet-offline.html', {'private_value': 'must-not-cache', 'theme': 'dark'}, theme='dark')
    assert status == 200 and content.content == (assets / 'evlet-offline.html').read_bytes()
    assert b'evlet-config' not in content.content and b'data-theme' not in content.content
    assert b'service-worker-allowed' not in dict(headers)


def test_the_worker_and_offline_page_are_public_but_the_api_is_not(secured, assets):
    status, body, headers = http(secured, 'GET', '/assets/evlet-sw.js',
                                 headers={**BROWSER_FETCH, b'sec-fetch-dest': b'serviceworker', b'service-worker': b'script'})
    assert status == 200 and body == b'/* worker */' and headers[b'content-type'].startswith(b'text/javascript')
    assert headers[b'service-worker-allowed'] == b'/' and headers[b'cache-control'] == b'no-cache'
    assert b"worker-src 'self'" in headers[b'content-security-policy']
    assert http(secured, 'GET', '/assets/evlet-offline.html', headers=BROWSER_FETCH)[0] == 200
    assert http(secured, 'GET', '/api/customer', headers=BROWSER_FETCH)[0] == 401


def test_the_manifest_is_public_and_names_the_instance(secured):
    status, body, headers = http(secured, 'GET', '/assets/evlet.webmanifest', headers={**BROWSER_FETCH, b'sec-fetch-dest': b'manifest'})
    assert status == 200 and headers[b'content-type'] == b'application/manifest+json'
    assert headers[b'cache-control'] == b'no-cache' and headers[b'x-content-type-options'] == b'nosniff'
    policy = headers[b'content-security-policy'].decode()
    assert "manifest-src 'self'" in policy and "worker-src 'self'" in policy and "default-src 'self'" in policy
    manifest = json.loads(body)
    assert manifest['name'] == secured.name and manifest['short_name']
    assert {key: manifest[key] for key in ('id', 'start_url', 'scope', 'display')} == {'id': '/', 'start_url': '/', 'scope': '/', 'display': 'standalone'}
    assert (manifest['theme_color'], manifest['background_color']) == ('#2563eb', '#f4f5f8')
    assert {(icon['sizes'], icon['purpose']): icon['src'] for icon in manifest['icons']} == {
        ('192x192', 'any'): '/assets/evlet-icon-192.png', ('512x512', 'any'): '/assets/evlet-icon-512.png',
        ('512x512', 'maskable'): '/assets/evlet-icon-maskable-512.png'}
    # Signed in or not, it says the same: nothing about the person or the release.
    assert client(secured)('GET', '/assets/evlet.webmanifest')[1] == body
    assert b'version' not in body and b'@' not in body
    manifest = json.loads(serving.manifest_response('  Acme   Trading Company  ')[1].content)
    assert manifest['name'] == 'Acme Trading Company' and manifest['short_name'] == 'Acme'
    assert json.loads(serving.manifest_response('')[1].content)['name'] == 'Evlet'


def test_bundled_icons_are_png_at_their_declared_sizes():
    folder = Path(ROOT / 'frontend/public/assets')
    for name, size in {'evlet-icon-192.png': 192, 'evlet-icon-512.png': 512, 'evlet-icon-maskable-512.png': 512, 'evlet-apple-touch-icon.png': 180}.items():
        data = (folder / name).read_bytes()
        assert data[:8] == b'\x89PNG\r\n\x1a\n' and struct.unpack('>II', data[16:24]) == (size, size), name

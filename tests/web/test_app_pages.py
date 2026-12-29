"""App pages inside the desk: Page checks, compiling the scripts, who sees a page and the /app/_page routes."""

import pytest

from evlet import AppDefinition, Database, Model, Page, Prompt, Registry, Text
from evlet.auth import User
from evlet.business import Business
from evlet.ui.serving import CSP
from evlet.workspaces import compile_pages
from support import http
from support_web import start


def test_page_checks_its_name_script_title_and_roles():
    page = Page('overview', 'pages/overview.js', roles=['admin', 'pm'])
    assert page.roles == ('admin', 'pm') and page.icon is None and page.title == ''
    for call, message in [(lambda: Page('Overview', 'a.js'), 'lowercase identifiers'),
                          (lambda: Page('x' * 41, 'a.js'), 'lowercase identifiers'),
                          (lambda: Page('overview', 'overview.ts'), 'names a .js file'),
                          (lambda: Page('overview', 'a.js', 'T' * 81), 'at most 80 characters'),
                          (lambda: Page('overview', 'a.js', roles=(3,)), 'roles are role names')]:
        with pytest.raises(ValueError, match=message):
            call()


def test_app_definition_keeps_pages_as_a_tuple():
    page = Page('overview', 'pages/overview.js')
    assert AppDefinition(pages=[page]).pages == (page,)


def _app(tmp_path, files=('pages/overview.js',)):
    root = tmp_path / 'atlas'
    for name in files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text('export default function draw(el) { el.textContent = "hi"; }\n')
    return root


def test_compile_pages_gives_each_script_an_address(tmp_path):
    root = _app(tmp_path)
    registry = Registry()
    pages = compile_pages(registry, [('atlas', AppDefinition(pages=(Page('overview', 'pages/overview.js', icon='house'),
                                                                     Page('project_board', 'pages/overview.js', 'Board', roles=('pm',)))))],
                          {'atlas': root})
    assert list(pages) == ['atlas.overview', 'atlas.project_board']
    overview = pages['atlas.overview']
    assert overview['title'] == 'Overview' and overview['icon'] == 'house' and overview['roles'] == ()
    assert pages['atlas.project_board']['title'] == 'Board' and pages['atlas.project_board']['roles'] == ('pm',)
    assert overview['url'].startswith('/assets/scripts/') and overview['url'].endswith('/pages/overview.js')
    digest = overview['url'].split('/')[3]
    assert registry.script_roots[digest] == root.resolve()


@pytest.mark.parametrize('script, message', [
    ('pages/missing.js', 'is not a file in the app'),
    ('../outside.js', 'must be a path inside the app'),
    ('/etc/passwd.js', 'must be a path inside the app'),
    ('.hidden/page.js', 'must be a path inside the app'),
])
def test_compile_pages_refuses_scripts_outside_the_app_or_missing(tmp_path, script, message):
    root = _app(tmp_path)
    (tmp_path / 'outside.js').write_text('export default () => {};\n')
    with pytest.raises(ValueError, match=f'Page atlas.overview: .*{message}'):
        compile_pages(Registry(), [('atlas', AppDefinition(pages=(Page('overview', script),)))], {'atlas': root})


def test_compile_pages_refuses_a_page_declared_twice(tmp_path):
    root = _app(tmp_path)
    page = Page('overview', 'pages/overview.js')
    with pytest.raises(ValueError, match='Page atlas.overview is declared twice'):
        compile_pages(Registry(), [('atlas', AppDefinition(pages=(page, page)))], {'atlas': root})


class _Controls:
    roles = {'client': {'realm': 'portal'}, 'pm': {'realm': 'desk'}}


def test_visible_pages_follow_the_page_roles_and_leave_out_portal_roles():
    business = Business.__new__(Business)
    business.controls = _Controls()
    business.pages = {
        'atlas.overview': {'title': 'Overview', 'icon': None, 'url': '/assets/scripts/a/overview.js', 'roles': ()},
        'atlas.project': {'title': 'Project', 'icon': 'kanban', 'url': '/assets/scripts/a/project.js', 'roles': ('pm',)},
    }
    keys = lambda role: [page['key'] for page in business.visible_pages(User(1, 'someone', role))]
    assert keys('admin') == ['atlas.overview', 'atlas.project']
    assert keys('pm') == ['atlas.overview', 'atlas.project']
    assert keys('editor') == ['atlas.overview']
    assert keys('client') == [] and business.visible_pages(None) == []
    assert set(business.visible_pages(User(1, 'someone', 'pm'))[0]) == {'key', 'title', 'icon', 'url'}


def test_page_scripts_are_served_hashed_with_the_usual_csp_and_nothing_else_is(tmp_path):
    root = _app(tmp_path, ('pages/overview.js', 'trade.js', '.hidden/secret.js'))
    (root / 'notes.txt').write_text('not a script\n')
    outside = tmp_path / 'secret.js'
    outside.write_text('export const secret = 1;\n')
    (root / 'pages/linked.js').symlink_to(outside)
    definitions = [('atlas', AppDefinition(pages=(Page('overview', 'pages/overview.js'),)))]
    app = start(Database(tmp_path / 'db.sqlite3', Registry()))
    try:
        url = compile_pages(app.registry, definitions, {'atlas': root})['atlas.overview']['url']
        status, body, headers = http(app, 'GET', url)
        assert status == 200 and body.startswith(b'export default function draw')
        assert headers[b'content-type'] == b'text/javascript; charset=utf-8'
        assert headers[b'content-security-policy'] == CSP.encode() and "script-src 'self';" in CSP
        # A page may import the app's other .js files; other files, dot-folders and links out of the app are not served.
        base = url.removesuffix('pages/overview.js')
        assert http(app, 'GET', base + 'trade.js')[0] == 200
        for path in (base + 'notes.txt', base + '.hidden/secret.js', base + 'pages/linked.js', base + '../trade.js',
                     '/assets/scripts/0000000000000000/pages/overview.js'):
            assert http(app, 'GET', path)[0] == 404, path
        # Changing any .js file of the app changes the address.
        (root / 'trade.js').write_text('export const trade = 2;\n')
        assert compile_pages(Registry(), definitions, {'atlas': root})['atlas.overview']['url'] != url
    finally:
        app.database.close()


@pytest.mark.parametrize('option', ('script', 'on_open'))
def test_a_model_or_prompt_with_a_script_is_refused(option):
    for base in (Model, Prompt):
        with pytest.raises(ValueError, match=f'Quote.Meta.{option} was removed: models have no scripts'):
            type('Quote', (base,), {'__module__': __name__, 'title': Text(), 'Meta': type('Meta', (), {option: 'quote.js'}),
                                    'submit': lambda self: None})


@pytest.mark.parametrize('option', ('on_change', 'control'))
def test_fields_have_no_script_hooks(option):
    with pytest.raises(TypeError, match=option):
        Text(**{option: 'changed'})

"""The documentation in docs/: every page is listed, every link resolves, and evlet docs serves it."""

import ast
import posixpath
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / 'docs'
LINK = re.compile(r'\[[^\]]*\]\(([^)\s]+)\)')
FENCE = re.compile(r'^```')


def pages():
    return sorted(path.relative_to(DOCS).as_posix() for path in DOCS.rglob('*.md'))


def public(page):
    return not page.startswith('internal/')


def prose(text):
    """The lines outside fenced code blocks."""
    fence = False
    for line in text.splitlines():
        if FENCE.match(line):
            fence = not fence
        elif not fence:
            yield line


def slug(heading):
    heading = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', heading.strip().lower()).replace('`', '')
    return re.sub(r'[^\w\- ]', '', heading).replace(' ', '-')


def anchors(path):
    found, seen = set(), {}
    for line in prose(path.read_text(encoding='utf-8')):
        if match := re.match(r'^#{1,6} (.*)$', line):
            base = slug(match[1])
            count = seen.get(base, 0)
            seen[base] = count + 1
            found.add(base if count == 0 else f'{base}-{count}')
        found.update(re.findall(r'<a id="([\w-]+)"></a>', line))
    return found


def links(path):
    for line in prose(path.read_text(encoding='utf-8')):
        line = re.sub(r'`[^`]*`', '', line)
        yield from LINK.findall(line)


def listed(path):
    """Pages a map file links to, relative to docs/."""
    base = path.parent
    return {(base / target.partition('#')[0]).resolve().relative_to(DOCS.resolve()).as_posix()
            for target in links(path) if not re.match(r'^[a-z]+:', target) and target.partition('#')[0]}


def test_every_page_is_on_the_map():
    on_map = listed(DOCS / 'index.md') | llms_pages()
    assert [page for page in pages() if page not in on_map and page != 'index.md'] == []


def llms_pages():
    text = (DOCS / 'llms.txt').read_text(encoding='utf-8')
    return {posixpath.normpath(target.partition('#')[0]) for target in LINK.findall(text)}


def test_llms_txt_lists_every_public_page_and_nothing_else():
    text = (DOCS / 'llms.txt').read_text(encoding='utf-8')
    assert text.startswith('# Evlet\n') and '\n> ' in text
    listed_pages = llms_pages()
    assert sorted(page for page in listed_pages if not (DOCS / page).is_file()) == []
    assert sorted(page for page in pages() if public(page) and page not in listed_pages) == []
    top = (ROOT / 'llms.txt').read_text(encoding='utf-8')
    assert 'docs/llms.txt' in top
    assert {target.removeprefix('docs/').partition('#')[0] for target in LINK.findall(top)} >= listed_pages


def test_relative_links_and_anchors_resolve():
    files = [DOCS / page for page in pages()] + [ROOT / name for name in ('README.md', 'AGENTS.md', 'CONTRIBUTING.md')]
    files += [DOCS / 'llms.txt', ROOT / 'llms.txt']
    broken = []
    for path in files:
        for target in links(path):
            if re.match(r'^[a-z]+:', target):
                continue
            file, _, anchor = target.partition('#')
            destination = (path.parent / file).resolve() if file else path
            if not destination.exists():
                broken.append(f'{path.relative_to(ROOT)}: {target}')
            elif anchor and destination.suffix == '.md' and anchor not in anchors(destination):
                broken.append(f'{path.relative_to(ROOT)}: {target} (no such heading)')
    assert broken == []


def test_each_page_has_one_title():
    wrong = [page for page in pages()
             if sum(1 for line in prose((DOCS / page).read_text(encoding='utf-8')) if line.startswith('# ')) != 1
             or not (DOCS / page).read_text(encoding='utf-8').startswith('# ')]
    assert wrong == []


def test_file_names_are_lowercase_and_hyphenated():
    assert [page for page in pages() if not re.fullmatch(r'[a-z0-9/-]+\.md', page)] == []


def test_python_examples_parse():
    failures = []
    for page in pages():
        block, inside = [], None
        for number, line in enumerate((DOCS / page).read_text(encoding='utf-8').splitlines(), 1):
            if FENCE.match(line):
                if inside is None:
                    inside, block, start = line[3:].strip(), [], number
                else:
                    if inside == 'python':
                        try:
                            ast.parse('\n'.join(block))
                        except SyntaxError as error:
                            failures.append(f'{page}:{start}: {error.msg}')
                    inside = None
            elif inside is not None:
                block.append(line)
    assert failures == []


def test_offline_docs_serve_the_public_pages():
    from evlet.cli.docs import documentation, render_markdown
    documents = documentation()
    assert 'index.md' in documents and 'reference/cli.md' in documents and 'llms.txt' in documents
    assert 'evlet setup myproject' in documents['reference/cli.md']
    assert sorted(name for name in documents if name.endswith('.md')) == sorted(filter(public, pages()))
    for name, text in documents.items():
        if name.endswith('.md'):
            render_markdown(text, name, documents)
    html = render_markdown('[sign-in links](../reference/cli.md#development-sign-in-links)', 'guides/eva.md', documents)
    assert '<a href="/reference/cli.md#development-sign-in-links">sign-in links</a>' in html
    assert '<a' not in render_markdown('[gone](../reference/missing.md)', 'guides/eva.md', documents)
    assert '<a' not in render_markdown('[up](../../AGENTS.md)', 'guides/eva.md', documents)
    unsafe = render_markdown('<script>alert(1)</script>\n[x](javascript:alert)\n```python\nx = 1\n```')
    assert '<script>' not in unsafe and 'href="javascript:' not in unsafe


def test_the_docs_server_answers_pages_llms_txt_and_404():
    from http.server import ThreadingHTTPServer
    import threading
    from urllib.error import HTTPError
    from urllib.request import urlopen
    from evlet.cli.docs import documentation, handler
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler(documentation()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_address[1]}'
    try:
        with urlopen(base + '/') as page:
            assert page.headers['Content-Type'].startswith('text/html')
            assert "frame-ancestors 'none'" in page.headers['Content-Security-Policy']
            assert page.headers['X-Content-Type-Options'] == 'nosniff'
        with urlopen(base + '/reference/cli.md') as page:
            assert b'evlet setup' in page.read()
        with urlopen(base + '/llms.txt') as page:
            assert page.headers['Content-Type'].startswith('text/plain') and page.read().startswith(b'# Evlet')
        for missing in ('/internal/testing.md', '/../pyproject.toml', '/nope.md'):
            try:
                urlopen(base + missing)
            except HTTPError as error:
                assert error.code == 404
            else:
                raise AssertionError(f'{missing} was served')
    finally:
        server.shutdown()
        server.server_close()

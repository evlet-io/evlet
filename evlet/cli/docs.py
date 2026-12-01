"""Offline, version-matched documentation without a project or database."""

from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import metadata
from importlib.resources import files
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote, urlsplit

INDEX = 'index.md'
LLMS = 'llms.txt'
SECTIONS = ('start', 'concepts', 'guides', 'reference', 'operations')


def documentation():
    """Every public page as {relative posix path: text}, such as 'reference/cli.md', plus llms.txt."""
    folder = files('evlet.resources').joinpath('docs')
    if not folder.is_dir() or not folder.joinpath(INDEX).is_file():
        folder = Path(__file__).resolve().parents[2] / 'docs'
    result = {}
    if folder.joinpath(INDEX).is_file():
        result[INDEX] = folder.joinpath(INDEX).read_text(encoding='utf-8')
    for section in SECTIONS:
        part = folder.joinpath(section)
        if part.is_dir():
            for page in sorted(part.iterdir(), key=lambda item: item.name):
                if page.name.endswith('.md'):
                    result[f'{section}/{page.name}'] = page.read_text(encoding='utf-8')
    if folder.joinpath(LLMS).is_file():
        result[LLMS] = folder.joinpath(LLMS).read_text(encoding='utf-8')
    if INDEX not in result or 'reference/cli.md' not in result:
        raise ValueError('Installed documentation is incomplete')
    return result


def _link(current, documents):
    """A Markdown link as <a> only for https:// or a known page; anything else stays plain text."""
    def replace(item):
        label, target = item[1], item[2]
        if target.startswith('https://'):
            return '<a href="' + target + '">' + label + '</a>'
        match = re.fullmatch(r'((?:\.\./|[a-z0-9_-]+/)*[a-z0-9_-]+\.(?:md|txt))(#[a-z0-9_-]+)?', target)
        if match:
            page = posixpath.normpath(posixpath.join(posixpath.dirname(current), match[1]))
            if not page.startswith('../') and (documents is None or page in documents):
                return '<a href="/' + page + (match[2] or '') + '">' + label + '</a>'
        return label
    return replace


def render_markdown(source, current=INDEX, documents=None):
    """Render our plain Markdown safely; raw HTML stays escaped.

    Relative links resolve against `current`; with `documents`, only links to a known page become links."""
    parts, code = [], False
    for line in source.splitlines():
        if line.startswith('```'):
            parts.append('</code></pre>' if code else '<pre><code>')
            code = not code
        elif code:
            parts.append(escape(line) + '\n')
        elif match := re.match(r'^(#{1,6}) (.*)', line):
            level, title = len(match[1]), escape(match[2])
            parts.append(f'<h{level}>{title}</h{level}>')
        elif line.strip():
            text = escape(line)
            text = re.sub(r'\[([^\]]+)\]\(([^ )]+)\)', _link(current, documents), text)
            text = re.sub(r'`([^`]+)`', r'<code>\1</code>', text)
            parts.append('<p>' + text + '</p>')
    if code:
        parts.append('</code></pre>')
    return ''.join(parts)


def _navigation(documents):
    groups, links = {}, []
    for name in documents:
        if name.endswith('.md'):
            groups.setdefault(name.split('/')[0] if '/' in name else '', []).append(name)
    for group, names in groups.items():
        if group:
            links.append(f'<strong>{escape(group.capitalize())}</strong>')
        for name in names:
            label = posixpath.basename(name).removesuffix('.md').replace('-', ' ')
            links.append(f'<a href="/{escape(name)}">{escape(label)}</a>')
    return ''.join(links)


def handler(documents):
    nav = _navigation(documents)

    class DocumentationHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = unquote(urlsplit(self.path).path).lstrip('/') or INDEX
            if path not in documents:
                self.send_error(404)
                return
            if path == LLMS:
                body, kind = documents[path].encode(), 'text/plain; charset=utf-8'
            else:
                kind = 'text/html; charset=utf-8'
                body = ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                        '<title>Evlet documentation</title><style>body{margin:0;font:16px/1.6 system-ui;color:#172339;background:#fafbfc}'
                        'nav{padding:24px;max-width:240px}nav a{display:block;padding:4px;color:#245aac}nav strong{display:block;margin-top:12px}main{padding:28px;max-width:850px;min-width:0}'
                        '.layout{display:flex}pre{padding:16px;background:#eef1f5;overflow:auto}code{font-family:monospace}a{color:#245aac}'
                        '@media(max-width:700px){.layout{display:block}nav{max-width:none}nav a{display:inline-block;margin-right:12px}}</style>'
                        '<div class="layout"><nav><strong><a href="/index.md">Evlet ' + escape(metadata.version('evlet')) + '</a></strong>' + nav + '</nav><main>'
                        + render_markdown(documents[path], path, documents) + '</main></div></html>').encode()
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)
    return DocumentationHandler


def docs(*, port=8001):
    with ThreadingHTTPServer(('127.0.0.1', port), handler(documentation())) as server:
        print(f'Evlet documentation: http://127.0.0.1:{port}', flush=True)
        server.serve_forever()

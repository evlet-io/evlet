"""The .js files of app pages (evlet.Page, docs/guides/workspaces.md), served from /assets/scripts/<hash>/<path>.

The hash covers every .js file of the app, so pages can import each other by relative path. The server never runs them.
"""

from hashlib import sha256
from pathlib import PurePosixPath

PREFIX = '/assets/scripts/'


def fingerprint(folder):
    """A short hash of every .js file of the app folder and below (dot-folders skipped), so a changed script gets a new address."""
    digest = sha256()
    for file in sorted(folder.rglob('*.js')):
        relative = file.relative_to(folder)
        if not any(part.startswith('.') for part in relative.parts):
            digest.update(relative.as_posix().encode() + b'\0' + file.read_bytes() + b'\0')
    return digest.hexdigest()[:16]


def script_response(registry, path):
    """GET /assets/scripts/<hash>/<path>: a .js file of an app, or None (404).

    Refuses .., dot-folders and links that leave the app."""
    from .serving import TYPES, _file, page
    digest, _, rest = path.removeprefix(PREFIX).partition('/')
    folder = registry.script_roots.get(digest)
    parts = PurePosixPath(rest).parts
    if folder is None or not rest.endswith('.js') or '\\' in rest or any(part == '..' or part.startswith('.') for part in parts):
        return None
    target = _file(folder, rest)
    return None if target is None else page(target.read_bytes(), TYPES['.js'])

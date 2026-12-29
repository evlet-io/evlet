"""A customer's instance in one operation (the instance_provision project tool, docs/operations/project-endpoint.md).

It installs only apps the server's owner has put in the project's apps/, so it takes no code from its caller and may
run in production."""

import base64
import shutil

from ..models import ValidationError

SITE = 'website'


def contents(files):
    """{path: bytes} of a website's files as the tool takes them: text, or {"base64": ...} for a font or a picture."""
    found = {}
    for path, value in files.items():
        try:
            found[path] = value.encode() if isinstance(value, str) else base64.b64decode(value['base64'], validate=True)
        except (KeyError, TypeError, ValueError):
            raise ValidationError({'files': f'{path} is neither text nor {{"base64": "..."}}'}) from None
    return found


def check(root, name, apps, *, host, site_host, files):
    """Refuse a wrong request before anything is made. Raises ValidationError by argument."""
    from ..instances import Instance
    from .project_tools import production
    errors = {}
    try:
        Instance(name)
    except ValueError as exc:
        errors['name'] = str(exc)
    else:
        if (root / 'instances' / name).exists():
            errors['name'] = f'There is already an instance named {name}'
    known = {path.name for path in (root / 'apps').iterdir() if path.is_dir()} if (root / 'apps').is_dir() else set()
    if not apps:
        errors['apps'] = 'Name at least one app'
    elif set(apps) - known:
        errors['apps'] = 'Not in this project\'s apps/: ' + ', '.join(sorted(set(apps) - known))
    if host:
        try:
            Instance('host', domain=host)
        except ValueError as exc:
            errors['host'] = str(exc)
    elif production(root):
        errors['host'] = 'An instance in production needs its public host'
    if site_host and not host:
        errors['site_host'] = 'A website host needs the instance\'s own host too'
    if site_host and 'index.html' not in files:
        errors['files'] = 'A website needs an index.html'
    if errors:
        raise ValidationError(errors)


def provision(runtime, name, apps, *, host, email, site_host, files, out):
    from . import core
    from .endpoint import instance_ports
    from .instance import set_domain
    root = runtime.root
    outcome = core.instance_create(root, name, out=out)
    try:
        if host:
            # Caddy on this machine is in front of it, so each visitor counts by their own address.
            set_domain(root, name, host, 'trusted_proxies=("127.0.0.1", "::1")')
        for app in apps:
            outcome = core.install_app(root, name, app, trust=True, hosts='skip', out=out)
        runtime.supervisor.add(name, instance_ports(root)[name])
        runtime.supervisor.start(name)
        if not runtime.healthy(name):
            raise ValueError(f'{name} did not answer /health within 60 seconds: ' + ' | '.join(runtime.supervisor.logs(name, 5)))
        body = {'email': email}
        if site_host:
            body.update(host=site_host, site=SITE, files={path: base64.b64encode(content).decode() for path, content in files.items()})
        found = runtime.manage(name, 'POST', 'provision', body)
    except BaseException:
        # Nobody has used it yet: the owner's first sign-in link is made only after this operation.
        remove(runtime, name, out)
        raise
    if runtime.caddy is not None:
        runtime.caddy.tick()
    out(f'{name} is ready' + (f' on https://{host}' if host else ''))
    if found['host']:
        out(f'Website on https://{site_host}: {found["host"]["status"]}')
    return core.Outcome(True, (*outcome.steps, 'start', 'provision'), tuple(out.lines), after=outcome.after)


def remove(runtime, name, out):
    """Take away an instance this same operation made, so the name can be used again."""
    if name in runtime.supervisor.children:
        runtime.supervisor.stop(name)
        runtime.supervisor.children.pop(name, None)
    shutil.rmtree(runtime.root / 'instances' / name, ignore_errors=True)
    out(f'{name} was not finished and is removed')

"""evlet setup in one go: project, apps, instance, install, then evlet dev or a Caddy site.

Every step calls the code of its own command and skips work that is already done, so
running the same command again resumes after a failure.
"""

from contextlib import closing, contextmanager
import ipaddress
import json
from pathlib import Path
import shlex
import sqlite3
import subprocess

from .project import child, valid_name

CADDYFILE = '/etc/caddy/Caddyfile'
CADDY_DIR = '/etc/caddy'
# Caddy's global options (strict SNI), shared by every instance on the server; the Caddyfile imports it first.
GLOBAL_FILE = 'evlet-global.caddy'
SYSTEMD_DIR = '/etc/systemd/system'
# This server's public addresses, saved by the first DNS check that passed with --ip.
SERVER_FILE = 'server.json'
STEP_OPTIONS = ('app', 'get', 'instance', 'dev', 'host', 'trust', 'apply', 'ip', 'endpoint', 'endpoint_host')


def wanted(args):
    """Whether evlet setup was given any one-go option; without them it keeps its original behaviour."""
    return any(getattr(args, name, None) for name in STEP_OPTIONS) or getattr(args, 'port', 8000) != 8000


def split_list(values):
    """Comma lists from one or more --app/--get options, in order and without repeats."""
    result = []
    for value in values or ():
        for item in value.split(','):
            item = item.strip()
            if not item:
                raise ValueError('Leave no empty item in a comma list, such as notes,,crm')
            if item not in result:
                result.append(item)
    return result


def check(args):
    """Refuse unsafe or incomplete combinations before anything is created."""
    from ..packages import validate_url
    if args.dev and args.host:
        raise ValueError('Choose --dev or --host, not both. Development servers stay on loopback')
    endpoint = getattr(args, 'endpoint', False)
    if getattr(args, 'endpoint_host', None) and not endpoint:
        raise ValueError('--endpoint-host only works with --endpoint')
    if endpoint and (args.dev or args.host):
        raise ValueError('With --endpoint the endpoint runs the instances; leave out --dev and --host')
    apps, urls = split_list(args.app), split_list(args.get)
    for name in apps:
        valid_name(name)
    for url in urls:
        validate_url(url)
    if args.instance:
        valid_name(args.instance)
    if (args.dev or args.host) and not (args.instance and (apps or urls)):
        raise ValueError('--dev and --host need --instance and at least one --app or --get')
    if args.ip and not args.host or args.apply and not (args.host or getattr(args, 'endpoint_host', None)):
        raise ValueError('--apply and --ip only work with --host; --apply also with --endpoint-host')
    if args.port != 8000 and not (args.dev or args.host or endpoint):
        raise ValueError('--port only works with --dev or --host, or with --endpoint for the endpoint')
    for given in (args.host, getattr(args, 'endpoint_host', None)):
        if given:
            public_host(given, '--host' if given == args.host else '--endpoint-host')
    return apps, urls


def public_host(value, option):
    from ..tenancy import hostname
    try:
        host = hostname(value)
    except ValueError:
        host = None
    if host != value or host.endswith('.localhost'):
        raise ValueError(f'{option} takes a public lowercase hostname, such as erp.example.com, without a scheme or port')
    import os
    if hasattr(os, 'geteuid') and os.geteuid() == 0:
        raise ValueError(f'Run evlet setup {option} as the user that will run the service, not as root. It asks before using sudo')


@contextmanager
def step(label):
    try:
        yield
    except (ValueError, TypeError, SyntaxError, OSError, RuntimeError, ImportError, sqlite3.Error, subprocess.SubprocessError) as exc:
        raise ValueError(f'Step "{label}" failed: {exc}\nFix it, then run the same command again. Finished steps are skipped.') from None


def project_line(root):
    from ..instances import read_project
    return f'Project id: {read_project(root)["id"]}'


def project(directory, framework=None):
    """Create the project, or reuse it when this command already made it."""
    from .project import project_root
    from .setup import setup
    target = Path(directory).absolute()
    with step('project'):
        if target.exists():
            root = project_root(target)
            import os
            if os.environ.get('EVLET_DELEGATED_PROJECT') != str(root):  # the re-run inside .venv stays quiet
                print(f'Project exists: {root}')
            return root
        root = setup(target, framework=framework).resolve()
        print(f'Project created: {root}')
        print(project_line(root))
        return root


def fetched_from(root, url):
    """The app in apps/ that was fetched from url, if any."""
    for path in sorted((root / 'apps').iterdir()):
        if (path / '.git').is_dir():
            result = subprocess.run(['git', '-C', str(path), 'config', '--get', 'remote.origin.url'], capture_output=True, text=True)
            if result.returncode == 0 and result.stdout.strip() == url:
                return path.name
    return None


def has_users(path):
    """Whether someone can sign in: an account with a password. The built-in Administrator has none at first."""
    database = path / 'data/database.sqlite3'
    if not database.is_file():
        return False
    from .. import qb
    from ..writes import read_file
    with closing(read_file(database)) as connection:
        if not connection.table_exists('evlet_users'):
            return False
        return connection.run(qb.select('evlet_users', qb.value(1)).where(qb.ne('password', '')).limit(1)).one() is not None


def ask_admin():
    """Ask for the Administrator's password in a terminal; it is never echoed or shown."""
    import getpass
    import sys
    if not sys.stdin.isatty():
        raise ValueError('The Administrator has no password yet. Run the command in a terminal to set one')
    print('A public site cannot set its first password in the browser. Choose a password for the built-in Administrator now.')
    password = getpass.getpass('Password: ')
    if password != getpass.getpass('Repeat the password: '):
        raise ValueError('The two passwords differ. Nothing was changed')
    return password


def create_admin(root, name, password):
    """Set the built-in Administrator's first password through the instance's own rules, audited as cli."""
    from ..auth import ADMINISTRATOR
    from ..controls import set_password_from_shell
    from ..instances import load_runtime
    from .project import instance_guard
    path = child(root, 'instances', name)
    with instance_guard(path):
        app = load_runtime(root, name)
        try:
            app.initialize()
            if not app.business.auth.setup_needed():
                raise ValueError('An administrator already has a password')
            minimum = app.business.auth.security.password_min
        finally:
            app.database.close()
        set_password_from_shell(path / 'data/database.sqlite3', ADMINISTRATOR, password, minimum)
    return ADMINISTRATOR


def installed(name):
    """Where --apply installs the instance's systemd unit and Caddy site."""
    return Path(SYSTEMD_DIR) / f'evlet-{name}.service', Path(CADDY_DIR) / f'evlet-{name}.caddy'


def differs(text, target):
    """Whether an installed file is missing or does not hold text. Unreadable counts as different."""
    try:
        return Path(target).read_text(encoding='utf-8') != text
    except (OSError, UnicodeError):
        return True


# Members of these groups can become root with sudo; a network-facing service should not run as one.
PRIVILEGED_GROUPS = ('sudo', 'wheel', 'admin')


def privileged_account(user):
    """Why user should not run the service (root, or a member of sudo, wheel or admin), or None. Unknown accounts pass."""
    import grp
    import pwd
    try:
        entry = pwd.getpwnam(user)
    except KeyError:
        return None
    if entry.pw_uid == 0:
        return f'{user} is root'
    for group in grp.getgrall():
        if group.gr_name in PRIVILEGED_GROUPS and (user in group.gr_mem or group.gr_gid == entry.pw_gid):
            return f'{user} is in the {group.gr_name} group and can use sudo'
    return None


def installed_user(name):
    """The User= of the unit an earlier --apply installed (root owns it, so the app cannot change it), or None."""
    try:
        text = installed(name)[0].read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return None
    users = [line.removeprefix('User=').strip() for line in text.splitlines() if line.startswith('User=')]
    return users[0] if len(users) == 1 and users[0] else None


def service_account(name, user=None):
    """The account the service runs as, and whether it was chosen on purpose.

    An explicit user or EVLET_SERVICE_USER wins and must not be root or a sudoer. Otherwise the account of
    the unit already installed stays, and a first install uses the login user running setup, as before."""
    import getpass
    import os
    chosen = user or os.environ.get('EVLET_SERVICE_USER', '').strip()
    if chosen:
        reason = privileged_account(chosen)
        if reason:
            raise ValueError(f'{reason}. Run the service as a dedicated account without sudo rights, such as evlet-{name}')
        return chosen, True
    return installed_user(name) or getpass.getuser(), False


def account_note(user, chosen):
    """A warning when the default service account can use sudo; nothing for a dedicated account."""
    reason = None if chosen else privileged_account(user)
    if reason:
        return (f'Note: the service runs as {user}, and {reason}. A bug in an app then reaches root. Prefer a dedicated '
                'account: see "Service account" in docs/operations/production.md, then set EVLET_SERVICE_USER.')
    return None


def privileged_steps(root, name, texts, restart=False):
    """The sudo commands that install the service and the Caddy site. Shown first; run only with --apply.

    texts holds the unit, site and global options rendered by this command (keys unit, site, options). --apply
    installs that text through standard input, never a file from deploy/, which the service account may be able to
    rewrite. Every step runs again on each --apply, so a file that changed since the last install is replaced and
    Caddy reloads it. restart also restarts a service that was already running with an older unit."""
    deploy = root / 'deploy'
    unit, site = installed(name)
    options = Path(CADDY_DIR) / GLOBAL_FILE
    return [
        ('install', str(deploy / unit.name), str(unit), texts['unit']),
        ('install', str(deploy / site.name), str(site), texts['site']),
        ('install', str(deploy / GLOBAL_FILE), str(options), texts['options']),
        ('import', str(site)),
        ('import-first', str(options), texts['options']),
        ['sudo', 'systemctl', 'daemon-reload'],
        ['sudo', 'systemctl', 'enable', '--now', f'evlet-{name}'],
        *([['sudo', 'systemctl', 'restart', f'evlet-{name}']] if restart else []),
        ['sudo', 'systemctl', 'reload', 'caddy'],
    ]


def saved_addresses(root):
    """The public addresses a passing DNS check stored in deploy/server.json, or None."""
    from ..hosts import saved_addresses
    return saved_addresses(root)


def save_addresses(root, ips):
    """Keep the addresses a passing DNS check used, so later runs on this server need no --ip."""
    from . import proxy
    addresses = sorted({str(ipaddress.ip_address(item)) for item in ips})
    proxy.write(root / 'deploy' / SERVER_FILE, json.dumps({'ip': addresses}, indent=2) + '\n')


def site_answers(host, fetch=None, attempts=4, pause=5.0, sleep=None):
    """One line saying whether https://host answers from outside, after Caddy reloads. Information only, never a failure.

    It tries for about half a minute, since Caddy may still be getting the certificate."""
    import time
    from ..assistants import Assistants
    fetch, sleep = fetch or Assistants.fetch, sleep or time.sleep
    url = f'https://{host}/.well-known/oauth-protected-resource'
    reason = ''
    for attempt in range(attempts):
        if attempt:
            sleep(pause)
        try:
            status, _, _ = fetch('GET', url)
        except Exception as exc:  # any network or TLS failure only means "not yet"
            reason = str(getattr(exc, 'reason', exc))
            continue
        return f'https://{host} answers (status {status}).'
    return (f'https://{host} does not answer yet ({reason}). Caddy keeps trying to get the certificate. '
            'Check the A record and that ports 80 and 443 are open, then open the address again in a few minutes.')


def global_block(text):
    """Whether a Caddyfile starts with a global options block of its own (a lone { before any site)."""
    for raw in text.splitlines():
        line = raw.split('#', 1)[0].strip()
        if line:
            return line == '{'
    return False


def describe(command):
    if command[0] == 'install':
        # The reviewed copy in deploy/ holds the same text --apply installs.
        return shlex.join(['sudo', 'install', '-m', '644', command[1], command[2]])
    if command[0] == 'import-first':
        line, caddyfile = 'import ' + command[1], CADDYFILE
        return f'grep -qxF {shlex.quote(line)} {caddyfile} || sudo sed -i {shlex.quote("1i " + line)} {caddyfile}'
    if command[0] == 'import':
        line, caddyfile = 'import ' + command[1], CADDYFILE
        return f'grep -qxF {shlex.quote(line)} {caddyfile} || echo {shlex.quote(line)} | sudo tee -a {caddyfile}'
    return shlex.join(command)


def run_privileged(commands, run=None, out=print):
    import shutil
    run = run or subprocess.run
    if not shutil.which('systemctl') or not shutil.which('sudo'):
        raise ValueError('--apply needs systemd and sudo. Run the printed steps on the server yourself')
    for command in commands:
        out('$ ' + describe(command))
        if command[0] == 'install':
            # The text rendered in this process goes to root through a pipe, so nothing in deploy/ can be swapped in.
            run(['sudo', 'install', '-m', '644', '/dev/stdin', command[2]], input=command[3], text=True, check=True)
        elif command[0] == 'import':
            caddyfile, line = Path(CADDYFILE), 'import ' + command[1]
            if line not in caddyfile.read_text(encoding='utf-8').splitlines():
                run(['sudo', 'tee', '-a', str(caddyfile)], input='\n' + line + '\n', text=True, check=True, stdout=subprocess.DEVNULL)
        elif command[0] == 'import-first':
            # Caddy reads global options only from the first block, so the import goes on line 1.
            caddyfile, line = Path(CADDYFILE), 'import ' + command[1]
            text = caddyfile.read_text(encoding='utf-8')
            if line in text.splitlines():
                continue
            if global_block(text):
                # The endpoint's options (evlet/cli/caddy.py) add the admin API and the one on-demand TLS ask.
                options = command[2] if len(command) > 2 else ''
                if 'strict_sni_host' in text and ('on_demand_tls' not in options or 'on_demand_tls' in text):
                    continue
                inside = options.split('{', 1)[1].rsplit('}', 1)[0].strip('\n') if 'on_demand_tls' in options \
                    else '\tservers :443 {\n\t\tstrict_sni_host on\n\t}'
                raise ValueError(f'{CADDYFILE} has its own global options block. Add these lines inside it, then reload Caddy:\n' + inside)
            run(['sudo', 'sed', '-i', '1i ' + line, str(caddyfile)], check=True)
        else:
            run(command, check=True)


def public_site(root, name, host, *, port=8000, ips=None, apply=False, ask=None, run=None, user=None):
    """Prepare a Caddy site for host: administrator, domain, files, DNS check, then the privileged steps."""
    from ..auth import trusted_proxies_line
    from ..instances import load_runtime
    from . import caddy, proxy
    from .instance import set_domain
    path = child(root, 'instances', name)
    with step('administrator'):
        if has_users(path):
            print(f'Administrator exists. If nobody knows its password, run evlet users set-password {name} admin')
        else:
            password = (ask or ask_admin)()
            print(f'Password set for {create_admin(root, name, password)}')
    with step('domain'):
        changed = set_domain(root, name, host, trusted_proxies_line(proxy.LOCAL))
        print(f'Domain set: {host}' if changed else f'Domain is {host}')
    with step('Caddy and service files'):
        app = load_runtime(root, name, port=port)
        app.database.close()
        account, chosen = service_account(name, user)
        trusted = app.business.auth.trusted_proxies
        texts = {'unit': proxy.systemd_unit(root, name, port, account),
                 'site': proxy.caddy(app.routes, port, name, trusted, global_options=False), 'options': caddy.global_options(root)}
        (root / 'deploy').mkdir(mode=0o755, exist_ok=True)
        site = proxy.write(root / 'deploy' / f'evlet-{name}.caddy', texts['site'])
        proxy.write(root / 'deploy' / GLOBAL_FILE, texts['options'])
        unit = proxy.write(root / 'deploy' / f'evlet-{name}.service', texts['unit'])
        print(f'Wrote {site}\nWrote {unit}')
        note = account_note(account, chosen)
        if note:
            print(note)
        line = proxy.trust_line(trusted)
        if line:
            print(f'Add this line to Instance(...) in instances/{name}/config.py so Evlet sees client addresses:\n    {line},')
        installed_unit, installed_site = installed(name)
        # An earlier --apply installed older files: say so, and restart the service when its unit changed.
        restart = installed_unit.exists() and differs(texts['unit'], installed_unit)
        for text, target in ((texts['site'], installed_site), (texts['unit'], installed_unit)):
            if target.exists() and differs(text, target):
                print(f'{target} is out of date. ' + ('Installing the new file.' if apply else 'Run the steps below, or --apply, to replace it.'))
    with step('DNS check'):
        saved = None if ips else saved_addresses(root)
        if saved:
            print(f'Using the public address saved in deploy/{SERVER_FILE}: ' + ', '.join(saved))
        report, ok = proxy.check(app.routes, ips or saved)
        print(report)
        if not ok:
            raise ValueError(f'{host} has no usable A or AAAA record yet. Point it at this server, or pass --ip with the public address')
        if ips and saved_addresses(root) != sorted({str(ipaddress.ip_address(item)) for item in ips}):
            save_addresses(root, ips)
            print(f'Saved the public address in deploy/{SERVER_FILE}; later runs on this server need no --ip')
    commands = privileged_steps(root, name, texts, restart=restart)
    if not apply:
        print('Review the two files, then run these steps with sudo:')
        print('\n'.join('    ' + describe(command) for command in commands))
        print('Or run the same command again with --apply to run them. Each one is shown first and sudo asks for your password.')
        return
    with step('install the service and Caddy site'):
        run_privileged(commands, run=run)
    print(f'Serving https://{host} through Caddy. Evlet listens on 127.0.0.1:{port} only.')
    print(site_answers(host))


def run(root, args, *, confirm=None, ask=None):
    """Every step after the project exists. main() calls it in the project's own environment."""
    from .app import create_app, get_app
    from .instance import create_instance
    from .install import install
    apps, urls = check(args)
    names = list(apps)
    for name in apps:
        with step(f'app {name}'):
            if child(root, 'apps', name).exists():
                print(f'App exists: {name}')
            else:
                print(f'App created: {create_app(root, name)}')
    for url in urls:
        with step(f'get {url}'):
            existing = fetched_from(root, url)
            if existing:
                print(f'App exists: {existing} from {url}')
            else:
                existing = get_app(root, url, trust=args.trust, confirm=confirm).name
            if existing not in names:
                names.append(existing)
    if not args.instance:
        if getattr(args, 'endpoint', False):
            endpoint_site(root, args, ask=ask)
            return
        print('Next: evlet instance NAME, then evlet install APP --instance NAME')
        return
    name = args.instance
    path = child(root, 'instances', name)
    with step(f'instance {name}'):
        if path.exists():
            print(f'Instance exists: {name}')
        else:
            print(f'Instance created: {create_instance(root, name)}')
    if names:
        from ..instances import read_lock
        with step('install'):
            missing = [item for item in names if item not in read_lock(path)['apps']]
            if missing:
                # One call installs every app with its dependencies in order, behind one trust question and one backup.
                result = install(root, name, app_names=missing, trust=args.trust, confirm=confirm)
                print(f'Instance {name}: installed ' + ', '.join(result['apps']))
                print('Applied migrations: ' + (', '.join(result['migrations']) or 'none; schema is current'))
            else:
                print(f'Instance {name}: ' + ', '.join(names) + ' already installed')
    if args.dev:
        from .serve import serve
        with step('evlet dev'):
            serve(root, name, port=args.port, development=True, link=True)
    elif args.host:
        public_site(root, name, args.host, port=args.port, ips=args.ip, apply=args.apply, ask=ask,
                    user=getattr(args, 'service_user', None))
    elif getattr(args, 'endpoint', False):
        endpoint_site(root, args, ask=ask)
    else:
        where = shlex.quote(str(root))
        print(f'Next: cd {where} && evlet dev --instance {name}\nOr serve it with: evlet serve {name}')


def endpoint_site(root, args, *, ask=None, run=None):
    """--endpoint: make project.db, then serve the endpoint in development, or prepare its Caddy site and its one
    systemd unit for --endpoint-host (docs/operations/project-endpoint.md)."""
    from . import endpoint
    host = getattr(args, 'endpoint_host', None)
    with step('endpoint'):
        made = endpoint.create(root, host=host, port=args.port if args.port != 8000 else None)
        print(('Endpoint created: ' if made else 'Endpoint exists: ') + str(endpoint.database_path(root)))
    if not host:
        print('The endpoint runs every instance of the project; serve it again later with: evlet endpoint')
        with step('evlet endpoint'):
            endpoint.serve(root)
        return
    with step('owner'):
        if endpoint.owner_has_password(root):
            print('The owner (admin) has a password. If nobody knows it, run evlet setup again after removing .evlet/project.sqlite3')
        else:
            endpoint.set_owner_password(root, (ask or ask_admin)())
            print('Password set for the owner (admin)')
    with step('Caddy and service files'):
        account, chosen = service_account('project', getattr(args, 'service_user', None))
        unit, site = endpoint.write_service_files(root, account)
        print(f'Wrote {root / "deploy" / (endpoint.UNIT + ".caddy")}\nWrote {root / "deploy" / (endpoint.UNIT + ".service")}\n'
              f'Wrote {root / "deploy" / GLOBAL_FILE}: Caddy\'s admin API on loopback and the one on-demand TLS ask. The endpoint '
              'adds each instance\'s hosts to Caddy itself, so instances need no Caddy file of their own')
        note = account_note(account, chosen)
        if note:
            print(note)
    commands = endpoint.install_steps(root, unit, site)
    if not args.apply:
        print('Review the three files, then run these steps with sudo:')
        print('\n'.join('    ' + describe(command) for command in commands))
        print('Or run the same command again with --apply to run them. Each one is shown first and sudo asks for your password.')
    else:
        with step('install the endpoint service and Caddy site'):
            run_privileged(commands, run=run)
        print(f'Serving https://{host} through Caddy. The endpoint listens on 127.0.0.1:{endpoint.read_settings(root)["port"]} only.')
    print('Sign in as admin, set up two-step sign-in in Settings, then switch with: evlet project mode production')

"""Keep one customer's instance away from the others on a shared server, with Linux's Landlock and seccomp.

`python -m evlet.sandbox PROJECT INSTANCE PORT -- COMMAND` restricts itself and becomes COMMAND. The limits hold for
that process and everything it starts, and cannot be taken back, so app code runs only inside them. No root and no
second user is needed. See docs/operations/production.md#keeping-customers-apart.
"""

import ctypes
import errno
import os
from pathlib import Path
import platform
import stat
import struct
import sys

MINIMUM = 6  # Landlock's ABI with network ports (4) and signals and abstract sockets (6): Linux 6.12
CREATE, RULE, RESTRICT = 444, 445, 446  # system call numbers, the same on every architecture
EXECUTE, WRITE_FILE, READ_FILE, READ_DIR, REMOVE_DIR, REMOVE_FILE = (1 << bit for bit in range(6))
MAKE_DIR, MAKE_REG, REFER, TRUNCATE = 1 << 7, 1 << 8, 1 << 13, 1 << 14
ALL_FILES = (1 << 16) - 1
BIND_TCP, CONNECT_TCP = 1, 2
SCOPES = 3  # abstract Unix sockets and signals stay inside the sandbox
READ = EXECUTE | READ_FILE | READ_DIR
# No links, devices, sockets or pipes: the project's own processes later open these files with more access than this.
WRITE = READ | WRITE_FILE | REMOVE_DIR | REMOVE_FILE | MAKE_DIR | MAKE_REG | REFER | TRUNCATE
ON_FILE = EXECUTE | WRITE_FILE | READ_FILE | TRUNCATE
# Named files of /etc, because the rest may hold the server's own settings.
SYSTEM = ('/usr', '/bin', '/sbin', '/lib', '/lib64', '/run/systemd/resolve', '/dev/urandom', '/dev/random', '/dev/zero',
          *('/etc/' + name for name in (
              'ssl', 'ca-certificates', 'pki', 'resolv.conf', 'hosts', 'host.conf', 'nsswitch.conf', 'gai.conf', 'services',
              'protocols', 'localtime', 'timezone', 'passwd', 'group', 'mime.types', 'ld.so.cache', 'fonts', 'os-release')))
# DNS, the web, and mail. Every other port is closed, so also the neighbours', the agent's and Caddy's admin API.
PORTS = (53, 80, 443, 25, 465, 587, 2525, 110, 143, 993, 995)


class _Ruleset(ctypes.Structure):
    _fields_ = [('files', ctypes.c_uint64), ('network', ctypes.c_uint64), ('scoped', ctypes.c_uint64)]


class _Path(ctypes.Structure):
    _pack_ = 1
    _fields_ = [('access', ctypes.c_uint64), ('descriptor', ctypes.c_int32)]


class _Port(ctypes.Structure):
    _fields_ = [('access', ctypes.c_uint64), ('port', ctypes.c_uint64)]


class _Filter(ctypes.Structure):
    _fields_ = [('length', ctypes.c_ushort), ('code', ctypes.c_void_p)]


# Per architecture: its audit number, and the numbers of socket and prlimit64. io_uring_setup is 425 on both.
MACHINES = {'x86_64': (0xC000003E, 41, 302), 'aarch64': (0xC00000B7, 198, 261)}


def _filter():
    """Refuse what Landlock leaves open: Unix sockets by path (a service manager's, a container engine's), io_uring, which
    could open them unseen, and changing another process's limits."""
    audit, socket, prlimit = MACHINES[platform.machine()]
    load, equal, above, answer = 0x20, 0x15, 0x35, 0x06
    allow, refuse = 0x7FFF0000, 0x00050000 | errno.EPERM
    return (  # (operation, jump when true, jump when false, value); a system call's number is at 0, its arguments from 16
        (load, 0, 0, 4), (equal, 0, 10, audit),
        (load, 0, 0, 0), (above, 8, 0, 0x40000000), (equal, 7, 0, 425),
        (equal, 0, 2, socket), (load, 0, 0, 16), (equal, 4, 3, 1),
        (equal, 0, 2, prlimit), (load, 0, 0, 16), (equal, 0, 1, 0),
        (answer, 0, 0, allow), (answer, 0, 0, refuse))


def _call(number, *arguments):
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    result = libc.syscall(ctypes.c_long(number), *arguments)
    if result < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    return result


def _control(option, *arguments):
    libc = ctypes.CDLL(None, use_errno=True)
    values = [ctypes.c_ulong(item) if isinstance(item, int) else item for item in arguments]
    if libc.prctl(ctypes.c_int(option), *values, *[ctypes.c_ulong(0)] * (4 - len(values))):
        raise OSError(ctypes.get_errno(), f'prctl {option} failed')


def version():
    """The Landlock ABI of this kernel, 0 without it."""
    if not sys.platform.startswith('linux'):
        return 0
    try:
        return _call(CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    except OSError:
        return 0


def problem():
    """Why this server cannot keep customers apart, or None."""
    found = version()
    if found and platform.machine() not in MACHINES:
        return f'This server cannot keep customers apart: Evlet supports it on {" and ".join(MACHINES)}, not {platform.machine()}'
    if found >= MINIMUM:
        return None
    return (f'This server cannot keep customers apart: it needs Linux 6.12 or later with Landlock (ABI {MINIMUM}), and this '
            f'kernel offers {"ABI " + str(found) if found else "none"}. Ubuntu 26.04 has it')


def restrict(*, read=(), write=(), devices=(), connect=PORTS, bind=()):
    """Limit this process and its children for good: files under read and write, TCP to the connect ports, and
    listening on the bind ports. A path that does not exist is left out. Call it before any thread starts."""
    reason = problem()
    if reason:
        raise OSError(reason)
    attributes = _Ruleset(ALL_FILES, BIND_TCP | CONNECT_TCP, SCOPES)
    ruleset = _call(CREATE, ctypes.byref(attributes), ctypes.c_size_t(ctypes.sizeof(attributes)), ctypes.c_uint32(0))
    try:
        for paths, access in ((read, READ), (write, WRITE), (devices, READ_FILE | WRITE_FILE)):
            for path in paths:
                try:
                    descriptor = os.open(path, os.O_PATH | os.O_CLOEXEC)
                except FileNotFoundError:
                    continue
                try:
                    allowed = access if stat.S_ISDIR(os.fstat(descriptor).st_mode) else access & ON_FILE
                    rule = _Path(allowed, descriptor)
                    _call(RULE, ctypes.c_int(ruleset), ctypes.c_int(1), ctypes.byref(rule), ctypes.c_uint32(0))
                finally:
                    os.close(descriptor)
        for ports, access in ((connect, CONNECT_TCP), (bind, BIND_TCP)):
            for port in ports:
                rule = _Port(access, port)
                _call(RULE, ctypes.c_int(ruleset), ctypes.c_int(2), ctypes.byref(rule), ctypes.c_uint32(0))
        _control(38, 1)  # PR_SET_NO_NEW_PRIVS: no sudo or other set-user-id program from here on
        _call(RESTRICT, ctypes.c_int(ruleset), ctypes.c_uint32(0))
        code = b''.join(struct.pack('=HBBI', *step) for step in _filter())
        program = _Filter(len(code) // 8, ctypes.cast(ctypes.c_char_p(code), ctypes.c_void_p))
        _control(22, 2, ctypes.byref(program))  # PR_SET_SECCOMP, SECCOMP_MODE_FILTER
    finally:
        os.close(ruleset)


def python_folders():
    """Where this Python and its packages are, wherever the server keeps them."""
    folders = {sys.prefix, sys.base_prefix, str(Path(__file__).resolve().parent), *(entry for entry in sys.path if entry and Path(entry).is_dir())}
    return sorted(folders | {str(Path(folder).resolve()) for folder in folders})


def instance_paths(root, name):
    """(read, write) of the instance NAME: the project's code to read, its own data to write.

    Its config.py, routes.py, apps.lock and control.key stay read-only: the project's own processes run or trust them."""
    root = Path(root).resolve()
    own = root / 'instances' / name
    read = [own, root / 'project.json', root / 'apps', root / '.evlet' / 'builds', root / '.evlet' / 'current.json']
    return [str(path) for path in read], [str(own / folder) for folder in WRITABLE]


WRITABLE = ('data', 'files', 'sites', 'tmp')


def environment(given):
    """The variables app code may see. The server's own, such as the credentials in an environment file, stay outside."""
    return {name: value for name, value in given.items()
            if name in ('PATH', 'LANG', 'LANGUAGE', 'TZ') or name.startswith(('EVLET_', 'LC_', 'PYTHON', 'SSL_CERT_'))}


def enter(root, name, port):
    """Restrict this process to the instance NAME of the project at root, serving on port."""
    if os.environ.get('EVLET_SECRET_KEY'):
        raise OSError('EVLET_SECRET_KEY would give every customer the same key. Remove it, so that each instance uses its own secret.key')
    own = Path(root).resolve() / 'instances' / name
    for folder in WRITABLE:
        path = own / folder
        if path.is_symlink():
            raise OSError(f'{path} is a link')
        path.mkdir(mode=0o700, exist_ok=True)
    # The instance shares this lock while it serves, and may only open it.
    os.close(os.open(own / '.evlet.lock', os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))
    read, write = instance_paths(root, name)
    restrict(read=[*SYSTEM, *python_folders(), *read], write=write, devices=('/dev/null',), bind=(port,))
    kept = environment(os.environ)
    os.environ.clear()
    os.environ.update(kept, TMPDIR=str(own / 'tmp'), HOME=str(own / 'tmp'))


def main(arguments):
    root, name, port, separator, *command = arguments
    if separator != '--' or not command:
        raise SystemExit('Usage: python -m evlet.sandbox PROJECT INSTANCE PORT -- COMMAND')
    try:
        enter(root, name, int(port))
    except OSError as exc:
        raise SystemExit(str(exc)) from None
    os.execv(command[0], command)


if __name__ == '__main__':
    main(sys.argv[1:])

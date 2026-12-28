"""Supervisors: child processes on 127.0.0.1 that are watched and restarted.

ProcessSupervisor is the shared part: a level runs the level below as children (docs/concepts/levels.md).
Supervisor is the project endpoint's, with each instance as a child. Crashed children restart after 1, 2, 5, 10
then 30 seconds. See docs/operations/project-endpoint.md#the-supervisor.
"""

from collections import deque
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import threading
import time

BACKOFF = (1, 2, 5, 10, 30)
STEADY = 60.0
LINES = 2000
STOP_SECONDS = 15.0


class Child:
    def __init__(self, name, port):
        self.name, self.port = name, port
        self.process = None
        self.wanted = False
        self.crashes = 0
        self.restarts = 0
        self.started = None
        self.next_start = None
        self.exit_code = None
        self.lines = deque(maxlen=LINES)
        self.key = secrets.token_urlsafe(32)  # what the child calls its supervisor with; kept in memory only

    @property
    def state(self):
        if self.process is not None and self.process.poll() is None:
            return 'running'
        if self.wanted:
            return 'restarting' if self.next_start is not None else 'starting'
        return 'stopped'


class ProcessSupervisor:
    """Run, watch and restart named children. A subclass gives command(child), and may give prepare(child), run
    before each start, and directory(child), the working directory (root by default).

    label names the supervising level in the lines it adds to a child's output."""

    label = 'supervisor'

    def __init__(self, root, ports, *, python=None, backoff=BACKOFF, steady=STEADY, poll=0.5):
        self.root = Path(root)
        self.python = python or sys.executable
        self.backoff, self.steady, self.poll = tuple(backoff), steady, poll
        self.children = {name: Child(name, port) for name, port in ports.items()}
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.watcher = None

    def command(self, child):
        raise NotImplementedError

    def prepare(self, child):
        """Called before each start of child."""

    def directory(self, child):
        return self.root

    def environment(self, child):
        return {**os.environ, 'PYTHONUNBUFFERED': '1'}

    # ---------- lifecycle of the supervisor ----------

    def start_all(self, names=None):
        for name in sorted(self.children if names is None else names):
            self.start(name)
        if self.watcher is None:
            self.watcher = threading.Thread(target=self.watch, name='evlet-supervisor', daemon=True)
            self.watcher.start()

    def stop_all(self):
        self.stopping.set()
        for name in sorted(self.children):
            self.stop(name)
        if self.watcher is not None:
            self.watcher.join(timeout=5)

    def add(self, name, port):
        """Start supervising an instance created after the endpoint started."""
        with self.lock:
            if name not in self.children:
                self.children[name] = Child(name, port)
        return self.children[name]

    # ---------- one child ----------

    def child(self, name):
        found = self.children.get(name)
        if found is None:
            raise ValueError(self.missing(name))
        return found

    def start(self, name):
        child = self.child(name)
        with self.lock:
            child.wanted, child.next_start = True, None
            if child.state != 'running':
                self._spawn(child)
        return child

    def stop(self, name):
        child = self.child(name)
        with self.lock:
            child.wanted, child.next_start = False, None
            process = child.process
        if process is not None and process.poll() is None:
            self._signal(process, signal.SIGTERM)
            try:
                process.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                self._signal(process, signal.SIGKILL)
                process.wait()
        if process is not None:
            child.exit_code = process.returncode
        return child

    def restart(self, name):
        self.stop(name)
        return self.start(name)

    @contextmanager
    def paused(self, names):
        """Stop the named children for an operation that needs the exclusive lock, and start them again afterwards."""
        stopped = [name for name in names if name in self.children and self.children[name].wanted]
        for name in stopped:
            self.stop(name)
        try:
            yield stopped
        finally:
            if not self.stopping.is_set():
                for name in stopped:
                    self.start(name)

    def logs(self, name, count=200):
        return list(self.child(name).lines)[-count:]

    def missing(self, name):
        return f'Nothing named {name} is supervised here'

    def shown(self, command):
        """The part of a child's command shown in its output when it starts."""
        return command

    def _spawn(self, child):
        self.prepare(child)
        command = self.command(child)
        child.lines.append(f'[{self.label}] starting: {" ".join(self.shown(command))}')
        process = subprocess.Popen(command, cwd=self.directory(child), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, env=self.environment(child), start_new_session=True)
        child.process, child.started, child.exit_code = process, time.monotonic(), None
        threading.Thread(target=self._read, args=(child, process), name=f'evlet-{child.name}-output', daemon=True).start()

    @staticmethod
    def _read(child, process):
        for raw in process.stdout:
            child.lines.append(raw.decode('utf-8', 'replace').rstrip('\n'))
        process.stdout.close()

    @staticmethod
    def _signal(process, number):
        try:
            os.killpg(process.pid, number)  # the child and the reloader's worker
        except (ProcessLookupError, PermissionError):
            pass

    def watch(self):
        while not self.stopping.wait(self.poll):
            for child in list(self.children.values()):
                with self.lock:
                    self._check(child)

    def _check(self, child):
        process = child.process
        if not child.wanted:
            return
        if process is not None and process.poll() is None:
            if child.crashes and time.monotonic() - child.started >= self.steady:
                child.crashes = 0
            return
        now = time.monotonic()
        if child.next_start is None:
            child.exit_code = process.returncode if process is not None else None
            if process is not None:
                self._signal(process, signal.SIGKILL)  # what the child left behind, such as the reloader's worker
            pause = self.backoff[min(child.crashes, len(self.backoff) - 1)]
            child.crashes += 1
            child.next_start = now + pause
            child.lines.append(f'[{self.label}] {child.name} exited with code {child.exit_code}; starting it again in {pause} s')
        elif now >= child.next_start:
            child.next_start = None
            child.restarts += 1
            try:
                self._spawn(child)
            except Exception as exc:  # out of processes or files: try again later, never end the watcher
                pause = self.backoff[min(child.crashes, len(self.backoff) - 1)]
                child.crashes += 1
                child.next_start = now + pause
                child.lines.append(f'[{self.label}] {child.name} could not start ({exc}); trying again in {pause} s')


class Supervisor(ProcessSupervisor):
    """The project endpoint's: each instance as `evlet dev` (development) or `evlet serve --jobs` (production)."""

    label = 'endpoint'

    def __init__(self, root, ports, *, development, address=None, python=None, backoff=BACKOFF, steady=STEADY, poll=0.5):
        super().__init__(root, ports, python=python, backoff=backoff, steady=steady, poll=poll)
        self.development = development
        self.address = address  # the endpoint's own http://127.0.0.1:PORT, for the instances' custom app tools

    def command(self, child):
        base = [self.python, '-P', '-m', 'evlet', '--project', str(self.root)]
        if self.development:
            return [*base, 'dev', child.name, '--no-link', '--port', str(child.port)]
        command = [*base, 'serve', child.name, '--jobs', '--port', str(child.port)]
        if not self.apart():
            return command
        return [self.python, '-P', '-m', 'evlet.sandbox', str(self.root), child.name, str(child.port), '--', *command]

    def apart(self):
        """Whether each instance runs in a sandbox: in shared hosting, where the server can (evlet/sandbox.py)."""
        from ..instances import shared_project
        from ..sandbox import problem
        return not self.development and shared_project(self.root) and problem() is None

    def shown(self, command):
        return command[3:]

    def prepare(self, child):
        from .channel import token
        token(self.root, child.name)  # the instance's management token (evlet/cli/channel.py), before it starts
        from ..instances import shared_project
        from ..sandbox import problem
        if not self.development and shared_project(self.root) and (reason := problem()):
            child.lines.append(f'[{self.label}] {child.name} runs without a sandbox. {reason}')

    def environment(self, child):
        environment = super().environment(child)
        environment.pop('EVLET_DELEGATED_PROJECT', None)
        from ..app_tools import ENDPOINT, KEY
        environment.pop(ENDPOINT, None)
        if self.address is not None:
            environment.update({ENDPOINT: self.address, KEY: child.key})
        return environment

    def missing(self, name):
        return f'The endpoint runs no instance named {name}'

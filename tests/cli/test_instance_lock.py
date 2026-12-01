"""The instance lock across processes: servers share it, lifecycle commands take it alone (POSIX and Windows)."""

import subprocess
import sys

from evlet.cli.project import instance_guard

CHILD = '''
import sys
from pathlib import Path
from evlet.cli.project import instance_guard
try:
    with instance_guard(Path(sys.argv[1]), serving=sys.argv[2] == 'serving'):
        print('acquired')
except ValueError:
    print('busy')
'''


def in_child(path, serving):
    """Try the lock in another process while this one holds its own."""
    result = subprocess.run([sys.executable, '-c', CHILD, str(path), 'serving' if serving else 'changing'],
                            check=True, capture_output=True, text=True, timeout=60)
    return result.stdout.strip()


def test_servers_share_the_lock_and_block_lifecycle_changes(tmp_path):
    with instance_guard(tmp_path, serving=True):
        assert in_child(tmp_path, True) == 'acquired'
        assert in_child(tmp_path, False) == 'busy'
    assert in_child(tmp_path, False) == 'acquired'


def test_a_lifecycle_change_excludes_servers_and_other_commands(tmp_path):
    with instance_guard(tmp_path):
        assert in_child(tmp_path, True) == 'busy'
        assert in_child(tmp_path, False) == 'busy'
    assert in_child(tmp_path, True) == 'acquired'


def test_repeated_locking_does_not_grow_the_lock_file(tmp_path):
    for _ in range(20):
        with instance_guard(tmp_path):
            pass
    assert (tmp_path / '.evlet.lock').stat().st_size <= 1

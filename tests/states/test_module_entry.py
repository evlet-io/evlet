"""`python -m evlet` started inside an app folder keeps the working directory off sys.path."""

import os
import subprocess
import sys

import pytest

from support import ROOT

pytestmark = pytest.mark.slow


def run(probe, cwd):
    return subprocess.run([sys.executable, '-c', probe], cwd=cwd, capture_output=True, text=True, timeout=60,
                          env={**os.environ, 'PYTHONPATH': str(ROOT)})


def test_module_entry_drops_the_working_directory_from_sys_path(tmp_path):
    probe = ("import os, sys, runpy, evlet.cli; sys.path[:] = [os.getcwd()] + [p for p in sys.path if p]; "
             "evlet.cli.main = lambda: print(os.getcwd() in sys.path or '' in sys.path); runpy.run_module('evlet', run_name='__main__')")
    result = run(probe, tmp_path)
    assert result.stdout.strip() == 'False', result.stderr


def test_the_source_checkout_playground_loads_without_the_working_directory(tmp_path):
    probe = "import sys; sys.path[:] = [p for p in sys.path if p]; from evlet.cli.playground import modules; print(len(modules()))"
    result = run(probe, tmp_path)
    assert result.stdout.strip() == '3', result.stderr

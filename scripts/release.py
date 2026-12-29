"""Release Evlet: check, build, verify, tag, push and upload to PyPI with one command.

    python3 scripts/release.py            # from a clean checkout of main
    python3 scripts/release.py --dry-run  # everything except the tag, the push and the upload

Needs Node 22 or 24 with npm, the project .venv (CONTRIBUTING.md, Install for development) and PyPI
credentials in ~/.pypirc or TWINE_USERNAME and TWINE_PASSWORD. It stops at the first failure."""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = 'Scripts' if os.name == 'nt' else 'bin'
VENV = ROOT / '.venv' / BIN / ('python.exe' if os.name == 'nt' else 'python')
SETUP = ('python3 -m venv .venv && .venv/bin/python -m pip install --require-hashes -r requirements-dev.lock'
         ' && .venv/bin/python -m pip install --no-build-isolation --no-deps -e .')


class Stop(Exception):
    pass


def project_version(pyproject: str) -> str:
    return tomllib.loads(pyproject)['project']['version']


def has_section(changelog: str, version: str) -> bool:
    """Whether CHANGELOG.md has a `## <version>` heading (a date may follow)."""
    return re.search(rf'^## {re.escape(version)}(?:\s|$)', changelog, re.MULTILINE) is not None


def refusal(*, branch, dirty, local, remote, version, tags, changelog):
    """Why this checkout cannot be released, or None. tags: the v-tags that exist locally or on origin."""
    if branch != 'main':
        return f'Release from main, not {branch}.'
    if dirty:
        return 'The worktree has changes: commit or remove them first.'
    if local != remote:
        return 'Local main is not origin/main: pull or push first.'
    if f'v{version}' in tags:
        return f'v{version} is already tagged: raise the version in pyproject.toml first.'
    if not has_section(changelog, version):
        return f'CHANGELOG.md has no "## {version}" section.'
    return None


def run(*args, cwd=ROOT, show=False):
    """Run a command; its output is shown only when it fails (or with show, as it runs)."""
    if show:
        if subprocess.run(args, cwd=cwd).returncode:
            raise Stop(f'{" ".join(map(str, args))} failed.')
        return ''
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if result.returncode:
        raise Stop(f'{" ".join(map(str, args))} failed:\n{result.stdout}{result.stderr}'.rstrip())
    return result.stdout.strip()


def step(text):
    print(f'- {text}', flush=True)


def release(dry_run):
    step('Check the checkout')
    git = shutil.which('git') or 'git'
    run(git, 'fetch', '--quiet', 'origin', 'main')
    version = project_version((ROOT / 'pyproject.toml').read_text())
    tag = f'v{version}'
    remote_tags = run(git, 'ls-remote', '--tags', 'origin', f'refs/tags/{tag}')
    problem = refusal(branch=run(git, 'rev-parse', '--abbrev-ref', 'HEAD'), dirty=run(git, 'status', '--porcelain'),
                      local=run(git, 'rev-parse', 'HEAD'), remote=run(git, 'rev-parse', 'origin/main'), version=version,
                      tags=set(run(git, 'tag', '--list', tag).split()) | ({tag} if remote_tags else set()),
                      changelog=(ROOT / 'CHANGELOG.md').read_text())
    if problem:
        raise Stop(problem)
    if not VENV.exists():
        raise Stop(f'No .venv. Set it up from the repository root:\n  {SETUP}')
    try:
        run(VENV, '-c', 'import build, twine')
    except Stop:
        raise Stop(f'The .venv lacks build or twine. Install the dev lock again:\n  {SETUP}') from None

    npm = shutil.which('npm')
    if not npm:
        raise Stop('npm is not on PATH: install Node 22 or 24.')
    step('Build the browser assets (npm ci, npm run build)')
    run(npm, 'ci', cwd=ROOT / 'frontend')
    run(npm, 'run', 'build', cwd=ROOT / 'frontend')

    step(f'Build Evlet {version} into dist/')
    shutil.rmtree(ROOT / 'dist', ignore_errors=True)
    run(VENV, '-m', 'build', '--no-isolation', '--outdir', 'dist')
    files = sorted((ROOT / 'dist').iterdir())
    wheels = [path for path in files if path.name == f'evlet-{version}-py3-none-any.whl']
    if len(files) != 2 or not wheels or not (ROOT / 'dist' / f'evlet-{version}.tar.gz').exists():
        raise Stop(f'dist/ should hold the wheel and sdist of {version}: {[path.name for path in files]}')
    if run(git, 'status', '--porcelain'):
        raise Stop('The build changed tracked files:\n' + run(git, 'status', '--short'))

    step('Check the wheel in a new virtual environment')
    with tempfile.TemporaryDirectory(prefix='evlet-release-') as folder:
        python = Path(folder) / BIN / VENV.name
        run(sys.executable, '-m', 'venv', folder)
        run(python, '-m', 'pip', 'install', '--quiet', wheels[0])
        run(python, '-I', 'scripts/check_package.py')
        run(python, '-I', 'scripts/smoke_cli.py')
        run(python, '-I', 'scripts/smoke_document.py')
    run(VENV, 'scripts/check_flat_package.py', wheels[0])
    run(VENV, '-m', 'twine', 'check', '--strict', *files)

    if dry_run:
        step(f'Dry run: Evlet {version} is ready; not tagged, pushed or uploaded.')
        return
    step(f'Tag and push {tag}')
    run(git, 'tag', '-a', tag, '-m', f'Evlet {version}')
    run(git, 'push', 'origin', tag)
    step('Upload to PyPI')
    try:
        run(VENV, '-m', 'twine', 'upload', '--non-interactive', *files, show=True)
    except Stop:
        raise Stop(f'{tag} is pushed but the upload failed. Fix it, then: .venv/bin/python -m twine upload dist/*')
    step(f'Released Evlet {version}.')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build, check, tag and publish the version in pyproject.toml.')
    parser.add_argument('--dry-run', action='store_true', help='everything except the tag, the push and the upload')
    try:
        release(parser.parse_args(argv).dry_run)
    except Stop as stop:
        print(f'Stopped: {stop}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

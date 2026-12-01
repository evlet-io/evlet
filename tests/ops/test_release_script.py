"""scripts/release.py: the checks that decide whether a checkout can be released."""

import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location('release', Path(__file__).parents[2] / 'scripts/release.py')
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)

CHANGELOG = '# Changelog\n\n## 0.4.23 (01-12-2026)\n\n- Things.\n\n## 0.4.21\n'
READY = dict(branch='main', dirty='', local='abc', remote='abc', version='0.4.23', tags=set(), changelog=CHANGELOG)


def test_the_version_comes_from_pyproject():
    assert release.project_version('[project]\nname = "evlet"\nversion = "0.4.23"\n') == '0.4.23'


def test_a_changelog_section_needs_the_exact_version_heading():
    assert release.has_section(CHANGELOG, '0.4.23') and release.has_section(CHANGELOG, '0.4.21')
    assert not release.has_section(CHANGELOG, '0.4.2') and not release.has_section(CHANGELOG, '0.4.22')
    assert not release.has_section('- see 0.4.24\n### 0.4.24\n', '0.4.24')


def test_a_ready_checkout_passes():
    assert release.refusal(**READY) is None


@pytest.mark.parametrize('change, message', [
    ({'branch': 'release/0.4.23'}, 'Release from main'),
    ({'dirty': ' M CHANGELOG.md'}, 'worktree has changes'),
    ({'remote': 'def'}, 'not origin/main'),
    ({'tags': {'v0.4.23'}}, 'already tagged'),
    ({'version': '0.4.24'}, 'no "## 0.4.24" section'),
])
def test_a_checkout_that_is_not_ready_is_refused(change, message):
    assert message in release.refusal(**{**READY, **change})

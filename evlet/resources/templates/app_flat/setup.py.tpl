from pathlib import Path

from setuptools import find_packages, setup

# The areas Evlet discovers in a flat app (evlet/builds.py AREAS), as packages or single modules.
AREAS = {'models', 'reports', 'services', 'migrations', 'workspaces', 'roles', 'frontends', 'connectors', 'prints', 'pages'}
# Folders that are never app data: build output, tests and installed tools.
SKIP = {'build', 'dist', 'tests', 'node_modules', '__pycache__'}


def data_files():
    """The non-Python files in the app's folders, such as a static frontend's dist or print assets."""
    return sorted(str(path) for path in Path('.').rglob('*') if path.is_file() and len(path.parts) > 1
                  and path.suffix not in ('.py', '.pyc')
                  and not any(part in SKIP or part.startswith('.') or part.endswith('.egg-info') for part in path.parts))


setup(packages=['{{name}}', *['{{name}}.' + name for name in find_packages('.') if name.split('.')[0] in AREAS]],
      package_data={'{{name}}': data_files()})

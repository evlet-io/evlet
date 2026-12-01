from setuptools import find_packages, setup

# The areas Evlet discovers in a flat app (evlet/builds.py AREAS), as packages or single modules.
AREAS = {'models', 'reports', 'services', 'migrations', 'workspaces', 'roles', 'frontends', 'connectors', 'prints'}
setup(packages=['{{name}}', *['{{name}}.' + name for name in find_packages('.') if name.split('.')[0] in AREAS]])

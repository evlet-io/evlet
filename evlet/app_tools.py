"""The instance's side of its custom app tools (docs/guides/custom-apps.md).

An instance cannot replace the code it runs, so each tool is a call to the project endpoint, which runs the instance
and gave its process an address and a key of its own (evlet/cli/supervisor.py). The key names the instance there.
"""

import json
import os
import urllib.error
import urllib.request

from .connector import ConnectorError

ENDPOINT, KEY = 'EVLET_ENDPOINT', 'EVLET_ENDPOINT_KEY'
ROUTE = '/_/project/custom-apps'
UNAVAILABLE = 'The project endpoint does not answer, so custom apps cannot be managed now'


class AppTools:
    def __init__(self, address, key):
        self.address, self.key = address, key

    @classmethod
    def from_environment(cls):
        """The tools of a process a project endpoint runs, or None without one."""
        address, key = os.environ.get(ENDPOINT), os.environ.get(KEY)
        return cls(address, key) if address and key else None

    def call(self, name, arguments):
        request = urllib.request.Request(self.address + ROUTE, method='POST', data=json.dumps({'tool': name, 'arguments': arguments}).encode(),
                                         headers={'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=30) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            try:
                message = json.loads(error.read())['error']
            except (ValueError, KeyError, TypeError):
                message = UNAVAILABLE
            raise ConnectorError(error.code, message) from None
        except (urllib.error.URLError, OSError, ValueError):
            raise ConnectorError(503, UNAVAILABLE) from None

"""Generate the declarative document contract from authenticated ASGI responses."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from support_states import Order, collect
from support import http, PASSWORD
from evlet import Registry, Database, LocalAuth, Application
from evlet.identity import sequential_ids
from evlet.audit import fixed_times


def main():
    # Ids count up per table, so the recording only changes when the responses do.
    with TemporaryDirectory() as directory, sequential_ids(), fixed_times():
        db = Database(Path(directory) / 'fixture.sqlite3', Registry(Order))
        app = Application(db, auth=LocalAuth(db, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True))
        app.initialize()
        http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})
        path = Path(__file__).resolve().parents[1] / 'tests/fixtures/document-contract.json'
        path.write_text(json.dumps(collect(app), indent=2) + '\n')


if __name__ == '__main__': main()

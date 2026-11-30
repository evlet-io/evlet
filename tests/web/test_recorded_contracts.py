"""Recorded responses the browser tests replay (tests/fixtures, frontend/src/evlet/tests) equal what the server sends now."""

import json
import re
import sys

import support
from support import FIXTURES, ROOT

FRONTEND = ROOT / 'frontend/src/evlet/tests'
ACTIVITY_TIME = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z')


def without_activity_times(value):
    """Activity entries carry the moment they were written; everything else must match exactly."""
    if isinstance(value, dict):
        return {key: 'at' if key == 'at' and isinstance(item, str) and ACTIVITY_TIME.fullmatch(item) else without_activity_times(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [without_activity_times(item) for item in value]
    return value


def test_playground_schema_and_record_fixtures():
    from scripts.generate_ui_fixtures import generate
    recorded = generate()
    stale = [name for name in ('ui-fixture.json', 'record-fixture.json') if json.loads((FIXTURES / name).read_text()) != recorded[name]]
    assert not stale, f'{stale}: run python -m scripts.generate_ui_fixtures'


def test_ui_framework_fixtures():
    from scripts.generate_ui_framework_fixtures import generate
    recorded = json.loads(json.dumps(generate()))
    stale = [name for name in ('api-fixture.json', 'screens-fixture.json')
             if without_activity_times(json.loads((FRONTEND / name).read_text())) != without_activity_times(recorded[name])]
    assert not stale, f'{stale}: run python -m scripts.generate_ui_framework_fixtures'


def test_model_and_business_schema_fixtures(tmp_path, monkeypatch):
    from evlet import User
    from examples.playground.app import create_app
    from examples.playground.models import registry
    assert json.loads((FIXTURES / 'test-schema.json').read_text()) == registry.ui_schema()
    monkeypatch.setenv('EVLET_DATABASE', str(tmp_path / 'schema.sqlite3'))
    app = create_app()
    try:
        assert json.loads((FIXTURES / 'test-business-schema.json').read_text()) == app.business.schema(User(1, 'editor', 'editor'))
    finally:
        app.database.close()


def test_lifecycle_fixture(monkeypatch):
    # Share this process's support module (and its lowered scrypt cost) with the script.
    monkeypatch.setitem(sys.modules, 'tests.support', support)
    from scripts.generate_lifecycle_fixtures import normalize, record
    recorded = json.loads((FRONTEND / 'lifecycle-fixture.json').read_text())
    assert recorded == json.loads(json.dumps(normalize(record()))), 'Run python -m scripts.generate_lifecycle_fixtures'


def test_testcrm_fixture_scenarios(tmp_path):
    """The testCRM recording depends on the day it was made, so the scenarios are compared by their requests and statuses."""
    from evlet.audit import fixed_times
    from evlet.identity import sequential_ids
    from evlet.instances import activate_generation
    from scripts import generate_testcrm_fixtures as recording, testcrm
    from support_web import forget_modules

    def requests(out):
        return {name: [{key: response.get('status') for key, response in phase.items()} for phase in phases]
                for name, phases in out.items() if name not in ('schemas', 'ids')}
    app = testcrm.build(tmp_path / 'project', frontend_port=8000)
    out = {}
    try:
        with activate_generation(app), sequential_ids(), fixed_times():
            app.initialize()
            testcrm.seed(app, recording.PASSWORD, big_lines=150)
            recording.record(app, out)
    finally:
        app.database.close()
        forget_modules('testcrm')
    out = json.loads(json.dumps(out))
    recorded = json.loads(recording.OUTPUT.read_text())
    assert requests(recorded) == requests(out) and recorded['ids'] == out['ids'], 'Run python -m scripts.generate_testcrm_fixtures'
    assert set(recorded['schemas']) == set(recording.SCHEMAS)

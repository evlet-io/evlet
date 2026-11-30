"""The app-facing API (docs/reference/api-stability.md) matches its snapshot, so every change is deliberate.

After an intended change, regenerate the snapshot and add a CHANGELOG entry:

    .venv/bin/python tests/guards/test_public_api.py
"""

from pathlib import Path
import inspect
import json
import re
import sys

import evlet
import evlet.fields

SNAPSHOT = Path(__file__).resolve().parents[1] / "fixtures" / "public-api.json"
REGENERATE = ".venv/bin/python tests/guards/test_public_api.py"

# Session methods trusted code calls (`with database.transaction() as tx`); Session is not exported.
SESSION = ("aggregate", "count", "create", "delete", "get", "insert_many", "list", "lock", "reserve_ids",
           "unlocked_periods", "update")

# Context members only trusted handler code uses (`self.context` in a hook or @action); Context is not exported.
CONTEXT = ("session", "move")

# Methods and decorators apps call on exported names, beyond their constructors.
MEMBERS = {"Model": ("to_dict",), "Child": ("to_dict",), "Prompt": ("load", "submit"), "State": ("Step", "Move", "Rule", "Level", "Remark"), "state": ("exit",)}


def signature(value):
    if inspect.isclass(value):
        if issubclass(value, BaseException):
            return "exception"
        # Fields wrap __init__ in a __new__ that records arguments, so read __init__.
        if value.__init__ is object.__init__:
            return f"class{inspect.signature(value)}"
        found = inspect.signature(value.__init__)
        return f"class{found.replace(parameters=tuple(found.parameters.values())[1:])}"
    if callable(value):
        return f"def{inspect.signature(value)}"
    if hasattr(value, "keys"):
        return f"{type(value).__name__}{sorted(value)}"
    return type(value).__name__


def normalise(text):
    # Drop memory addresses of sentinels and private module paths that differ between Python versions.
    return re.sub(r"\b(\w+)(?:\._\w+)+\.", r"\1.", re.sub(r" at 0x[0-9a-f]+", "", text))


def current():
    # Every field forwards its keywords to Field, which is not exported itself.
    api = {"evlet": {}, "evlet.fields": {"Field": normalise(signature(evlet.fields.Field))}}
    for name in sorted(evlet.__all__):
        api["evlet"][name] = normalise(signature(getattr(evlet, name)))
    for owner, names in MEMBERS.items():
        for name in names:
            api["evlet"][f"{owner}.{name}"] = normalise(signature(getattr(getattr(evlet, owner), name)))
    from evlet.database import Session
    api["evlet.Session"] = {name: normalise(signature(getattr(Session, name))) for name in SESSION}
    from evlet.documents import Context
    api["evlet.Context"] = {name: type(inspect.getattr_static(Context, name)).__name__ for name in CONTEXT}
    # The options a model's Meta may declare, such as api and period.
    from evlet.ui.metadata import META_OPTIONS
    api["evlet"]["Model.Meta"] = f"options{sorted(META_OPTIONS)}"
    return api


def test_public_api_matches_snapshot():
    expected = json.loads(SNAPSHOT.read_text())
    actual = current()
    lines = []
    for module in ("evlet", "evlet.fields", "evlet.Session", "evlet.Context"):
        before, after = expected.get(module, {}), actual[module]
        for name in sorted(before.keys() - after.keys()):
            lines.append(f"  removed {module}.{name}")
        for name in sorted(after.keys() - before.keys()):
            lines.append(f"  added   {module}.{name}: {after[name]}")
        for name in sorted(before.keys() & after.keys()):
            if before[name] != after[name]:
                lines.append(f"  changed {module}.{name}:\n    was {before[name]}\n    now {after[name]}")
    assert not lines, (
        "The public API changed:\n" + "\n".join(lines) + "\n\n"
        "Apps depend on these names (docs/reference/api-stability.md). A removed or changed name or argument must keep "
        "working with a DeprecationWarning for at least one minor release before it goes. If the change is "
        f"intended, regenerate the snapshot with `{REGENERATE}` and add a CHANGELOG.md entry that says what "
        "apps must change.")


def test_exports_resolve_and_are_unique():
    assert len(evlet.__all__) == len(set(evlet.__all__))
    assert [name for name in evlet.__all__ if not hasattr(evlet, name)] == []


def test_snapshot_failure_explains_the_policy(monkeypatch):
    monkeypatch.setattr(evlet, "__all__", [name for name in evlet.__all__ if name != "Model"])
    try:
        test_public_api_matches_snapshot()
    except AssertionError as error:
        message = str(error)
    else:
        raise AssertionError("Removing an export must fail the public API test")
    assert "removed evlet.Model" in message
    assert "docs/reference/api-stability.md" in message and "DeprecationWarning" in message and REGENERATE in message


if __name__ == "__main__":
    SNAPSHOT.write_text(json.dumps(current(), indent=2, sort_keys=True) + "\n")
    print(f"Wrote {SNAPSHOT.relative_to(Path.cwd()) if SNAPSHOT.is_relative_to(Path.cwd()) else SNAPSHOT}", file=sys.stderr)

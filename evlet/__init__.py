"""Public APIs for models, persistence, queries, and explicit migrations."""

from typing import TYPE_CHECKING

from . import activity, guards, ledger, meaning, measures, models, permissions, sequences, statemanager

# The parts of model and Registry construction that higher layers own (evlet/models.py BuildSteps), set before any
# model class exists: evlet/forms.py and evlet/prompts.py, imported below, define models.
models.STEPS = models.BuildSteps(
    ledger_declared=ledger.declared, ledger_class=ledger.class_options, statemanager=statemanager.configure,
    activity_declared=activity.declares_activity, meaning=meaning.meaning_for, guards=guards.compile_guards,
    kept_plan=guards.kept_plan, sequences=sequences.compile_sequences, namings=sequences.compile_namings,
    measures=measures.compile_declared, cards=meaning.cards_for, posted_reads=guards.posted_reads,
    activities=activity.compile_activities, api=permissions.compile_api, ledger_schema=ledger.schema)


def _load_model_keyed():
    """Import the owners of model-keyed tables that load on first use, so DeleteModel clears them too
    (evlet/model_keyed.py; tests/guards/test_model_keyed.py checks this list)."""
    from . import controls, customization, eva, mailboxes, mentions, settings, tools, unsaved  # noqa: F401


from . import model_keyed as _model_keyed  # noqa: E402
_model_keyed.LOAD = _load_model_keyed
from .app import Application
from .database import ConflictError, Database, NotFoundError
from .fields import (AnyLink, Boolean, Currency, CurrentUser, Date, DateTime, Decimal, Duration, Email, Integer,
                     Image, Js, Link, LongText, MultiSelect, Percent, Phone, RichText, Select, Tags, Text, Time, URL)
from .migrations import (AddField, AddIndex, AddTable, AlterField, CreateModel, DeleteModel, DropField, Migration, MigrationPlan, Recompute,
                         RenameField, RetireField, RunData, SchemaError)
from .models import Model, Registry, ValidationError, Child
from .declarations import Extend, Option, Ref, Table, Query, action, depends
from .sequences import Naming, Sequence, Series
from .statemanager import State, release, state, validate

__all__ = [
    "AddField", "AnyLink", "AddIndex", "AddTable", "AlterField", "Application", "Boolean", "ConflictError", "CreateModel", "DeleteModel", "DropField",
    "Currency", "CurrentUser", "Database", "Date", "DateTime", "Decimal", "Email", "Image", "Integer", "Js", "Link",
    "LongText", "Migration", "MigrationPlan", "Model", "MultiSelect", "NotFoundError", "Registry", "RenameField",
    "SchemaError", "Select", "Text", "URL", "ValidationError",
    "Duration", "Naming", "Percent", "Phone", "Recompute", "RetireField", "RichText", "RunData", "Sequence", "Series", "State", "Tags", "Time",
]

from .auth import LocalAuth, OIDC, User
from .permissions import Hierarchy, Policy, Rule, any_of, own_customer, trusted
from .business import ChildTable

__all__ += ["ChildTable", "Hierarchy", "LocalAuth", "OIDC", "Policy", "Rule", "User", "any_of", "own_customer"]
from . import periods
__all__ += ["periods", "trusted"]

from .storage import LocalFileStorage, SQLiteStorage, StorageError

__all__ += ["LocalFileStorage", "SQLiteStorage", "StorageError"]

from .identity import RecordId

__all__ += ["RecordId"]


__all__ += ["Tenant", "TenantApplication", "TenantRegistry"]

from .events import EventStore
from .jobs import JobContext, JobQueue, JobReceipt, Task

__all__ += ["EventStore", "JobContext", "JobQueue", "JobReceipt", "Task"]


__all__ += ["LambdaHTTP", "S3Storage"]


__all__ += ["AI", "ConnectorError", "HTTPClient", "MCPServer"]

from .ui.metadata import Html, Main, Section, TableSection

__all__ += ["DevApp", "Html", "Main", "Section", "TableSection"]

from .auth import Security

__all__ += ["AppDefinition", "Instance", "Schedule", "Security"]
from .routing import ApiScope, ControlsAccess, Docs, Frontend, Host, Request, Response
__all__ += ["ApiScope", "ControlsAccess", "Docs", "Frontend", "Host", "Request", "Response"]
__all__ += ["Child", "Extend", "Table", "Option", "Ref", "Query", "action", "validate", "depends", "release", "state"]
from .forms import Chart, Report, Column
__all__ += ["Chart", "Report", "Column"]

from .prompts import Outcome, Prompt

__all__ += ["Outcome", "Prompt"]
from .services import api, cron
__all__ += ["api", "cron"]
from .measures import Count, CountDistinct, Day, Max, Min, Month, Sum, Year
__all__ += ["Count", "CountDistinct", "Day", "Max", "Min", "Month", "Sum", "Year"]
from .meaning import Attachments, Related
__all__ += ["Attachments", "Related"]
from .activity import Activity
__all__ += ["Activity"]

__all__ += ["SCOPES"]

__all__ += ["AppSettings", "UserPreferences"]

__all__ += ["ConnectionFailed", "Connector", "ConnectorField"]

__all__ += ["Mail"]
__all__ += ["DevSignIn"]


__all__ += ["PrintDesign"]

from .ledger import LockTimeout
from .migrations import DropIndex, SetAppendOnly

__all__ += ["DropIndex", "LockTimeout", "SetAppendOnly"]

from .currencies import (currency_decimals, currency_unit, round_money, round_stored_money, set_currency_decimals,
                         set_currency_display)

__all__ += ["currency_decimals", "currency_unit", "round_money", "round_stored_money", "set_currency_decimals",
            "set_currency_display"]

from .workspaces import NavGroup, NavSection, Page, Shortcut, Workspace

__all__ += ["NavGroup", "NavSection", "Page", "Shortcut", "Workspace"]


# Imported on first use: these modules register no model build steps.
_LAZY_EXPORTS = {
    'Tenant': 'tenancy',
    'TenantApplication': 'tenancy',
    'TenantRegistry': 'tenancy',
    'S3Storage': 'object_storage',
    'LambdaHTTP': 'serverless',
    'ConnectorError': 'connector',
    'HTTPClient': 'connector',
    'MCPServer': 'mcp',
    'AI': 'eva',
    'DevApp': 'ui.application',
    'AppDefinition': 'instances',
    'Instance': 'instances',
    'Schedule': 'instances',
    'SCOPES': 'controls',
    'AppSettings': 'settings',
    'UserPreferences': 'settings',
    'ConnectionFailed': 'connectors',
    'Connector': 'connectors',
    'ConnectorField': 'connectors',
    'Mail': 'mailboxes',
    'DevSignIn': 'devlink',
    'PrintDesign': 'printing',
}

if TYPE_CHECKING:
    # Type checkers see the lazily loaded exports; at runtime __getattr__ imports them on first use.
    # Keep in step with _LAZY_EXPORTS (tests/test_lazy_exports.py).
    from .connector import ConnectorError, HTTPClient
    from .connectors import ConnectionFailed, Connector, ConnectorField
    from .controls import SCOPES
    from .devlink import DevSignIn
    from .eva import AI
    from .instances import AppDefinition, Instance, Schedule
    from .mailboxes import Mail
    from .mcp import MCPServer
    from .object_storage import S3Storage
    from .printing import PrintDesign
    from .serverless import LambdaHTTP
    from .settings import AppSettings, UserPreferences
    from .tenancy import Tenant, TenantApplication, TenantRegistry
    from .ui.application import DevApp


# Old names return the same object, with a DeprecationWarning once (docs/reference/api-stability.md).
_RENAMED = {'App': 'DevApp', 'Reference': 'AnyLink'}

if TYPE_CHECKING:
    App, Reference = DevApp, AnyLink


def __dir__():
    return sorted(set(globals()) | set(__all__))


def __getattr__(name):
    if name in _RENAMED:
        from .fields import renamed_warning
        renamed_warning(name, _RENAMED[name])
        return __getattr__(_RENAMED[name]) if _RENAMED[name] in _LAZY_EXPORTS else globals()[_RENAMED[name]]
    if name in _LAZY_EXPORTS:
        from importlib import import_module
        value = getattr(import_module('.' + _LAZY_EXPORTS[name], __name__), name)
        globals()[name] = value
        return value
    # Removed names say where to go instead of a bare "cannot import name".
    if name == 'Tab':
        raise ImportError('evlet.Tab was removed: record pages have no tabs. Use Main(fields) in '
                          'Meta.layout and Section(...) after it')
    # See docs/operations/database-adapters.md.
    if name == 'PostgreSQLDatabase':
        from .database import POSTGRESQL_REMOVED
        raise ImportError(POSTGRESQL_REMOVED)
    # See docs/guides/activity.md.
    if name == 'Journal':
        raise ImportError('evlet.Journal was renamed: use evlet.Activity, declared as Meta.activity = Activity(...)')
    if name == 'journal':
        raise ImportError('evlet.journal was renamed: use evlet.activity')
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


class _Renamed:
    """Refuse the renamed modules with the replacement, instead of a bare ModuleNotFoundError."""
    MODULES = {'evlet.journal': 'evlet.activity', 'evlet.cli.journal': 'evlet.cli.activity'}

    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if name in cls.MODULES:
            raise ImportError(f'{name} was renamed: use {cls.MODULES[name]} (docs/guides/activity.md)', name=name)
        return None


import sys as _sys
if not any(finder is _Renamed or type(finder).__name__ == '_Renamed' for finder in _sys.meta_path):
    _sys.meta_path.insert(0, _Renamed)
del _sys

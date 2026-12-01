"""Explicit actions, owned child collections, and private attachments."""

import hashlib
import json
import logging
import threading
import base64
import binascii
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import re
import time
import unicodedata
from urllib.parse import parse_qs, quote

from . import qb
from .adapter import Column, TableDefinition
from .audit import actor_id, detail as audit_detail
from .auth import ADMINISTRATOR, AccessError, allow, has_role, page_query
from .identity import RecordId, checked as item_id, path_id
from .naming import drop_echoes
from .database import ROW_LIMIT, Session, using
from .fields import Link, size_text
from .ui.metadata import view_for
from .models import ChildTable, ValidationError, identifier
from .permissions import CORRECTIONS, Policy, calling, read_only
from .query import SqlQuery, operators_for
from .storage import SQLiteStorage
from .discovery import Discovery

logger = logging.getLogger(__name__)

# Calls of public API endpoints per client and window (evlet/services.py).
PUBLIC_LIMITS = TableDefinition('evlet_public_limits', (
    Column('client', 'TEXT', required=True), Column('period', 'INTEGER', required=True),
    Column('calls', 'INTEGER', required=True), Column('resets', 'INTEGER', required=True)), primary_key=('client', 'period'))
# The plan each saved finite-v1 document was calculated with (history guard).
CALCULATION_VERSIONS = TableDefinition('evlet_calculation_versions', (
    Column('resource', 'TEXT', required=True), Column('record_id', 'INTEGER', required=True),
    Column('plan_hash', 'TEXT', required=True)), primary_key=('resource', 'record_id'))
# A successful create and its retry receipt commit in the same main-file transaction. Responses are
# read again under the retrying caller's current permissions, never cached with formerly readable fields.
CREATE_REQUESTS = TableDefinition('evlet_create_requests', (
    Column('principal', 'TEXT', required=True), Column('model', 'TEXT', required=True), Column('key', 'TEXT', required=True),
    Column('request_hash', 'TEXT', required=True), Column('record_id', 'INTEGER', required=True),
    Column('expires', 'INTEGER', required=True)), primary_key=('principal', 'model', 'key'))
# A record's files beside its rich text images (purpose "image").
FILES = qb.or_(qb.is_null('purpose'), qb.ne('purpose', 'image'))


@dataclass(frozen=True)
class Action:
    """A model's @action method as the schema and routes list it (internal; legacy Action(...) was removed)."""
    model: type
    name: str
    label: str
    handler: object
    roles: tuple = ('admin', 'editor')


RULES = ('applies_when', 'required_when', 'locked_when', 'visible_when')
# Rows a detail response embeds per owned collection; larger collections are paged through lines().
EMBEDDED_ROWS = ROW_LIMIT
EMPTY_EXPRESSIONS = {'compute': None, 'initial': None, 'applies_when': None, 'required_when': None, 'locked_when': None,
                     'visible_when': None}


@dataclass(frozen=True)
class Download:
    content: bytes


class Gate:
    """Requests and jobs pass in shared; a schema change (adding or removing an instance field) passes
    alone, after the work in flight has finished. A thread already inside may enter again."""

    def __init__(self):
        self.condition, self.readers, self.writer, self.waiting = threading.Condition(), 0, False, 0
        self.local = threading.local()

    @contextmanager
    def shared(self):
        depth = getattr(self.local, 'depth', 0)
        with self.condition:
            while depth == 0 and (self.writer or self.waiting):
                self.condition.wait()
            self.readers += 1
        self.local.depth = depth + 1
        try:
            yield
        finally:
            self.local.depth = depth
            with self.condition:
                self.readers -= 1
                self.condition.notify_all()

    @contextmanager
    def exclusive(self):
        with self.condition:
            self.waiting += 1
            while self.writer or self.readers:
                self.condition.wait()
            self.waiting -= 1
            self.writer = True
        try:
            yield
        finally:
            with self.condition:
                self.writer = False
                self.condition.notify_all()


class Business:
    def __init__(self, database, auth, *, policy=None, children=(), attachments=(), storage=None, jobs=None, events=None):
        self.database, self.registry, self.auth = database, database.registry, auth
        # Sessions of this database settle writes to models that declare derive() (Session.create/update).
        database.business = self
        self.tenant = None
        self.gate = Gate()
        self.application = None
        # Set by Application: the route table, reports, API endpoints, workspaces, print designs and sign-in flow.
        self.routes = self.forms = self.workspaces = self.prints = self.oidc = None
        # App pages drawn inside the desk: {"<app>.<name>": {title, icon, url, roles}} (evlet.workspaces.compile_pages).
        self.pages = {}
        self.apis = ()
        self.jobs, self.events = jobs, events
        if jobs is not None: jobs.business = self
        if any(service is not None and service.database is not database for service in (jobs, events)):
            raise ValueError('Jobs and events must use the application database')
        if auth.database is not database:
            raise ValueError('Authentication must use the application database')
        self.policy = policy or Policy(self.registry)
        if self.policy.registry is not self.registry:
            raise ValueError('Policy must use the application registry')
        from .controls import Controls
        from .connectors import Connectors
        from .settings import Settings
        from .assistants import Assistants
        from .mailboxes import Mailboxes
        self.controls = Controls(self)
        self.settings = Settings(self)
        self.connectors = Connectors(self)
        # instances/<name>/secret.key for evlet.secrets; None keeps two-step sign-in off.
        self.secret_key = None
        self.assistants = Assistants(self)
        from .tools import Tools
        self.tools = Tools(self)
        # Eva, when config.py turns AI on (Application(ai=AI(...))); None keeps every Eva route and table away.
        self.eva = None
        self.actions, self.children, self.child_models = {}, {}, set()
        self.attachments = set(attachments)
        self.storage = storage if storage is not None else SQLiteStorage()
        children = (*children, *self.registry.children)
        declared_actions = []
        for model in self.registry.models.values():
            for name in dir(model):
                method = getattr(model, name)
                declaration = getattr(method, '__action__', None)
                if declaration is not None:
                    declared_actions.append(Action(model, name, declaration['label'], method, declaration['roles']))
        actions = declared_actions
        from .ledger import is_ledger
        for model in self.attachments:
            self.registry.name_for(model)
            if is_ledger(model):
                raise ValueError(f'{model.__name__} is a ledger model: it has no attachments (docs/ledger.md)')
        # Application(attachments=...) enables the default limits; Meta.attachments enables its own and wins.
        from .meaning import Attachments
        self.attachment_limits = {model: Attachments() for model in self.attachments}
        self.attachment_limits.update({model: meaning.attachments for model, meaning in self.registry.meaning.items()
                                       if meaning.attachments is not None})
        self.attachments |= set(self.attachment_limits)
        for action in actions:
            self.registry.name_for(action.model)
            identifier(action.name)
            if not callable(action.handler) or not action.label or set(action.roles) - set(self.policy.roles) or (action.model, action.name) in self.actions:
                raise ValueError('Invalid or duplicate action')
            self.actions[action.model, action.name] = action
        for child in children:
            for model in (child.parent, child.model):
                self.registry.name_for(model)
            identifier(child.name)
            field = child.model.__fields__.get(child.link)
            if not isinstance(field, Link) or field.target is not child.parent or not field.required or child.model in self.child_models or child.parent is child.model or (child.parent, child.name) in self.children:
                raise ValueError('Child tables require a unique model and required parent Link')
            self.children[child.parent, child.name] = child
            self.child_models.add(child.model)
        registered = set(self.registry.children)
        if any(child.parent in self.child_models and child not in registered for child in children):
            raise ValueError('Nested child tables are only supported for finite-v1 Table declarations')
        for child in self.children.values():
            if child not in registered and self.registry.plan_for(child.model) is not None:
                raise ValueError(f'Rows of {child.parent.__name__}.{child.name} use finite calculations, initial values or field rules, '
                                 'which ChildTable rows do not run; declare the rows with Table(Child) on the parent instead')
        auth.owners = {**{child.model: child.parent for child in self.registry.children}, **{child.model: child.parent for child in self.children.values()}}
        # Rows of a ChildTable are listed as children of their parent, not as related records.
        self.relations = {}
        for model, meaning in self.registry.meaning.items():
            if model in self.child_models and (meaning.attachments is not None or meaning.key_fields or getattr(model.Meta, 'relations', ())):
                raise ValueError(f'{model.__name__} rows belong to a child table; declare Meta.key_fields, relations and '
                                 'attachments on the parent model')
            declared = {(self.registry.resolve(item.model), item.link) for item in getattr(model.Meta, 'relations', ())}
            if any(source in self.child_models for source, _ in declared):
                raise ValueError(f'{model.__name__}: Related names a child table model; its rows are listed as children')
            self.relations[model] = tuple(item for item in meaning.relations if item.source not in self.child_models)
        if any('children' in model.__fields__ for model in self.registry.models.values()):
            raise ValueError('children is reserved for owned collections')
        # Rows of a ChildTable are recorded in their parent's Activity, like Table rows.
        self.activities = {model: activity for model, activity in self.registry.activities.items() if model not in self.child_models}
        self.mailboxes = Mailboxes(self)
        from .unsaved import Unsaved
        self.unsaved = Unsaved(self)

    def initialize(self):
        self.auth.initialize()
        with self.database.transaction() as tx:
            tx.connection.ensure_table(CREATE_REQUESTS)
            tx.connection.ensure_index('evlet_create_request_expiry', 'evlet_create_requests', ('expires',))
        self.controls.initialize()
        self.connectors.initialize()
        self.assistants.initialize()
        self.tools.initialize()
        if self.eva is not None:
            self.eva.initialize()
        self.mailboxes.initialize()
        self.storage.initialize(self.database)
        from . import images, mentions
        images.initialize(self.database)
        mentions.initialize(self.database)
        self.settings.initialize()
        if self.oidc is not None:
            self.oidc.initialize()
        self.unsaved.initialize()
        if any(endpoint.public for endpoint in self.apis):
            with self.database.transaction() as tx:
                tx.connection.ensure_table(PUBLIC_LIMITS)
        if self.registry.plans:
            with self.database.transaction() as tx:
                tx.connection.ensure_table(CALCULATION_VERSIONS)
                # Earlier releases recorded the whole plan's hash; rows saved under the active plan
                # move to its formula hash so they keep saving without a recalculation round trip.
                for root, plan in self.registry.plans.items():
                    tx.connection.run(qb.update('evlet_calculation_versions', plan_hash=self.registry.formula_hashes[root])
                                      .where(plan_hash=plan['model_schema_hash']))
        if self.registry.sequences or self.registry.naming:
            from .sequences import upgrade_counters
            with self.database.transaction() as tx:
                # Document number and naming counters, updated in each assigning write transaction.
                upgrade_counters(tx.connection)
        from .statemanager import ensure_releases, releasing
        if any(releasing(model) for model in self.registry.models.values()):
            with self.database.transaction() as tx:
                ensure_releases(tx.connection)
        if self.activities:
            from .activity import ensure_table
            with self.database.transaction() as tx:
                ensure_table(tx.connection,
                             hashed=[self.registry.name_for(model) for model, activity in self.activities.items() if activity.tamper_evident])
        from .prompts import ensure_tickets
        with self.database.transaction() as tx:
            ensure_tickets(tx.connection)
        if self.prints is not None:
            self.prints.initialize()
        if self.events:
            self.events.initialize()
        if self.jobs:
            self.jobs.policy = self.policy
            self.jobs.initialize()
            self.unsaved.schedule()
            # After the queue's tables exist, so a new database gets the schedule on its first start.
            self.schedule_image_purge()
            if self.application is not None:
                with self.database._connection() as connection:
                    namespace = connection.run(qb.select('evlet_job_namespace', 'namespace').where(id=1)).value()
                self.application['id'] = hashlib.sha256(namespace.encode()).hexdigest()

    def changed(self, tx, model, record_id, *, deleted=False, activity=False):
        if self.events:
            self.events.publish(tx, model, record_id, deleted=deleted, activity=activity)

    @property
    def timezone(self):
        """The instance timezone, kept on the database so trusted sessions date names like the API does."""
        return self.database.timezone

    @timezone.setter
    def timezone(self, value):
        self.database.timezone = value

    @contextmanager
    def context(self, user, *, readonly=False, source=None, correlation_id=None):
        from .documents import Context
        # A read-only context reads one snapshot without the write turn, so reports, exports, previews and
        # prints never hold up a save (docs/performance.md).
        opened = self.database.read_transaction() if readonly else self.database.transaction()
        with self.gate.shared(), opened as tx:
            yield Context(self, tx, user, readonly=readonly, source=source, correlation_id=correlation_id)

    def event_page(self, scope):
        with self.gate.shared(), using(self.database):
            return self._event_page(scope)

    def _event_page(self, scope):
        if self.events is None or scope['method'] != 'GET':
            raise AccessError(404, 'Events are unavailable')
        self.auth.guard(scope)
        self.controls.refresh()
        guard = scope.get('evlet.tenant_active')
        if guard is not None and not guard():
            raise AccessError(421, 'Tenant is unavailable')
        user, _ = self.auth.session(scope)
        try:
            query = parse_qs(scope.get('query_string', b'').decode('ascii'), keep_blank_values=True, max_num_fields=1)
            if set(query) - {'cursor'} or any(len(values) != 1 for values in query.values()):
                raise ValueError()
            cursor = query.get('cursor', [None])[0]
            if b'last-event-id' in dict(scope.get('headers', [])):
                cursor = dict(scope['headers'])[b'last-event-id'].decode('ascii')
        except (ValueError, UnicodeError):
            raise ValidationError({'cursor': 'Invalid event cursor'})
        return self.events.page(user, self.policy, after=cursor)

    def currency_for(self, user, model, field, readable):
        """A Currency field's source for this user: a setting becomes its code, a field they can't read is left out."""
        source = field.pop('currency_source', None)
        if source is None:
            return field
        if 'setting' in source:
            from .settings import _default
            app, key = source['setting']['app'], source['setting']['key']
            try:
                # Before the instance is initialized (no settings table yet) the declared default applies.
                code = self.settings.values.get(app, key) if self.controls.ready else _default(self.settings.declared(app, 'settings').__fields__[key])
            except KeyError:
                logger.warning('%s.%s: no setting %s.%s for its currency', model.__name__, field['name'], app, key)
                code = None
            if isinstance(code, str) and re.fullmatch('[A-Z]{3}', code):
                field['currency'] = code
            return field
        if 'link' in source:
            link = model.__declared_fields__[source['link']]
            if source['link'] in readable and self.policy.allows(user, link.target, 'read') and source['field'] in self.policy.fields(user, link.target):
                field['currency_source'] = {**source, 'model': self.registry.name_for(link.target)}
        elif source['field'] in readable:
            field['currency_source'] = source
        return field

    def visible_pages(self, user):
        """The app pages this person's role may open: desk roles only, narrowed by a page's roles (admin sees all)."""
        from .auth import is_administrator
        if user is None or not self.pages:
            return []
        roles = getattr(getattr(self, 'controls', None), 'roles', None) or {}
        if (roles.get(user.role) or {}).get('realm', 'desk') != 'desk':
            return []
        return [{'key': key, 'title': page['title'], 'icon': page['icon'], 'url': page['url']} for key, page in self.pages.items()
                if not page['roles'] or user.role in page['roles'] or user.role == 'admin' or is_administrator(user)]

    def schema(self, user):
        result = self.registry.ui_schema()
        if self.forms and self.forms.reports:
            result['reports'] = self.forms.catalog(user)
            if self.prints is not None:
                for entry in result['reports']:
                    designs = self.prints.for_report(user, self.forms.reports[entry['name']])
                    if designs:
                        entry['prints'] = designs
        if self.prints is not None and self.prints.designs:
            from .printing import available
            result['printing'] = {'available': available()}
        pages = self.visible_pages(user)
        if pages:
            result['pages'] = pages
        if self.events or self.jobs:
            result['capabilities'] = {'events': self.events is not None, 'jobs': self.jobs is not None}
        # How the currency codes an admin changed are shown (evlet.currencies); every other code keeps the default.
        displays = self.controls.settings.get('display.currencies') if self.controls is not None else None
        if displays:
            result['currency_display'] = displays
        # Decimal places of every code that does not have 2: ISO 4217 with this site's changes (evlet.currencies).
        from .currencies import decimals_table
        result['currency_decimals'] = decimals_table(displays)
        if self.tenant:
            result['tenant'] = self.tenant
        # The IANA zone the server dates today() in (Instance.timezone, UTC by default), so the browser's
        # calculation previews and date pickers pick the same day as the save.
        result['timezone'] = self.timezone or 'UTC'
        available = {name for name, model in self.registry.models.items() if self.policy.allows(user, model, 'read')}
        result['models'] = [entry for entry in result['models'] if entry['name'] in available]
        for entry in result['models']:
            model = self.registry.models[entry['name']]
            readable, writable = self.policy.fields(user, model), self.policy.fields(user, model, write=True)
            if 'behavior' in entry:
                from .reactivity import filter_inputs, references, plans
                from .search import readable_path
                available_behavior = {}
                owner = next((child.parent for child in self.children.values() if child.model is model), None)
                for name, behavior in entry['behavior'].items():
                    if name not in readable: continue
                    # References to protected inputs stay private, including defaults and conditions.
                    allowed = {}
                    for key, value in behavior.items():
                        original = plans(model)[name][key]
                        # A filter's Ref through a Link reads the Link on the form; the server reads the rest as this person.
                        dependencies = filter_inputs(model, owner, original) if key == 'filters' else references(original)
                        if all(readable_path(self, user, model, path) for path in dependencies):
                            allowed[key] = value
                        elif key == 'compute' and self.policy.derivation_allowed(user, model, name):
                            allowed[key] = value
                        elif key == 'filters':
                            allowed['filters_blocked'] = True
                    available_behavior[name] = allowed
                entry['behavior'] = available_behavior
                from .reactivity import references
                used_sources = {}
                for path in (path for name in readable for path in references(plans(model)[name].get('compute'))):
                    if path.count('.') == 1: used_sources.setdefault(path.split('.')[0], set()).add(path.split('.')[1])
                if 'sources' in entry:
                    entry['sources'] = {name: {key: value for key, value in outputs.items() if key in used_sources[name]}
                                        for name, outputs in entry['sources'].items() if name in used_sources}
                def ordered(key):
                    head, _, rest = key.partition('.')
                    if not rest:
                        return head in readable or head in model.__tables__ and owned_readable(head) is not None
                    fields = owned_readable(head)
                    return fields is not None and rest in fields

                def owned_readable(name):
                    """Readable fields of an owned table's rows, or None when the rows are hidden."""
                    child = next((item.model for item in self.children.values() if item.parent is model and item.name == name), None)
                    return self.policy.fields(user, child) if child is not None and self.policy.allows(user, child, 'read') else None
                if 'order' in entry:
                    entry['order'] = [key for key in entry['order'] if ordered(key)]
            expressions = self.field_expressions(user, model)
            # operators: what a list filter may use on the field (evlet.query); none when it is not stored.
            entry['fields'] = [{**field, 'read_only': field['name'] not in writable, 'stored': model.__declared_fields__[field['name']].stored,
                                'operators': operators_for(model, field['name']), **expressions.get(field['name'], EMPTY_EXPRESSIONS)}
                               for field in entry['fields'] if field['name'] in readable]
            entry['fields'] = [self.currency_for(user, model, field, readable) for field in entry['fields']]
            entry['list_fields'] = [name for name in entry['list_fields'] if name == 'id' or name in readable]
            entry['search_fields'] = [name for name in entry['search_fields'] if name in readable]
            entry['layout'] = [{**group, 'fields': [name for name in group['fields'] if name in readable]} for group in entry.get('layout', [])]
            # Controls overrides: labels, rules, options, layout and list view on this instance.
            self.controls.custom.merge(entry, model, readable, writable)
            # List tabs only for roles that can count by their field (evlet.measures.list_tabs).
            from .measures import tabs_visible
            if 'list_tabs' in entry and not tabs_visible(self, user, model, entry['list_tabs']['field']):
                del entry['list_tabs']
            if entry['title_field'] not in readable:
                entry['title_field'] = 'id'
            # Meta.focus is display only; like key_fields it is left out for a role that cannot read the field.
            if 'focus' in entry and entry['focus'] not in readable:
                del entry['focus']
            # The record's image field, likewise only for a role that can read it.
            if 'image' in entry and entry['image'] not in readable:
                del entry['image']
            # The field naming fills: the record page shows it as the document number, and until it has one,
            # when it will ("Assigned on save", "Assigned on issued").
            naming = self.registry.naming.get(model)
            if naming is not None and naming.field in readable:
                placeholder = None if naming.manual else 'Assigned on save' if naming.assign_on == 'create' else \
                    f'Assigned on {naming.assign_on.replace("_", " ")}'
                entry['naming'] = {'field': naming.field, 'assign_on': naming.assign_on, 'manual': naming.manual, 'placeholder': placeholder}
                for field in entry['fields']:
                    if field['name'] == naming.field and placeholder and not field.get('placeholder'):
                        field['placeholder'] = placeholder
            entry['permissions'] = {op: self.policy.allows(user, model, op) for op in ('create', 'update', 'delete')}
            # Meta.importable: the list offers Import (CSV) to a role that may create (evlet/imports.py).
            from .imports import importable
            if entry['permissions']['create'] and importable(self, model):
                entry['importable'] = True
            # The designs this role may print the model with; absent when there are none.
            designs = self.prints.for_model(user, model) if self.prints is not None else []
            if designs:
                entry['prints'] = designs
            from .permissions import corrects
            entry['permissions'].update({op: self.policy.allows(user, model, op) for op in CORRECTIONS if corrects(model, op)})
            entry['child_only'] = model in self.child_models
            from .documents import row_bounds
            from .sections import enabled as sections_enabled, total_fields
            # row_changes: the parent's save takes {create, update, delete, order} change sets (document route);
            # otherwise it takes only full row lists without _key (legacy ChildTable on a plain model).
            entry['children'] = [{'name': child.name, 'model': self.registry.name_for(child.model), 'link': child.link, 'label': child.label,
                                  'row_changes': bool(getattr(model, '__declaration_mode__', False)),
                                  # Whether list filters may match the parent on these rows (no row scope of their own).
                                  'filterable': self.policy.rule(user, child.model).scope is None,
                                  **dict(zip(('min_rows', 'max_rows'), row_bounds(self, child))),
                                  # Table(copy=False): Duplicate leaves these rows out of the new record (display only).
                                  **({'copy': False} if getattr(getattr(model, '__tables__', {}).get(child.name), 'copy', True) is False else {}),
                                  # Table(totals=...): the owner's fields shown under the table, in order (docs/ui.md).
                                  **({'totals': list(totals)} if (totals := getattr(getattr(model, '__tables__', {}).get(child.name), 'totals', ())) else {}),
                                  # Table(sections=True): rows may include section rows {"id", "section"}; each shows the sums
                                  # of its rows for the fields the total line sums (computed by the client, never stored).
                                  **({'sections': True, 'section_sums': list(total_fields(model, child.name))}
                                     if sections_enabled(model, child.name) else {}),
                                  # A Table that derive() fills (derived=True) is read only on the form; the save sends none of its rows.
                                  **({'read_only': True} if child.name in getattr(model, '__derives__', ()) else {})}
                                 for child in self.children.values() if child.parent is model and self.policy.allows(user, child.model, 'read')]
            # What derive() fills on every save and preview (derived=True): "field", "table" or "table.field". The form asks
            # the server for a preview when the person pauses, so these show before the save. Only readable names are listed.
            derives = [name for name in getattr(model, '__derives__', ())
                       if name.split('.')[0] in readable or any(child['name'] == name.split('.')[0] for child in entry['children'])]
            if derives:
                entry['derives'] = derives
            # Meta.panel keeps only what it names: a ChildTable given to the Application (not a Table field, so
            # unknown when the model was defined) stays out of the side panel too.
            panel = entry.get('panel')
            if panel and 'order' in panel:
                extra = [child['name'] for child in entry['children'] if child['name'] not in getattr(model, '__tables__', {})
                         and child['name'] not in panel['order'] and child['name'] not in panel.get('tabs', ())]
                if extra:
                    entry['panel'] = {**panel, 'tabs': sorted({*panel.get('tabs', ()), *extra})}
            from .guards import action_schema
            from .statemanager import state_schema
            entry['actions'] = [{'name': action.name, 'label': action.label,
                                 **(action_schema(self, user, model, action.name) if hasattr(getattr(model, action.name, None), '__action__') else {})}
                                for action in self.actions.values() if action.model is model and has_role(user, action.roles) and self.policy.allows(user, model, 'update')]
            state = state_schema(self, user, model)
            if state is not None:
                entry['state'] = state
            entry['attachments'] = model in self.attachments
            from .measures import schema as measure_schema
            if self.registry.measures.get(model):
                entry['measures'] = measure_schema(self, user, model)
            if entry['attachments']:
                entry['attachment_limits'] = self.attachment_limits[model].public()
            from .activity import schema as activity_schema
            entry.update(activity_schema(self, user, model))
            meaning = self.registry.meaning[model]
            if meaning.key_fields:
                entry['key_fields'] = [name for name in meaning.key_fields if name in readable]
            # Meta.cards, like key_fields, only what this role may read: a field it can read, or a per-record
            # measure whose fields it can read.
            cards = getattr(self.registry, 'cards', {}).get(model)
            if cards:
                from .measures import available
                measured = {item.name for item in available(self, user, model, True)}
                entry['cards'] = [name for name in cards if name in readable or name in measured]
            # The status badge (Meta.status), only for roles that can read its field.
            if meaning.status is not None and meaning.status in readable:
                entry['status'] = meaning.status
            relations = [relation.public(self.registry, self.relation_order(user, relation))
                         for relation in self.visible_relations(user, model)]
            if relations:
                entry['relations'] = relations
            # Meta.layout's blocks: Related and Chart blocks only over what this role may read.
            if 'record_layout' in entry:
                from .ui.metadata import layout_for_role
                entry['record_layout'] = layout_for_role(self, user, model, entry['record_layout'], readable)
            plan = self.registry.plans.get(model)
            if plan is not None:
                entry['calculation'] = self.calculation_projection(user, model, plan)
        # Named sidebars, after the models and reports above are filtered for this role (evlet.workspaces).
        if self.workspaces is not None:
            result['workspaces'] = self.workspaces.schema(user, result)
        return result

    def docs_path(self, scope, user):
        """Where Docs are for this request, or None: off, on a sub-host, or outside Docs(roles=...)."""
        routes = self.routes
        if routes is None or not routes.docs or routes.scopes(dict(scope.get('headers', [])).get(b'host', b'')) is not None:
            return None
        if routes.docs_roles and (user is None or not has_role(user, routes.docs_roles)):
            return None
        return routes.docs_path

    def dispatch(self, scope, body):
        # A request sees one set of instance fields throughout; adding or removing one waits for the rest.
        schema = scope['path'].startswith('/api/_controls/fields/') and scope['method'] in ('POST', 'DELETE')
        # Every route serves a caller, tool calls from MCP and Eva included: Meta.api limits what it reaches.
        with calling(), self.gate.exclusive() if schema else self.gate.shared():
            if schema:
                return self._dispatch(scope, body)
            with using(self.database):
                return self._dispatch(scope, body)

    def _dispatch(self, scope, body):
        path, method = scope['path'], scope['method']
        self.auth.guard(scope)
        if path == '/api/auth/session' and method == 'GET':
            info = dict(self.application or {})
            if self.tenant:
                info.update(name=self.tenant['label'], playground=False)
            try:
                user, csrf = self.auth.session(scope)
                if 'docs' in info:
                    info['docs'] = self.docs_path(scope, user)
                extra = {'application': info} if info else {}
                # An account without a password yet (the Administrator after a development link) sets one first.
                if self.auth.password_needed(user):
                    extra.update(password_needed=True, password_min=self.auth.minimum(user.role))
                return 200, {'user': user.public(), 'csrf': csrf, **({'tenant': self.tenant} if self.tenant else {}), **extra}, []
            except AccessError as exc:
                if exc.status != 401:
                    raise
                if 'docs' in info:
                    info['docs'] = self.docs_path(scope, None)
                extra = {'application': info} if info else {}
                # First-run setup creates an admin, so it asks for config.py's admin minimum.
                if self.oidc is not None and (provider := self.oidc.options(scope)) is not None:
                    extra['oidc'] = provider
                if self.auth.allow_setup and self.auth.setup_needed():
                    extra['password_min'] = self.auth.minimum('admin')
                # Security(admin_sign_in=True): the sign-in page starts with the Administrator's username.
                if getattr(self.auth, 'security', None) is not None and self.auth.security.admin_sign_in and self.auth.realm(scope) == 'desk':
                    extra['sign_in'] = {'username': ADMINISTRATOR}
                return 200, {'user': None, 'setup': self.auth.allow_setup and self.auth.setup_needed(), **({'tenant': self.tenant} if self.tenant else {}), **extra}, []
        if path == '/api/auth/setup' and method == 'POST':
            self.auth.setup(scope, body)
            return 201, {'created': True}, []
        if path == '/api/auth/login' and method == 'POST':
            payload, headers = self.auth.login(scope, body)
            return 200, payload, headers
        if path.startswith('/api/_services/'):
            from .services import dispatch, endpoint_for
            endpoint = endpoint_for(self, path)
            if endpoint is not None and endpoint.public:
                return dispatch(self, scope, body, None)
        user, csrf = self.auth.session(scope)
        if user.access is None and dict(scope.get('headers', [])).get(b'x-evlet-client') == b'mcp':
            # The local MCP connector: the same narrowing as a remote assistant.
            user = self.assistants.narrow(user)
        if user.access is not None:
            assistant = user.access.assistant is not None or user.access.origin is not None
            if path.startswith(('/api/auth/', '/api/_settings/', '/api/_oauth/', '/api/_eva', '/api/_tools/approvals', '/api/_tools/calls', '/api/_unsaved')):
                raise AccessError(403, 'AI assistants cannot use this.' if assistant else 'API keys cannot be used here. Sign in instead.')
            # Tool calls are POST; the Tool Engine checks each write itself, and its run_report only reads.
            inner = scope.get('evlet.assistant') is not None
            reading = path == '/api/_tools/execute' or (inner and path.startswith('/api/_reports/') and not path.endswith('/evaluate'))
            if method not in ('GET', 'HEAD') and not user.access.write and not reading:
                raise AccessError(403, 'AI assistants can only read here.' if assistant else 'This key can only read.')
        if path == '/api/_tools' or path.startswith('/api/_tools/'):
            return self.tools.api(scope, body, user)
        if path == '/api/_eva' or path.startswith('/api/_eva/'):
            if self.eva is None:
                raise AccessError(404, 'Route not found')
            return self.eva.api(scope, body, user)
        if path == '/api/_settings/me/ai' or path.startswith(('/api/_settings/me/ai/', '/api/_oauth/')):
            return self.assistants.api(scope, body, user)
        if path == '/api/_settings/me/keys' or path.startswith('/api/_settings/me/keys/'):
            return self.controls.my_keys(scope, body, user)
        # /api/_settings/me/email is the sign-in address change (Settings); the mailbox has its own routes.
        if path == '/api/_settings/me/mailbox' or path.startswith('/api/_settings/me/mailbox/'):
            return self.mailboxes.api(scope, body, user)
        if path == '/api/_controls' or path.startswith('/api/_controls/'):
            return self.controls.dispatch(scope, body, user)
        if path == '/api/_unsaved' or path.startswith('/api/_unsaved/'):
            return self.unsaved.api(scope, body, user)
        if path.startswith('/api/_settings/'):
            return self.settings.dispatch(scope, body, user)
        if path.startswith('/api/_services/'):
            from .services import dispatch
            return dispatch(self, scope, body, user)
        if path == '/api/_nav/badges' and getattr(self, 'workspaces', None) is not None:
            if method != 'GET':
                raise AccessError(405, 'Method not allowed')
            return self.workspaces.badges(scope, user)
        if path.startswith('/api/_prompts/'):
            from .prompts import dispatch
            return dispatch(self, scope, body, user)
        prints = self.prints
        if prints is not None and path == '/api/_prints':
            allow(method, 'GET')
            return 200, prints.catalog(user), []
        if prints is not None and path.startswith('/api/_reports/') and path.count('/') == 5 and path.split('/')[4] == 'prints':
            allow(method, 'POST')
            _, _, _, report, _, design = path.split('/')
            return prints.report_pdf(report, design, body, user)
        if self.forms and (path == '/api/_reports' or path.startswith('/api/_reports/')):
            return self.forms.dispatch(scope, body, user)
        if path.startswith('/api/_draft/') and method == 'POST':
            model = self.registry.resolve(path.removeprefix('/api/_draft/'))
            if not self.drafts_model(model):
                raise AccessError(404, 'Draft evaluation is unavailable')
            if self.registry.api.get(model) == 'read':
                raise AccessError(403, read_only(model))
            if set(body) - {'id', 'values', 'revision', 'calculation'} or not isinstance(body.get('values', {}), dict):
                raise ValidationError({'draft': 'Invalid draft request'})
            record_id = body.get('id')
            if record_id is not None:
                try:
                    record_id = RecordId(record_id)
                except ValueError:
                    raise ValidationError({'draft': 'Invalid draft request'}) from None
            if 'calculation' in body:
                self.check_calculation(model, body['calculation'])
            with self.context(user, readonly=True) as context:
                result, errors, states = self.draft_answer(context, model, record_id, body.get('values', {}))
            return 200, {'values': result, 'errors': errors, 'states': states, 'revision': body.get('revision')}, []
        if path == '/api/auth/logout' and method == 'POST':
            return 204, None, self.auth.logout(scope)
        if path == '/api/auth/password' and method == 'POST':
            payload, headers = self.settings.first_password(scope, user, body)
            return 200, payload, headers
        if path.startswith('/api/auth/users'):
            return self.accounts(scope, body, user)
        if path == '/api/schema' and method == 'GET':
            return 200, self.schema(user), []
        if path == '/api/_discovery' and method == 'GET':
            return 200, Discovery(self, user).catalog(scope.get('query_string', b'')), []
        if path.startswith('/api/_discovery/') and method == 'GET':
            if scope.get('query_string'):
                raise ValidationError({'query': 'Model descriptions take no query parameters'})
            return 200, Discovery(self, user).describe(path.removeprefix('/api/_discovery/')), []
        if path == '/api/_events' and method == 'GET':
            return 200, self.event_page(scope), []
        if path == '/api/_inbox' or path.startswith('/api/_inbox/'):
            from .mentions import route as inbox
            return inbox(self, scope, body, user)
        if path.startswith('/api/_jobs/') and method == 'GET' and self.jobs:
            value = path.removeprefix('/api/_jobs/')
            if not re.fullmatch('[1-9][0-9]{0,18}', value) or int(value) > 2**63-1:
                raise AccessError(404, 'Job not found')
            return 200, self.jobs.status(int(value), user), []
        parts = path.split('/')
        model = self.registry.models.get(parts[2]) if len(parts) >= 3 and parts[:2] == ['', 'api'] else None
        if model is None or model in self.child_models or self.registry.api.get(model) is None:
            raise AccessError(404, 'Route not found')
        if self.registry.api.get(model) == 'read' and scope['method'] not in ('GET', 'HEAD'):
            # Meta.api = "read": no route writes it, whatever the role or its Controls overrides.
            raise AccessError(403, read_only(model))
        from . import images
        try:
            with images.writing(user.id, images.limits(self)):
                if len(parts) >= 4 and parts[3] == '_images':
                    return self.images(user, model, parts[4:], scope['method'], body)
                return self.model_dispatch(scope, body, user, model, parts)
        except ValidationError as exc:
            raise ValidationError(self.visible_errors(user, model, exc.errors)) from None

    def drafts_model(self, model):
        """Whether /api/_draft/<model> evaluates drafts of this model: a declared root model the API serves."""
        return bool(getattr(model, '__declaration_mode__', False)) and model not in self.child_models and self.registry.api.get(model) is not None

    def draft_answer(self, context, model, record_id, submitted):
        """A draft of `model` (a new record when record_id is None) evaluated as /api/_draft/<model> answers it:
        (values, errors, states). Inputs, fetches, derive() and calculations apply; nothing is saved. The values hold
        only the fields, rows and Link targets this user may read, and errors and states only for those."""
        from .documents import keeps_saved_results, load_draft, settle, source_values, walk
        user = context.user
        draft, previous = load_draft(context, model, record_id, submitted, preview=True)
        # A record that keeps its saved results on a save shows those in the preview too.
        kept = bool(keeps_saved_results(context, model, previous))
        errors, states = settle(context, draft, complete=False, previous=previous, kept=kept)
        # Every serialized row, by model, so Links the user cannot follow are emptied in one batch per model.
        serialized = {}
        def values(item):
            allowed = self.policy.fields(user, item._definition)
            def shown(field, value):
                # Invalid submitted values are reported in errors; the preview sends null.
                try: return field.serialize(value)
                except Exception: return None
            result = {'id': item.id, '_key': item.key, '_sources': source_values(item, allowed), **{name: shown(field, item._values.get(name))
                      for name, field in item._definition.__declared_fields__.items() if name in allowed and not name.startswith('evlet_')}}
            serialized.setdefault(item._definition, []).append(result)
            return result
        allowed_errors = set()
        saved_rows = {}
        for _, item in walk(draft):
            if item is not draft and item.id:
                saved_rows.setdefault(item._definition, []).append(item.id)
        shown = {(definition, row_id) for definition, ids in saved_rows.items()
                 for row_id in self.policy.visible(context._tx, user, definition, ids)}

        def tree(item, prefix):
            result = values(item)
            allowed_errors.update(prefix + name for name in result if name not in ('_key', 'id', '_sources'))
            owned = [child for child in self.children.values() if child.parent is item._definition]
            if owned or item is draft:
                result['children'] = {}
            for child in owned:
                if not self.policy.allows(user, child.model, 'read'):
                    continue
                rows = []
                for row in item._rows.get(child.name, []):
                    if row.id and (child.model, row.id) not in shown:
                        continue
                    rows.append(tree(row, prefix + child.name + '.' + row.key + '.'))
                result['children'][child.name] = rows
            return result
        result = tree(draft, '')
        for definition, rows in serialized.items():
            self.policy.hide_unfollowable(context._tx, user, definition, rows)
        errors = {key: value for key, value in errors.items() if key in allowed_errors}
        states = {key: value for key, value in states.items() if key in allowed_errors}
        return result, errors, states

    def writable_values(self, user, model, values):
        """`values` (with rows as {children: {table: [rows]}}) without the fields this user may not write, at every
        depth: what the record form would send for them. Tables the user may not read, and Tables derive() builds
        (derived=True), are left out."""
        allowed = self.policy.fields(user, model, write=True)
        result = {name: value for name, value in values.items() if name != 'children' and name in allowed}
        children, derived = {}, getattr(model, '__derives__', ())
        for name, rows in (values.get('children') or {}).items():
            child = self.children.get((model, name))
            if child is not None and name not in derived and isinstance(rows, list) and self.policy.allows(user, child.model, 'read'):
                children[name] = [self.writable_values(user, child.model, row) if isinstance(row, dict) else row for row in rows]
        if children:
            result['children'] = children
        return result

    def calculated_new(self, context, model, values):
        """(values, calculated) of an Outcome(new=(model, values)). `calculated` is the new record of `model` as
        /api/_draft/<model> works it out for this user: fetches from the linked records as they are now, derive() and
        formulas, with the given values kept, and only fields and rows this user may read. `values` is the part of it
        this user may write, as the record form would send it: a caller may post it back unchanged to create the
        record. Derived, calculated and read-only values are only in `calculated`, which the form shows. A model the
        draft route does not evaluate, or one this user may not create, keeps the values as given in both; the save
        checks them."""
        if not self.drafts_model(model) or self.registry.api.get(model) == 'read' or not self.policy.allows(context.user, model, 'create'):
            return values, values
        result, _, _ = self.draft_answer(context, model, None, self.writable_values(context.user, model, values))

        def plain(item):
            # The preview's bookkeeping (id, _key, _sources) is not part of a new record's values, nor are empty fields.
            row = {key: value for key, value in item.items() if key not in ('id', '_key', '_sources', 'children') and value is not None}
            children = {name: [plain(line) for line in lines] for name, lines in item.get('children', {}).items() if lines}
            return {**row, 'children': children} if children else row
        calculated = plain(result)
        return self.writable_values(context.user, model, calculated), calculated

    def visible_errors(self, user, model, errors, tx=None):
        """Hide error keys that name unreadable fields or rows the user cannot see."""
        readable = self.policy.fields(user, model)
        checks = ExitStack()
        def row_visible(child, key):
            nonlocal tx
            if path_id(key) is None:
                return True  # A client's temporary row key.
            if tx is None:
                tx = checks.enter_context(self.database.transaction())  # One lookup transaction, opened only if needed.
            try:
                self.policy.record(tx, user, child, path_id(key))
            except AccessError:
                return False
            return True
        visible, hidden = {}, False
        with checks:
            for key, message in errors.items():
                # Walk table.<row>.field segments at any depth; each row must be visible.
                owner, rest, shown = model, key, True
                while shown:
                    parts = rest.split('.', 2)
                    owned = {child.name: child.model for child in self.children.values() if child.parent is owner}
                    if len(parts) == 3 and parts[0] in owned:
                        owner, rest = owned[parts[0]], parts[2]
                        shown = self.policy.allows(user, owner, 'read') and row_visible(owner, parts[1])
                        continue
                    name = parts[0]
                    shown = (name not in owner.__declared_fields__ or name in (readable if owner is model else self.policy.fields(user, owner))
                             # A hidden intermediate's formula ships with the plan, so its errors can name it.
                             or self.policy.allows(user, owner, 'read') and self.policy.intermediate(user, owner, name))
                    break
                if shown: visible[key] = message
                else: hidden = True
        if hidden: visible.setdefault('_form', 'One or more values are invalid')
        return visible

    def model_dispatch(self, scope, body, user, model, parts):
        method = scope['method']
        retry = self.create_request(scope, body, user, model) if len(parts) == 3 and method == 'POST' else None
        if len(parts) >= 5 and parts[4] in ('restore', 'versions'):
            from .statemanager import route
            return route(self, scope, body, user, model, parts)
        if len(parts) == 5 and parts[4] == 'history':
            from .activity import history_route
            return history_route(self, scope, user, model, parts)
        if len(parts) == 5 and parts[4] == 'mentionable':
            # People to mention in this record's activity, with whether each can open the record.
            if path_id(parts[3]) is None or method != 'GET': raise AccessError(404, 'Route not found')
            if model not in self.activities: raise AccessError(404, 'This record has no activity')
            from .mentions import mentionable
            query = parse_qs(scope.get('query_string', b'').decode('latin-1'))
            with self.database.transaction() as tx:
                self.policy.record(tx, user, model, path_id(parts[3]))
                if not self.policy.allows(user, model, 'activity'):
                    raise AccessError(403, 'Your role cannot write to this activity')
                return 200, {'items': mentionable(self, tx, user, model, path_id(parts[3]), query.get('q', [''])[0])}, []
        if len(parts) == 5 and parts[4] == 'journal':
            # Renamed after 0.4.7 (docs/activity.md); the old path says where to go.
            raise AccessError(410, f'/api/{parts[2]}/{{id}}/journal was renamed: use /api/{parts[2]}/{{id}}/activity')
        if len(parts) == 5 and parts[4] == 'activity':
            if path_id(parts[3]) is None: raise AccessError(404, 'Record not found')
            from .activity import route
            return route(self, scope, body, user, model, path_id(parts[3]))
        if getattr(model, '__declaration_mode__', False) and method == 'DELETE' and len(parts) == 4:
            if path_id(parts[3]) is None: raise AccessError(404, 'Record not found')
            with self.context(user) as context:
                record = self.policy.record(context._tx, user, model, path_id(parts[3]), 'delete')
                if b'if-match' not in dict(scope.get('headers', [])): raise AccessError(428, 'A current If-Match revision is required')
                self.check_revision(scope, context._tx, user, record)
                context.delete(model, record.id)
            return 204, None, []
        # Attachments and line pages have their own routes on every model.
        own_route = len(parts) >= 5 and parts[4] in ('attachments', 'lines', 'related', 'prints') or len(parts) in (4, 5) and parts[3] == 'import'
        if getattr(model, '__declaration_mode__', False) and method in ('POST', 'PATCH') and not own_route:
            record_id = None
            if len(parts) >= 4:
                if path_id(parts[3]) is None:
                    raise AccessError(404, 'Record not found')
                record_id = path_id(parts[3])
            action = parts[5] if len(parts) == 6 and parts[4] == 'actions' and method == 'POST' else None
            move = parts[5] if len(parts) == 6 and parts[4] == 'moves' and method == 'POST' else None
            if not ((len(parts) == 3 and method == 'POST') or (len(parts) == 4 and method == 'PATCH') or action or move):
                raise AccessError(405, 'Method not allowed')
            plan = self.registry.plan_for(model)
            recalculate = False
            calculation = None
            has_calculation = plan is not None and '_calculation' in body
            if has_calculation:
                body = dict(body)
                calculation = body.pop('_calculation')
            with self.context(user) as context:
                if retry is not None:
                    repeated = self.repeated_create(context._tx, user, model, retry)
                    if repeated is not None:
                        return repeated
                if has_calculation:
                    self.check_calculation(model, calculation)
                    recalculate = calculation.get('recalculate', False)
                context._recalculate = (model, record_id) if recalculate and record_id else None
                context._person = None if action or move else (model, record_id)
                if record_id:
                    record = self.policy.record(context._tx, user, model, record_id, 'update')
                    if b'if-match' not in dict(scope.get('headers', [])):
                        raise AccessError(428, 'A current If-Match revision is required')
                    self.check_revision(scope, context._tx, user, record)
                values = {} if action else body
                remark = None
                if move is not None:
                    # A move's body holds its remark next to the values it asks for.
                    values = dict(body)
                    remark = values.pop('remark', None)
                result = context._write(model, record_id, values, action=action, arguments=body if action else None,
                                        move=move, remark=remark)
                if '_outcome' in result:
                    # An action's Outcome, or the prompt it returned, with a single-use ticket (evlet/prompts.py).
                    from .prompts import outcome_of
                    result['_outcome'] = outcome_of(self, context, result['_outcome'], origin=f'action:{action}',
                                                    model=model, record_id=record_id)
                if record_id and not (action or move):
                    # A save replaces the saver's unsaved changes (docs/internal/unsaved-changes.md).
                    self.unsaved.record_saved(context._tx.connection, user, parts[2], record_id,
                                              if_match=dict(scope.get('headers', [])).get(b'x-evlet-draft-revision'))
                if not (action or move):
                    self.remember(context._tx, user, model, result['id'])
                answer = self.saved_answer(context._tx, user, model, result['id'], context=context, written=result,
                                           status=201 if record_id is None else 200)
                self.remember_create(context._tx, retry, result['id'])
            return answer
        if len(parts) == 3 and method == 'GET':
            return self.page(scope, user, model)
        if len(parts) == 3 and method == 'POST':
            with self.database.transaction() as tx:
                if retry is not None:
                    repeated = self.repeated_create(tx, user, model, retry)
                    if repeated is not None:
                        return repeated
                record = self.create_plain(tx, user, model, body)
                self.remember(tx, user, model, record.id)
                status, result, headers = self.saved_answer(tx, user, model, record.id)
                self.remember_create(tx, retry, record.id)
            return status, result, [*headers, (b'location', f'/api/{parts[2]}/{record.id}'.encode())]
        if len(parts) == 4 and parts[3] == 'search':
            from .search import route
            return route(self, scope, user, model)
        if len(parts) == 4 and parts[3] == 'remembered':
            allow(method, 'GET')
            with self.database.transaction() as tx:
                return 200, {'values': self.remembered(tx, user, model)}, []
        if len(parts) == 4 and parts[3] == 'import' or len(parts) == 5 and parts[3] == 'import' and parts[4] == 'check':
            from .imports import route
            return route(self, scope, body, user, model, dry_run=len(parts) == 5)
        if len(parts) == 4 and parts[3] in ('aggregate', 'measures', 'list_tabs') or len(parts) == 5 and parts[4] == 'measures':
            from .measures import route
            return route(self, scope, user, model, parts)
        if len(parts) < 4 or path_id(parts[3]) is None:
            raise AccessError(404, 'Record not found')
        record_id = path_id(parts[3])
        if len(parts) >= 6 and parts[4] == 'lines':
            allow(method, 'GET')
            return self.lines(scope, user, model, record_id, parts[5:])
        if len(parts) >= 5 and parts[4] == 'related':
            allow(method, 'GET')
            return self.related(scope, user, model, record_id, parts[5:])
        if len(parts) >= 5 and parts[4] == 'attachments':
            return self.files(user, model, record_id, parts[5:], method, body)
        if len(parts) >= 6 and parts[4] == 'prints' and self.prints is not None:
            return self.prints.record_pdf(scope, user, model, record_id, parts[5:], method)
        if len(parts) != 4 or method not in ('GET', 'PATCH', 'DELETE'):
            raise AccessError(405, 'Method not allowed')
        from .documents import Context
        with self.database.transaction() as tx:
            tx.actor = actor_id(user)
            record = self.policy.record(tx, user, model, record_id, {'GET': 'read', 'PATCH': 'update', 'DELETE': 'delete'}[method])
            if method != 'GET': self.check_revision(scope, tx, user, record)
            if method == 'DELETE':
                for child in self.children.values():
                    if child.parent is model:
                        # Lists are capped at ROW_LIMIT rows, so delete page by page until none are left.
                        while rows := tx.list(child.model, filters={child.link: record_id}, limit=ROW_LIMIT):
                            for row in rows:
                                self.policy.record(tx, user, child.model, row.id, 'delete')
                                tx.delete(child.model, row.id)
                self.changed(tx, model, record_id, deleted=True)
                tx.delete(model, record_id)
                tx.connection.run(qb.delete('evlet_attachments').where(model=parts[2], record_id=record_id))
                self.unsaved.record_deleted(tx.connection, parts[2], record_id)
                return 204, None, []
            if method == 'PATCH':
                values, children = self.split_body(body)
                drop_echoes(model, values, record._values, readable=self.policy.fields(user, model))
                self.policy.check_values(tx, user, model, values)
                self.controls.custom.enforce(model, dict(model(**{**record._values, **values})._values), record._values)
                record = tx.update(model, record_id, **values)
                self.policy.record(tx, user, model, record_id, 'update')
                self.save_children(tx, user, record, children)
                self.changed(tx, model, record_id)
                self.remember(tx, user, model, record_id)
                self.unsaved.record_saved(tx.connection, user, parts[2], record_id,
                                          if_match=dict(scope.get('headers', [])).get(b'x-evlet-draft-revision'))
            loaded = {} if method == 'GET' else None
            result = self.detail(tx, user, record, row_limit=None, loaded=loaded)
            etag = self.revision(result)
            extra = {}
            if method == 'GET':
                context = Context(self, tx, user, readonly=True)
                extra = self.availability(context, model, record, loaded)
                result = self.add_virtual_values(context, model, record_id, self.embedded(result), loaded, record)
            else:
                result = self.embedded(result)
        return 200, {**result, **extra}, [(b'etag', etag)]

    def create_request(self, scope, body, user, model):
        """An optional retry key for model creation, scoped to this database, account and credential."""
        keys = [value for name, value in scope.get('headers', ()) if name.lower() == b'idempotency-key']
        if not keys:
            return None
        if len(keys) != 1 or not re.fullmatch(rb'[A-Za-z0-9._:-]{1,128}', keys[0]):
            raise ValidationError({'idempotency_key': 'Use one Idempotency-Key of 1 to 128 letters, digits, dots, underscores, colons or hyphens'})
        access = user.access
        principal = json.dumps([user.id, access.key_id if access else None, access.assistant if access else None,
                                access.origin if access else None], separators=(',', ':'))
        return {'principal': principal, 'model': self.registry.name_for(model),
                'key': hashlib.sha256(keys[0]).hexdigest(),
                'request_hash': hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()}

    def repeated_create(self, tx, user, model, request):
        self.policy.require(user, model, 'create')
        identity = {key: request[key] for key in ('principal', 'model', 'key')}
        previous = tx.connection.run(qb.select('evlet_create_requests').where(**identity)).one()
        if previous is None:
            return None
        if previous['expires'] <= int(time.time()):
            tx.connection.run(qb.delete('evlet_create_requests').where(**identity))
            return None
        if previous['request_hash'] != request['request_hash']:
            raise AccessError(409, 'This Idempotency-Key was already used with different values')
        # The replay applies today's read permissions: a record this caller can no longer read is not found.
        record = self.policy.record(tx, user, model, RecordId(previous['record_id']))
        status, result, headers = self.saved_answer(tx, user, model, record.id)
        return status, result, [*headers, (b'location', f'/api/{request["model"]}/{record.id}'.encode()),
                                (b'idempotency-replayed', b'true')]

    def saved_answer(self, tx, user, model, record_id, *, context=None, written=None, status=201):
        """(status, body, headers) answering a save of one record, so a create and its replay answer alike.

        The body is the record's detail with its first page of rows, the moves and actions available now, its
        virtual results and the `_calculation` stamp; the ETag covers every readable row. `written` is what a
        document write returned (every readable row, and possibly `_row_ids`, `_outcome` and `_job`, which only
        the write itself reports and the ETag leaves out); without it the record is read here.
        """
        from .documents import Context
        record, loaded = tx.get(model, RecordId(record_id)), None
        if written is None:
            loaded = {}
            written = self.detail(tx, user, record, row_limit=None, loaded=loaded)
        # A read context is made only when needed: making one reads the database list.
        extra = self.availability(context or Context(self, tx, user, readonly=True), model, record, loaded)
        etag = self.revision({key: value for key, value in written.items() if key not in ('_row_ids', '_outcome', '_job')})
        result = self.embedded(written)
        if self.virtual_models(model) and self.policy.allows(user, model, 'read'):
            reader = Context(self, tx, user, readonly=True)
            result = self.add_virtual_values(reader, model, record.id, result, loaded, record if loaded is not None else None)
        result = {**result, **extra}
        plan = self.registry.plan_for(model)
        if plan is not None:
            result['_calculation'] = {'language': plan['language'], 'model_schema_hash': plan['model_schema_hash']}
        return status, result, [(b'etag', etag)]

    @staticmethod
    def remember_create(tx, request, record_id):
        if request is None:
            return
        now = int(time.time())
        # Indexed expiry keeps retention to a day without a scheduler or an external cache.
        tx.connection.run(qb.delete('evlet_create_requests').where(qb.le('expires', now)))
        tx.connection.run(qb.insert('evlet_create_requests', **request, record_id=int(RecordId(record_id)), expires=now + 86400))

    def virtual_models(self, model):
        """Whether a document or any of its owned row models declares a virtual (stored=False) result."""
        cache = self.__dict__.setdefault('_virtual_models', {})
        if model not in cache:
            cache[model] = False  # An owned table never contains its owner; this only guards the walk.
            cache[model] = any(not field.stored for field in model.__declared_fields__.values()) or any(
                self.virtual_models(child.model) for child in self.children.values() if child.parent is model)
        return cache[model]

    def virtual_values(self, context, model, record_id, loaded=None, record=None):
        """A saved document's virtual results (compute, fetch, Query lookups, query functions), as the caller sees them.

        Returns {(model, record or row id): {field: value}}. They are calculated as the draft preview calculates
        them, from the saved values and every saved row (rows a row scope hides too, as on a save), and each one is
        given only when the field is readable, like a stored field. `loaded` holds the owned rows a detail of
        `record` just read (see `detail`); when it has them all, they are not read again.
        """
        if not getattr(model, '__declaration_mode__', False) or model in self.child_models or not self.virtual_models(model):
            return {}
        from .documents import keeps_saved_results, load_draft, settle, walk
        from .guards import loaded_document
        try:
            draft = loaded_document(self, model, record, loaded, context=context) if record is not None else None
            if draft is None:
                draft, previous = load_draft(context, model, record_id, {}, preview=True)
            else:
                previous = loaded_document(self, model, record, loaded, context=context)
            kept = bool(keeps_saved_results(context, model, previous))
            settle(context, draft, complete=False, previous=previous, kept=kept, checks=False)
        except (AccessError, ValidationError):
            # A result that reads what this user cannot, or a document over its row limit, is left out.
            return {}
        result, readable, serialized = {}, {}, {}
        for _, item in walk(draft):
            definition = item._definition
            if item.id is None or not any(not field.stored for field in definition.__declared_fields__.values()):
                continue
            if definition not in readable:
                readable[definition] = self.policy.fields(context.user, definition)
            values = {}
            for name, field in definition.__declared_fields__.items():
                if field.stored or name not in readable[definition] or name.startswith('evlet_'):
                    continue
                try:
                    values[name] = field.serialize(item._values.get(name))
                except Exception:
                    values[name] = None
            result[definition, item.id] = values
            serialized.setdefault(definition, []).append(values)
        # Calculated Links and References the user cannot follow are emptied, one batch per model.
        for definition, rows in serialized.items():
            self.policy.hide_unfollowable(context._tx, context.user, definition, rows)
        return result

    def apply_virtual_values(self, model, node, values):
        """Put virtual_values() into a serialized record or row and its embedded rows, matched by model and id."""
        if not values or not isinstance(node, dict) or 'section' in node:
            return node
        node.update(values.get((model, node.get('id')), {}))
        for child in self.children.values():
            if child.parent is model:
                for row in (node.get('children') or {}).get(child.name, ()):
                    self.apply_virtual_values(child.model, row, values)
        return node

    def add_virtual_values(self, context, model, record_id, result, loaded=None, record=None):
        """A record's detail with its virtual results (see virtual_values). They are not part of the ETag: they
        may read other records or the date, which a save of this record does not change."""
        return self.apply_virtual_values(model, result, self.virtual_values(context, model, record_id, loaded, record))

    def availability(self, context, model, record, loaded=None):
        """Moves and actions the caller may use on a saved record now (`_moves`, `_actions`, `_locked`); not part of the ETag.

        `loaded` holds the owned rows a detail of the record just read (see `detail`), for guards that read rows.
        """
        from .activity import summary as activity_summary
        result = activity_summary(self, context._tx, model, record.id)
        if model.__state__ is None and model not in self.registry.guards:
            return result
        from .guards import availability
        reader = context.read_context()
        from .statemanager import releasing, state_shown, version_of
        if releasing(model) and state_shown(reader, model):
            result['_version'] = version_of(reader, model, record)
            if result['_version']['number'] is not None:
                # A record with a version is kept: delete answers 409, so screens do not offer it.
                result['_deletable'] = False
        return {**availability(self, reader, model, record, loaded), **result}

    def field_expressions(self, user, model):
        """Serialized finite expressions per readable field: compute, initial and the three rules.

        A calculation or initial is shown with its field, which is readable only when its inputs are.
        A rule is shown only when this role can read every input it reads; it is still enforced.
        """
        plan = self.registry.plan_for(model)
        if plan is None:
            return {}
        owners, path, item = {child.model: child for child in self.children.values()}, [], model
        while item in owners:
            path.insert(0, owners[item].name)
            item = owners[item].parent
        result = {}
        for entry in plan['fields']:
            if entry['path'] != path or entry.get('table'):
                continue
            kind = entry.get('kind') or 'compute'
            if kind in RULES and not self.policy.expression_allowed(user, model, entry['field'], kind):
                continue
            result.setdefault(entry['field'], dict(EMPTY_EXPRESSIONS))[kind] = entry['expression']
        return result

    def calculation_projection(self, user, model, plan):
        """Which calculated results this user may evaluate locally; never ships hidden inputs.

        A result is local only when it and its whole input closure are readable and every collection
        it aggregates is complete for this user. Other results are withheld (no declassification policy).
        The plan itself is shipped only when every calculated field is local for this user.
        """
        owners = {child.model: child for child in self.children.values()}
        models = {}
        for item in self.registry.models.values():
            path, current = [], item
            while current in owners:
                path.insert(0, owners[current].name)
                current = owners[current].parent
            if current is model:
                models[tuple(path)] = item
        def readable(target):
            return self.policy.fields(user, target) if target is not None and self.policy.allows(user, target, 'read') else set()
        capabilities, local, withheld, intermediates = {}, True, set(), {}
        for field in plan['fields']:
            target = models.get(tuple(field['path']))
            if field.get('table'):
                # A Table's rule ships when its rows and every input it reads are readable. applies_when empties the
                # Table for calculations, so withholding it would make the preview disagree: then no plan is shipped.
                rows = models.get(tuple(field['path']) + (field['field'],))
                shown = rows is not None and self.policy.allows(user, rows, 'read') and target is not None and self.policy.allows(user, target, 'read')
                if not shown or not self.policy.expression_allowed(user, target, field['field'], field['kind']):
                    withheld.add(field['target'])
                    local = local and (not shown or field['kind'] != 'applies_when')
                continue
            if field.get('kind'):
                # Rules and initial suggestions over inputs this role cannot read are left out of the shipped
                # plan (the server still applies them). Leaving out one that writes a value would make the
                # preview disagree with the save, so then no plan is shipped.
                readable_field = field['field'] in readable(target)
                if not readable_field or not self.policy.expression_allowed(user, target, field['field'], field['kind']):
                    withheld.add(field['target'])
                    local = local and (not readable_field or field['kind'] not in ('initial', 'applies_when'))
                continue
            # Link lookups are local only when the browser can read their records through the record routes.
            fetchable = all(self.registry.models[name] not in self.child_models for scope, name, _ in field['reads'] if scope == 'lookup')
            if field['field'] in readable(target) and fetchable:
                capabilities[field['target']] = 'local_universal'
                continue
            if target is not None and fetchable and self.policy.allows(user, target, 'read') and self.policy.intermediate(user, target, field['field']):
                # A hidden intermediate: computed in the browser for the formulas that read it, never shown or named.
                intermediates.setdefault(tuple(field['path']), set()).add(field['field'])
                continue
            local = False
            # Fields this role cannot see at all are not named.
            if target is not None and self.policy.allows(user, target, 'read') and field['field'] in self.policy.presented(user, target):
                capabilities[field['target']] = 'unavailable'
        result = {'language': plan['language'], 'numeric_profile': plan['numeric_profile'],
                  'model_schema_hash': plan['model_schema_hash'], 'capabilities': capabilities}
        if local:
            # Ship only fields this role can read: no hidden names, bounds or defaults.
            from copy import deepcopy
            from .calc import fingerprint
            projected = deepcopy(dict(plan))
            projected['fields'] = [field for field in projected['fields'] if field['target'] not in withheld]
            # Owned tables this role cannot read are left out with everything below them.
            hidden_paths = [tuple(entry['path']) for key, entry in projected['tables'].items() if key != '$root'
                            and (models.get(tuple(entry['path'])) is None or not self.policy.allows(user, models[tuple(entry['path'])], 'read'))]
            for key in list(projected['tables']):
                path = tuple(projected['tables'][key]['path'])
                if any(path[:len(item)] == item for item in hidden_paths):
                    del projected['tables'][key]
            for entry in projected['tables'].values():
                entry['tables'] = [name for name in entry['tables'] if tuple(entry['path']) + (name,) not in hidden_paths]
            for entry in projected['tables'].values():
                target = models.get(tuple(entry['path']))
                visible = readable(target) | intermediates.get(tuple(entry['path']), set())
                entry['fields'] = {name: meta for name, meta in entry['fields'].items() if name in visible}
                # Looked-up fields are named only when this role can read them; withheld rules may read others.
                if 'lookups' in entry:
                    lookups = [{**lookup, 'fields': [name for name in lookup['fields'] if name in readable(self.registry.models[lookup['model']])]}
                               for lookup in entry['lookups']]
                    entry['lookups'] = [lookup for lookup in lookups if lookup['fields']]
                    if not entry['lookups']:
                        del entry['lookups']
            projected['source_plan_hash'] = plan['model_schema_hash']
            projected['model_schema_hash'] = fingerprint(projected)
            result['plan'] = projected
        return result

    def check_calculation(self, model, calculation):
        """A finite-v1 client names the plan it previewed; a different active plan is a conflict."""
        plan = self.registry.plan_for(model)
        if plan is None or not isinstance(calculation, dict) or set(calculation) - {'language', 'model_schema_hash', 'recalculate'} \
                or type(calculation.get('recalculate', False)) is not bool:
            raise ValidationError({'calculation': 'Invalid calculation metadata'})
        if calculation.get('language', plan['language']) != plan['language'] or calculation.get('model_schema_hash') != plan['model_schema_hash']:
            raise AccessError(409, 'SCHEMA_VERSION_MISMATCH: this document uses a newer calculation plan; reload it')

    @staticmethod
    def revision(detail):
        # `_audit` names people by their current display name, which must not change the record's revision.
        detail = {key: value for key, value in detail.items() if key != '_audit'}
        encoded = json.dumps(detail, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()
        return ('"' + hashlib.sha256(encoded).hexdigest() + '"').encode()

    def record_revision(self, tx, user, record):
        """The ETag of a record as this user sees it: every readable row of every collection, not the first page."""
        return self.revision(self.detail(tx, user, record, row_limit=None))

    @staticmethod
    def embedded(detail, limit=EMBEDDED_ROWS):
        """A full detail cut to the first `limit` rows per collection, with `children_pages` for longer ones.

        Gives the same result as detail(row_limit=limit), so a response and its ETag come from one read.
        """
        if not isinstance(detail.get('children'), dict):
            return detail
        result, children = dict(detail), {}
        for name, rows in detail['children'].items():
            children[name] = [Business.embedded(row, limit) for row in rows[:limit]]
            if len(rows) > limit:
                result['children_pages'] = {**result.get('children_pages', {}), name: {'total': len(rows), 'limit': limit, 'partial': True}}
        result['children'] = children
        return result

    def check_revision(self, scope, tx, user, record):
        expected = dict(scope.get('headers', [])).get(b'if-match')
        if expected is not None and expected != self.record_revision(tx, user, record):
            raise AccessError(409, 'This record changed since you opened it. Reload it before saving.')

    def accounts(self, scope, body, user):
        """The older account routes: the same access check, limits and audit rows as Controls Users."""
        path, method = scope['path'], scope['method']
        if not self.controls.allows(scope, user):
            raise AccessError(403, 'Administrator access required')
        self.controls.check(scope, user)
        if method not in ('GET', 'HEAD'):
            # Account changes are Controls changes: a recent two-step code, as in Controls.
            self.settings.recently_verified(user)
        if path == '/api/auth/users':
            if method == 'GET':
                try:
                    query = parse_qs(scope.get('query_string', b'').decode('ascii'), keep_blank_values=True, max_num_fields=1)
                    if set(query) - {'offset'}:
                        raise ValueError()
                    offset = int(query.get('offset', ['0'])[0])
                except (ValueError, UnicodeError):
                    raise ValidationError({'offset': 'Use a valid offset'})
                return 200, self.auth.user_page(offset), []
            if method == 'POST':
                return 201, self.controls.add_user(user, body).public(), []
        match = re.fullmatch(r'/api/auth/users/([1-9][0-9]{0,18})', path)
        if match and method == 'PATCH' and int(match[1]) <= 2**63-1:
            if not isinstance(body, dict) or 'sessions' in body:
                raise ValidationError({'_form': 'Use role, active, or password'})
            self.controls.change_user(user, int(match[1]), body)
            return 204, None, []
        raise AccessError(405, 'Method not allowed')

    # ---------- remember=True: a person's last saved values (evlet_user_prefs, scope "remember") ----------

    @staticmethod
    def remembered_fields(model):
        return [name for name, field in model.__declared_fields__.items() if getattr(field, 'remember', False)]

    def remember(self, tx, user, model, record_id):
        """Keep what a person just saved in the model's remember=True fields, for the next new record's form.
        Saves through an API key are integrations, not a person's habit, so they are not kept."""
        names = self.remembered_fields(model)
        if not names or user is None or not user.id or getattr(user, 'access', None) is not None or not tx.connection.table_exists('evlet_user_prefs'):
            return
        from .identity import jsonable
        record, resource = tx.get(model, record_id), self.registry.name_for(model)
        for name in names:
            value = jsonable(model.__declared_fields__[name].serialize(record._values.get(name)))
            key = f'{resource}.{name}'
            if value in (None, '', []):
                tx.connection.run(qb.delete('evlet_user_prefs').where(user_id=user.id, scope='remember', key=key))
            else:
                tx.connection.run(qb.insert('evlet_user_prefs', user_id=user.id, scope='remember', key=key, value=json.dumps(value))
                                  .on_conflict('user_id', 'scope', 'key').do_update(value=qb.col('excluded.value')))

    def remembered(self, tx, user, model):
        """{field: value} a new record's form suggests to this person: their last saved value in each remember=True
        field they may still write, still valid, and for a Link still a record they can read."""
        names = self.remembered_fields(model)
        if not names or not self.policy.allows(user, model, 'create') or not user.id or not tx.connection.table_exists('evlet_user_prefs'):
            return {}
        resource, writable = self.registry.name_for(model), self.policy.fields(user, model, write=True)
        stored = {row['key']: row['value'] for row in tx.connection.run(
            qb.select('evlet_user_prefs', 'key', 'value').where(qb.in_('key', [f'{resource}.{name}' for name in names]), user_id=user.id, scope='remember'))}
        values = {}
        for name in names:
            field, raw = model.__declared_fields__[name], stored.get(f'{resource}.{name}')
            if raw is None or name not in writable:
                continue
            try:
                value = field.clean(json.loads(raw))
            except (ValueError, TypeError):
                continue
            if isinstance(field, Link) and not field.ledger_target:
                target = self.registry.resolve(field.target)
                if not self.policy.visible(tx, user, target, [value]):
                    continue
            values[name] = field.serialize(value)
        return values

    def create_plain(self, tx, user, model, body):
        """POST /api/{model} for a model that is not declarative: permissions, Controls, naming, child rows.

        Returns the new record; `saved_answer` gives the response."""
        self.policy.require(user, model, 'create')
        tx.actor = actor_id(user)
        values, children = self.split_body(body)
        from .documents import drop_empty_name, host_today
        from .sequences import name_new, naming_rules
        drop_empty_name(self.registry, model, values)
        rules = naming_rules(self.registry, model)
        if rules is not None and rules.field == 'name' and rules.system and values.get('name') not in (None, ''):
            raise ValidationError({'name': 'Assigned on save'})
        drop_echoes(model, values, readable=self.policy.fields(user, model))
        self.policy.check_values(tx, user, model, values)
        values = self.controls.custom.prepare(model, values)
        cleaned = dict(model(**values)._values)
        self.controls.custom.enforce(model, cleaned, None)
        name = name_new(tx.connection, self.registry, model, cleaned, host_today(self), user.username, record=model(**cleaned))
        if name:
            values[self.registry.naming[model].field] = name
        record = tx.create(model, **values)
        self.policy.record(tx, user, model, record.id, 'create')
        self.save_children(tx, user, record, children)
        self.changed(tx, model, record.id)
        return record

    @staticmethod
    def split_body(body):
        values = dict(body)
        children = values.pop('children', {})
        if not isinstance(children, dict):
            raise ValidationError({'children': 'Use an object of child collections'})
        return values, children

    def save_children(self, tx, user, parent, collections):
        try:
            self._save_children(tx, user, parent, collections)
        except ValidationError as exc:
            # Child validate() errors may name child fields this user cannot read.
            models = [child.model for child in self.children.values() if child.parent is type(parent)]
            errors = {key: value for key, value in exc.errors.items()
                      if not any(key in model.__declared_fields__ and key not in self.policy.fields(user, model) for model in models)}
            parts = [str(ValidationError(errors))] if errors else []
            if len(errors) < len(exc.errors): parts.append('One or more values are invalid')
            raise ValidationError({'children': '; '.join(parts)}) from None

    def _save_children(self, tx, user, parent, collections):
        for name, rows in collections.items():
            child = self.children.get((type(parent), name))
            if child is None or not isinstance(rows, list) or len(rows) > ROW_LIMIT:
                raise ValidationError({'children': f'Use a known child collection with at most {ROW_LIMIT} rows'})
            if tx.count(child.model, filters={child.link: parent.id}) > ROW_LIMIT:
                raise ValidationError({'children': f'This collection exceeds the {ROW_LIMIT}-row editor limit'})
            existing, hidden = {}, set()
            for row in tx.list(child.model, filters={child.link: parent.id}, limit=ROW_LIMIT):
                existing[row.id] = row
                try:
                    self.policy.record(tx, user, child.model, row.id)
                except AccessError:
                    hidden.add(row.id)
            kept = set()
            for row in rows:
                if not isinstance(row, dict):
                    raise ValidationError({'children': 'Each child must be an object'})
                values = dict(row)
                row_id = values.pop('id', None)
                if child.link in values:
                    raise AccessError(403, 'The parent link is managed by the collection')
                original = existing.get(item_id(row_id)) if row_id is not None else None
                drop_echoes(child.model, values, original._values if original else None, readable=self.policy.fields(user, child.model))
                self.policy.check_values(tx, user, child.model, values)
                if row_id is not None:
                    try:
                        row_id = RecordId(row_id)
                    except ValueError:
                        row_id = None
                    if row_id is None or row_id not in existing or row_id in kept:
                        raise ValidationError({'children': 'Child ID must belong to this parent and appear once'})
                    self.policy.record(tx, user, child.model, row_id, 'update' if values else 'read')
                    if values:
                        tx.update(child.model, row_id, **values)
                        self.policy.record(tx, user, child.model, row_id, 'update')
                    kept.add(row_id)
                else:
                    self.policy.require(user, child.model, 'create')
                    added = tx.create(child.model, **{**values, child.link: parent.id})
                    self.policy.record(tx, user, child.model, added.id, 'create')
            for row_id in existing.keys() - kept - hidden:
                self.policy.record(tx, user, child.model, row_id, 'delete')
                tx.delete(child.model, row_id)

    def detail(self, tx, user, record, *, row_limit=EMBEDDED_ROWS, loaded=None):
        """A record with its readable owned rows at every depth, in position order.

        Each collection embeds at most `row_limit` rows (None embeds all). A collection with more
        readable rows is listed under `children_pages` with its total so a client can page it.
        Rows load one table level at a time, so the statement count does not grow with the rows.
        A `loaded` dict receives the saved rows read ({(child, owner id): records}) and is marked
        partial when some saved rows were left out (unreadable, outside the row scope or not embedded).
        """
        result = self.policy.serialize(tx, user, record)
        self.embed(tx, user, type(record), {record.id: result}, row_limit, loaded)
        info = audit_detail(self, tx, user, record)
        if info is not None:
            result['_audit'] = info
        return result

    def embed(self, tx, user, model, results, row_limit=EMBEDDED_ROWS, loaded=None):
        """Add readable owned rows to serialized records of one model ({id: result}), level by level."""
        from .documents import owned_rows
        for child in self.children.values():
            if child.parent is not model:
                continue
            readable = self.policy.allows(user, child.model, 'read')
            if loaded is not None and (not readable or row_limit is not None or self.policy.rule(user, child.model).scope is not None):
                loaded['partial'] = True
            if not readable:
                continue
            found = owned_rows(tx, child, list(results), scope=self.policy.scope(user, child.model), limit=row_limit)
            if loaded is not None:
                loaded.update({(child, owner): found.get(owner, ((), 0))[0] for owner in results})
            records = [record for owner in results for record in found.get(owner, ((), 0))[0]]
            values = dict(zip((record.id for record in records), self.policy.serialize_many(tx, user, records)))
            for value in values.values():
                value.pop(child.link, None)
                value.pop('evlet_position', None)
            from . import sections
            headings = sections.load(tx, child, list(results))
            for owner, result in results.items():
                rows, total = found.get(owner, ((), 0))
                listed = [values[record.id] for record in rows]
                if owner in headings:
                    # Section rows {"id", "section"} in their places; rows not embedded take their sections with them.
                    listed = sections.payload([(record.evlet_position, record.id, values[record.id]) for record in rows],
                                              headings[owner], complete=total <= len(rows))
                result.setdefault('children', {})[child.name] = listed
                if total > len(rows):
                    result.setdefault('children_pages', {})[child.name] = {'total': total, 'limit': row_limit, 'partial': True}
            if values:
                self.embed(tx, user, child.model, values, row_limit, loaded)

    def lines(self, scope, user, model, record_id, path):
        """GET /api/{model}/{id}/lines/{name}[/{row id}/{name}...]: one page of a readable owned collection."""
        limit, offset, _ = page_query(scope.get('query_string', b''), default=EMBEDDED_ROWS, maximum=ROW_LIMIT,
                                      message=f'Use a limit of 1 to {ROW_LIMIT} rows and a nonnegative offset')
        if len(path) % 2 != 1:
            raise AccessError(404, 'Route not found')
        with self.database._connection() as connection:
            connection.snapshot()
            tx = Session(connection, self.registry)
            self.policy.record(tx, user, model, record_id)
            owner, owner_id = model, record_id
            for index in range(0, len(path), 2):
                child = self.children.get((owner, path[index]))
                if child is None or not self.policy.allows(user, child.model, 'read'):
                    raise AccessError(404, 'Collection not found')
                if index + 1 == len(path):
                    break
                if path_id(path[index + 1]) is None:
                    raise AccessError(404, 'Record not found')
                row = self.policy.record(tx, user, child.model, path_id(path[index + 1]))
                if getattr(row, child.link) != owner_id:
                    raise AccessError(404, 'Record not found')
                owner, owner_id = child.model, row.id
            where = [item for item in (self.policy.scope(user, child.model), qb.eq(f'record.{child.link}', owner_id)) if not qb.always(item)]
            table = qb.table(self.registry.name_for(child.model), 'record')
            order = ('record.evlet_position', 'record.id') if 'evlet_position' in child.model.__fields__ else ('record.id',)
            rows = [child.model._from_row(row) for row in connection.run(
                qb.select(table).where(*where).order_by(*order).limit(limit).offset(offset)).all()]
            total = connection.run(qb.select(table, qb.count()).where(*where)).value()
            items = dict(zip((row.id for row in rows), self.policy.serialize_many(tx, user, rows)))
            for item in items.values():
                item.pop(child.link, None)
                item.pop('evlet_position', None)
            if items:
                self.embed(tx, user, child.model, items)
                # Virtual results of the page's rows, calculated over the whole saved document as on its detail.
                if self.virtual_models(child.model):
                    from .documents import Context
                    virtual = self.virtual_values(Context(self, tx, user, readonly=True), model, record_id)
                    for item in items.values():
                        self.apply_virtual_values(child.model, item, virtual)
            listed = list(items.values())
            from . import sections
            headings = sections.load(tx, child, [owner_id]).get(owner_id)
            if headings:
                # A page carries the section rows placed after the previous page's last row and up to its own last row
                # (the last page also those after it).
                before = connection.run(qb.select(table, 'record.evlet_position', 'record.id').where(*where).order_by(*order)
                                        .limit(1).offset(offset - 1)).one() if offset else None
                floor = (before[0], before[1]) if before else None
                headings = [item for item in headings if floor is None or (item._values['evlet_position'], item.id) > floor]
                listed = sections.payload([(row.evlet_position, row.id, items[row.id]) for row in rows], headings,
                                          complete=offset + len(rows) >= total)
        return 200, {'items': listed, 'total': total, 'limit': limit, 'offset': offset}, []

    def visible_relations(self, user, model):
        """Relations whose records this role may read and whose Link it may see."""
        return [relation for relation in self.relations.get(model, ())
                if self.policy.allows(user, relation.source, 'read') and relation.link in self.policy.fields(user, relation.source)]

    def relation_order(self, user, relation):
        """The part of a relation's order this role may use, by the rule of the list route's order_by.

        A field must be readable, and a Link must not point to a model with a row scope for the role,
        since ordering by it would reveal which rows link to records the role cannot see.
        """
        source = relation.source
        readable = self.policy.fields(user, source)
        def allowed(name):
            field = source.__fields__.get(name)
            return name == 'id' or name in readable and not (
                isinstance(field, Link) and self.policy.rule(user, field.target).scope is not None)
        return [item for item in relation.order if allowed(item.lstrip('-'))] or ['-id']

    def related(self, scope, user, model, record_id, path):
        """GET /api/{model}/{id}/related/{name}: one page of the records whose Link points to a readable record.

        GET /api/{model}/{id}/related, without a name, counts each visible relation's records in one read.
        """
        if not path:
            return self.related_counts(scope, user, model, record_id)
        relation = next((item for item in self.visible_relations(user, model) if len(path) == 1 and item.name == path[0]), None)
        if relation is None:
            raise AccessError(404, 'Relation not found')
        limit, offset, _ = page_query(scope.get('query_string', b''), default=relation.limit, maximum=ROW_LIMIT,
                                      message=f'Use a limit of 1 to {ROW_LIMIT} rows and a nonnegative offset')
        source = relation.source
        order = self.relation_order(user, relation)
        with self.database._connection() as connection:
            connection.snapshot()
            tx = Session(connection, self.registry)
            self.policy.record(tx, user, model, record_id)
            where = [item for item in (self.policy.scope(user, source), qb.eq(f'record.{relation.link}', record_id)) if not qb.always(item)]
            table = qb.table(self.registry.name_for(source), 'record')
            ordering = SqlQuery(self.registry, source).ordering(order)
            rows = [source._from_row(row) for row in connection.run(
                qb.select(table).where(*where).order_by(*ordering).limit(limit).offset(offset)).all()]
            total = connection.run(qb.select(table, qb.count()).where(*where)).value()
            items = self.policy.serialize_many(tx, user, rows)
        return 200, {'items': items, 'total': total, 'limit': limit, 'offset': offset}, []

    def related_counts(self, scope, user, model, record_id):
        """How many records each relation the role can see holds for this record: one snapshot, reads only."""
        if scope.get('query_string', b''):
            raise ValidationError({'query': 'Counts take no query parameters'})
        counts = {}
        with self.database._connection() as connection:
            connection.snapshot()
            tx = Session(connection, self.registry)
            self.policy.record(tx, user, model, record_id)
            for relation in self.visible_relations(user, model):
                source = relation.source
                where = [item for item in (self.policy.scope(user, source), qb.eq(f'record.{relation.link}', record_id)) if not qb.always(item)]
                table = qb.table(self.registry.name_for(source), 'record')
                counts[relation.name] = connection.run(qb.select(table, qb.count()).where(*where)).value()
        return 200, {'counts': counts}, []

    def page(self, scope, user, model):
        self.policy.require(user, model, 'read')
        limit, offset, query = page_query(scope.get('query_string', b''), default=50, maximum=ROW_LIMIT, size=8192,
                                          message='Invalid query parameters', extra=('filters', 'order_by', 'q', 'awaiting'))
        try:
            if query['awaiting'] not in (None, 'me'):
                raise ValueError()
            import json
            filters = json.loads('{}' if query['filters'] is None else query['filters'])
            if not isinstance(filters, (dict, list)):
                raise ValueError()
        except (ValueError, RecursionError):
            raise ValidationError({'query': 'Invalid query parameters'})
        order = query['order_by']
        order = (self.controls.custom.default_order(self.policy, user, model) if order is None else order).split(',')
        children = self.children.values()
        self.policy.query_fields(user, model, filters, order, database=self.database, children=children)
        compiler = SqlQuery(self.registry, model, children=children)
        readable = self.policy.fields(user, model)
        search_fields = [name for name in view_for(model)['search_fields'] if name in readable]
        where = [item for item in (compiler.where(filters, query['q'] or '', search_fields=search_fields),
                                   self.policy.scope(user, model)) if not qb.always(item)]
        ordering = compiler.ordering(order)
        table = qb.table(self.registry.name_for(model), 'record')
        with self.database._connection() as connection:
            connection.snapshot()
            tx = Session(connection, self.registry)
            if query['awaiting'] is not None:
                # Awaiting my approval: records whose waiting approval level this user may approve.
                from .documents import Context
                from .statemanager import awaiting
                where.append(qb.in_('id', awaiting(Context(self, tx, user, readonly=True), model) or [0]))
            rows = connection.run(qb.select(table).where(*where).order_by(*ordering).limit(limit).offset(offset)).all()
            total = connection.run(qb.select(table, qb.count()).where(*where)).value()
            # One visibility check per Link target for the page, not per row.
            items = self.policy.serialize_many(tx, user, [model._from_row(row) for row in rows])
        return 200, {'items': items, 'total': total, 'limit': limit, 'offset': offset}, []

    def schedule_image_purge(self):
        """Held rich text images are purged on each upload; with jobs, also hourly by a framework schedule."""
        from . import images
        from .jobs import Task
        if self.jobs is None or not any(images.holders(model) for model in self.registry.models.values()):
            return
        self.jobs.tasks.setdefault(images.PURGE_TASK, Task(images.PURGE_TASK, images.purge_job(self), max_attempts=1, external=True))
        with self.database.transaction() as tx:
            exists = tx.connection.run(qb.select('evlet_schedules', 'name').where(name=images.PURGE_TASK)).one()
        if not exists:
            self.jobs.schedule(images.PURGE_TASK, images.PURGE_TASK, {}, every=3600)

    def images(self, user, model, tail, method, body):
        """/api/{model}/_images: rich text images of a record not saved yet, held for the person who added them."""
        from . import images
        if len(tail) > 1:
            raise AccessError(404, 'Route not found')
        with self.database.transaction() as tx:
            self.policy.require(user, model, 'create')
            if method == 'POST' and not tail:
                return 201, images.upload(self, tx, user, model, None, body), []
            if method == 'GET' and tail and re.fullmatch(r'[1-9][0-9]{0,18}', tail[0]):
                return images.response(self, images.held(self, tx, user, model, int(tail[0])))
        raise AccessError(405 if not tail else 404, 'Method not allowed' if not tail else 'Image not found')

    def files(self, user, model, record_id, tail, method, body):
        from . import images
        image_route = bool(images.holders(model))
        if (model not in self.attachments and not image_route) or len(tail) > 1:
            raise AccessError(404, 'Attachments unavailable')
        file_id = None
        if tail:
            if not re.fullmatch(r'[1-9][0-9]{0,18}', tail[0]) or int(tail[0]) > 2**63-1:
                raise AccessError(404, 'Attachment not found')
            file_id = int(tail[0])
        name = self.registry.name_for(model)
        with self.database.transaction() as tx:
            record = self.policy.record(tx, user, model, record_id, 'read' if method == 'GET' else 'update')
            if method in ('POST', 'DELETE'):
                from .documents import Context
                from .statemanager import check_attachments
                check_attachments(Context(self, tx, user, readonly=True), model, record)
            args = (name, record_id)
            if method == 'POST' and file_id is None and body.get('purpose') == 'image':
                # A rich text image: its own type check and limits, outside the record's files.
                reply = images.upload(self, tx, user, model, record_id, body)
                self.changed(tx, model, record_id)
                return 201, reply, []
            if model not in self.attachments and (method != 'GET' or file_id is None):
                raise AccessError(404, 'Attachments unavailable')
            if method == 'GET' and file_id is None:
                rows = tx.connection.run(qb.select('evlet_attachments', 'id', 'name', qb.named(qb.coalesce('file_size', qb.length('content')), 'size'))
                                         .where(FILES, model=name, record_id=record_id).order_by('id'))
                return 200, {'items': [dict(row) for row in rows]}, []
            if method == 'POST' and file_id is None:
                filename = body.get('name')
                if set(body) != {'name', 'content'} or not isinstance(filename, str) or not 1 <= len(filename) <= 180 or any(c in '/\\' or unicodedata.category(c)[0] == 'C' for c in filename):
                    # Category C: control (C0, DEL, C1), format (bidi overrides, zero-width), surrogate, private, unassigned.
                    raise ValidationError({'attachment': 'Use a filename without paths or control characters'})
                try:
                    content = base64.b64decode(body['content'], validate=True)
                    filename.encode('utf-8')
                except (ValueError, TypeError, binascii.Error, UnicodeError):
                    raise ValidationError({'attachment': 'Invalid file encoding'})
                limits = self.attachment_limits[model]
                if not 1 <= len(content) <= limits.max_size:
                    raise ValidationError({'attachment': f'Use a nonempty file up to {size_text(limits.max_size)}'})
                if tx.connection.run(qb.select('evlet_attachments', qb.count()).where(FILES, model=name, record_id=record_id)).value() >= limits.max_files:
                    raise ValidationError({'attachment': f'Use at most {limits.max_files} attachment{"s" if limits.max_files > 1 else ""} per record'})
                file_id = self.storage.add(tx, *args, filename, content)
                from .activity import file
                file(self, tx, user, model, record_id, 'added', {'id': file_id, 'name': filename, 'size': len(content)})
                self.changed(tx, model, record_id)
                return 201, {'id': file_id, 'name': filename, 'size': len(content)}, []
            row = tx.connection.run(qb.select('evlet_attachments').where(model=name, record_id=record_id, id=file_id)).one()
            if row is None or (model not in self.attachments and row['purpose'] != 'image'):
                raise AccessError(404, 'Attachment not found')
            if method == 'GET' and row['purpose'] == 'image':
                if not images.readable(self, user, model, record, file_id):
                    raise AccessError(404, 'Attachment not found')
                return images.response(self, row)
            if method == 'DELETE' and row['purpose'] == 'image':
                # A record's images go when its rich text or Image fields no longer refer to them (on save).
                raise AccessError(405, 'Remove the image from the record and save instead')
            if method == 'GET':
                return 200, Download(self.storage.read(row)), [(b'content-type', b'application/octet-stream'), (b'content-disposition', ("attachment; filename*=UTF-8''" + quote(row['name'], safe='')).encode()), (b'content-security-policy', b"default-src 'none'; sandbox")]
            if method == 'DELETE':
                tx.connection.run(qb.delete('evlet_attachments').where(id=file_id))
                from .activity import file
                file(self, tx, user, model, record_id, 'removed', {'id': file_id, 'name': row['name']})
                self.changed(tx, model, record_id)
                return 204, None, []
        raise AccessError(405, 'Method not allowed')

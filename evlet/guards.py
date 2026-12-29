"""Guards and actions on the document pipeline.

Guards (a rule's `when`, an action's `available_when`) are conditions decided on the saved record,
before the operation, in the same transaction. An undecided guard blocks. Rules live in evlet/statemanager.py.
"""

from dataclasses import dataclass
from types import MappingProxyType

from .auth import AccessError, has_role, is_administrator
from .fields import MISSING, Link, Reference
from .models import ValidationError
from .permissions import CALLER


@dataclass(frozen=True)
class Guard:
    """A compiled guard: its IR, the (scope, model, field) inputs it reads and the Link lookups it needs."""
    ir: dict
    reads: tuple
    lookups: MappingProxyType
    # Whether the guard reads owned rows; otherwise the saved root values are enough and no row is loaded.
    whole: bool


def compile_guards(registry, models, child_models):
    """Guards of root documents: {model: {rule key or action name: Guard}}."""
    from .calc import CalcError, _Context, compile_expression, lift
    from .statemanager import conditions
    guards = {}
    for model in models:
        state = model.__state__
        if model in child_models:
            if state is not None:
                raise ValueError(f'{model.__name__}.{state}: a State belongs on a root document, not on Table rows')
            continue
        if state is not None:
            check_kept_copies(registry, model)
        wanted = {} if state is None else conditions(model)
        for name in dir(model):
            declaration = getattr(getattr(model, name, None), '__action__', None)
            if isinstance(declaration, dict) and declaration.get('available_when') is not None:
                wanted[name] = declaration['available_when']
        if not wanted and state is None:
            continue
        tables = {child.name: child.model for child in registry.children if child.parent is model}
        compiled = {}
        for key, expression in wanted.items():
            label = key.replace(':', '_') if key.startswith('rule:') else f'{key}_available_when'
            ir, kind, reads = compile_expression(lift(expression), _Context(model, tables, registry=registry), label)
            if kind != 'boolean':
                raise CalcError('COMPUTE_TYPE_ERROR', f'{model.__name__}: {label} must be a Boolean expression, not {kind}')
            resolved, lookups = [], {}
            for scope, table, read in reads:
                if scope == 'self':
                    resolved.append(('self', model, read))
                elif scope == 'lookup':
                    resolved.append(('lookup', registry.models[table], read))
                    lookups.setdefault(table, set()).add(read)
                elif scope != 'today':
                    resolved.append((scope, tables[table], read))
            whole = any(scope in ('member', 'membership') for scope, _, _ in resolved)
            compiled[key] = Guard(ir, tuple(resolved), MappingProxyType({name: tuple(sorted(fields)) for name, fields in lookups.items()}), whole)
        guards[model] = MappingProxyType(compiled)
    return MappingProxyType(guards)


def check_kept_copies(registry, model):
    """A locked record keeps its fetched copies, so none may follow a versioned=False Link."""
    for member in [model] + [child.model for child in registry.children if registry.root_of(child.model) is model]:
        for name, field in member.__declared_fields__.items():
            if field.fetch and field.stored and field.versioned and not member.__declared_fields__[field.fetch.split('.')[0]].versioned:
                raise ValueError(f'{member.__name__}.{name} is a stored copy that reads a versioned=False field; '
                                 'a locked record keeps its copies, so make the Link versioned '
                                 'or the copy virtual (stored=False)')


# Guard evaluation

def saved_document(item, today):
    """A saved document as conditions read it: its values and its own Tables' rows."""
    from .calc import Saved
    return Saved(item._definition.__declared_fields__, item._values,
                 {name: (rows[0]._definition.__declared_fields__ if rows else {}, [row._values for row in rows])
                  for name, rows in item._rows.items()}, today)


class Guards:
    """Guards of one saved record.

    `values` are the saved root values. `load` returns the document tree, only for guards that read owned rows.
    """
    def __init__(self, context, model, values, load):
        self.context, self.model, self.values, self.load = context, model, values, load
        self.documents = {}

    def session(self, whole):
        from .calc import Saved
        from .documents import host_today
        if whole not in self.documents:
            today = host_today(self.context._business)
            self.documents[whole] = saved_document(self.load(), today) if whole \
                else Saved(self.model.__declared_fields__, self.values, today=today)
        return self.documents[whole]

    def result(self, guard):
        from .calc import Budget, CalcError, MAX_HOPS, Scope, evaluate, error
        from .database import ROW_LIMIT
        business = self.context._business
        try:
            try:
                document = self.session(guard.whole)
            except ValidationError:
                # A document that cannot be loaded for editing (over a row limit) cannot pass a guard either.
                return error('DOCUMENT_STRUCTURE_ERROR', ['guard'])
            self.document = document
            for _ in range(MAX_HOPS + 1):
                scope = Scope(self.document, at='guard')
                outcome = evaluate(guard.ir, scope, Budget())
                wanted = {}
                for name, record_id in scope.misses:
                    if name in guard.lookups and record_id not in self.document.lookups.get(name, {}):
                        wanted.setdefault(name, []).append(record_id)
                if not wanted:
                    return outcome
                # Linked records are read with full access, so the answer does not depend on who asks.
                lookups = dict(self.document.lookups)
                for name, ids in wanted.items():
                    target, found = business.registry.models[name], dict(lookups.get(name, {}))
                    for start in range(0, len(ids), ROW_LIMIT):
                        for record in self.context._tx.list(target, filters={'id__in': ids[start:start + ROW_LIMIT]}, limit=ROW_LIMIT):
                            found[record.id] = {**found.get(record.id, {}), **{field: target.__declared_fields__[field].serialize(getattr(record, field))
                                                                            for field in guard.lookups[name]}}
                    lookups[name] = found
                if lookups == self.document.lookups:
                    return outcome
                self.document.lookups = lookups
            return outcome
        except CalcError as exc:
            return error(exc.code, ['guard'])


def readable(policy, user, guard):
    """Whether this role may read every input of a guard; cached per role like rule expressions."""
    cache = policy.__dict__.setdefault('_guards', {})
    key = (user.role, is_administrator(user), getattr(user, 'access', None), id(guard))
    if key not in cache:
        cache[key] = policy.reads_allowed(user, guard.reads)
    return cache[key]


def blocked_reason(outcome, open_inputs, noun):
    """None when a guard is true; otherwise a plain-English reason (generic over unreadable inputs)."""
    if outcome.state == 'ready' and outcome.value is True:
        return None
    if not open_inputs:
        return f'This {noun} is not available now'
    if outcome.state == 'ready':
        return f'The condition for this {noun} is not met'
    if outcome.state == 'pending':
        return f'The condition for this {noun} needs values that are not filled in yet'
    return f'The condition for this {noun} could not be checked'


def check_guard(context, guards, guard, label, noun):
    """Raise 409 unless the guard is true on the saved record."""
    if guard is None:
        return
    reason = blocked_reason(guards.result(guard), readable(context._business.policy, context.user, guard), noun)
    if reason is not None:
        raise AccessError(409, f'{label} is not available: {reason[0].lower()}{reason[1:]}')


def action_available(context, model, method, declaration, saved):
    """Raise 409 unless the action's available_when holds on the saved record."""
    if saved is not None:
        guard = context._business.registry.guards.get(model, {}).get(method.__name__)
        check_guard(context, Guards(context, model, saved._values, lambda: saved), guard, declaration['label'], 'action')


def action_arguments(context, model, method, declaration, arguments, saved):
    """Check availability on the saved record, then validate and clean the inputs of a model action."""
    from .documents import typed_arguments
    action_available(context, model, method, declaration, saved)
    inputs = declaration.get('inputs')
    if inputs is None:
        return typed_arguments(method, arguments or {}, skip=1)
    values = {} if arguments is None else arguments
    if not isinstance(values, dict):
        raise ValidationError({'arguments': 'Use an object of action inputs'})
    errors = {name: 'Unknown input' for name in values if name not in inputs}
    cleaned = {}
    policy, tx, user = context._business.policy, context._tx, context.user
    for name, field in inputs.items():
        if CALLER.get() and field.read_only and name in values:
            errors[name] = 'This input is read only'
            continue
        try:
            cleaned[name] = field.clean(values.get(name, MISSING))
            if cleaned[name] is not None and isinstance(field, (Link, Reference)):
                target, record_id = (field.target, cleaned[name]) if isinstance(field, Link) else \
                    (context._business.registry.resolve(cleaned[name][0]), cleaned[name][1])
                try:
                    policy.record(tx, user, target, record_id)
                except AccessError:
                    raise ValueError('Choose a record you can read') from None
        except ValueError as exc:
            errors[name] = str(exc)
    if errors:
        raise ValidationError(errors)
    return cleaned


# What the caller may do now

def loaded_document(business, model, record, loaded, context=None):
    """The saved document tree from the rows a detail already read, or None when it left rows out.

    Over a row limit it is None too, so the guard loads the document itself and reports the limit.
    With a `context` the drafts can be settled (Business.add_virtual_values).
    """
    from .calc import LIMITS
    from .documents import Draft, row_bounds
    if loaded is None or loaded.get('partial'):
        return None
    count = [0]

    def build(definition, values, record_id, parent=None):
        item = Draft(definition, values, context=context, parent=parent, record_id=record_id)
        for child in business.children.values():
            if child.parent is not definition:
                continue
            rows = loaded.get((child, record_id), ())
            count[0] += len(rows)
            if len(rows) > row_bounds(business, child)[2] or count[0] > LIMITS['document_rows']:
                return None
            item._rows[child.name] = []
            for row in rows:
                built = build(child.model, row._values, row.id, item if context is not None else None)
                if built is None:
                    return None
                item._rows[child.name].append(built)
        return item
    return build(model, record._values, record.id)


def availability(business, context, model, record, loaded=None):
    """`_moves`, `_actions` and `_locked` for a detail response, or {} for models without them.

    Guards that read rows use the rows the detail `loaded`, when it read them all. Moves list for roles that can
    read the State, with a reason when blocked; actions list when this role may run them. Reasons over unreadable
    inputs are generic.
    """
    from .documents import load_draft
    guards = business.registry.guards.get(model, {})
    name = model.__state__
    user, policy = context.user, business.policy
    declared = [(action_name, action) for (owner, action_name), action in business.actions.items()
                if owner is model and hasattr(getattr(model, action_name, None), '__action__')]
    guarded_actions = any(action_name in guards for action_name, _ in declared)
    shown_state = name is not None and name in policy.fields(user, model)
    if name is None and not guarded_actions:
        return {}
    # Without a row scope, update permission is the role's; otherwise one statement checks the row.
    updatable = policy.allows(user, model, 'update') and (policy.rule(user, model).scope is None
                                                          or bool(policy.visible(context._tx, user, model, [record.id], 'update')))
    guards_now = Guards(context, model, record._values, lambda: loaded_document(business, model, record, loaded)
                        or load_draft(context, model, record.id, {}, preview=True)[0])

    result = {}
    if shown_state:
        from .statemanager import moves_available
        result.update(moves_available(business, context, model, record, guards_now, updatable))
    actions = []
    for action_name, action in declared:
        if not has_role(user, action.roles) or not policy.allows(user, model, 'update'):
            continue
        reason = None if updatable else 'You cannot change this record'
        if reason is None and action_name in guards:
            reason = blocked_reason(guards_now.result(guards[action_name]), readable(policy, user, guards[action_name]), 'action')
        actions.append({'name': action_name, 'label': action.label, 'allowed': reason is None, **({'reason': reason} if reason else {})})
    result['_actions'] = actions
    return result


def action_schema(business, user, model, name):
    """Additive schema keys of a model @action: roles, inputs, available_when (when readable)."""
    from .ui.metadata import field_schema
    method = getattr(model, name)
    declaration = method.__action__
    guard = business.registry.guards.get(model, {}).get(name)
    result = {'roles': list(declaration['roles']), 'guarded': guard is not None,
              'available_when': guard.ir if guard is not None and readable(business.policy, user, guard) else None}
    inputs = declaration.get('inputs')
    if inputs is None:
        from .documents import argument_schema
        result['arguments'] = argument_schema(method, skip=1)
        result['inputs'] = []
        return result
    from .fields import Boolean, Integer
    result['inputs'] = [field_schema(field) for field in inputs.values()]
    # The scalar form the current UI renders: text for everything except whole numbers and Booleans.
    result['arguments'] = []
    for input_name, field in inputs.items():
        kind = 'bool' if isinstance(field, Boolean) else 'int' if isinstance(field, Integer) and not isinstance(field, Link) else 'str'
        item = {'name': input_name, 'type': kind, 'required': field.required}
        if not field.required and field.default is not MISSING and field.default is not None and not callable(field.default):
            item['default'] = field.serialize(field.validate(field.default))
        result['arguments'].append(item)
    return result

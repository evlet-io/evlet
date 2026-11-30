"""Field definitions, validation, and storage conversion."""

from contextvars import ContextVar
from datetime import date, datetime, timezone
from datetime import time as TimeValue
from decimal import Context, Decimal as DecimalValue, InvalidOperation, localcontext
import json
import re
from urllib.parse import urlsplit

from .identity import RecordId


# Old public names already warned about in this process (renamed_warning).
_WARNED = set()


def renamed_warning(old, new, stacklevel=3):
    """Warn once per process that public name `old` is now `new` (docs/reference/api-stability.md, Renamed in 0.4.x)."""
    if old not in _WARNED:
        _WARNED.add(old)
        import warnings
        warnings.warn(f'{old} was renamed {new}; {old} keeps working until at least 0.5 (docs/reference/api-stability.md)',
                      DeprecationWarning, stacklevel=stacklevel)

MISSING = object()


class Layer:
    """What one database adds to the shared model classes: instance fields ({model: {name: Field}}) and
    options Controls added to choice fields ({field: (option, ...)}) and naming series overridden in Controls
    ({model: NamingRules}). Classes and the registry from app code are never
    changed; each Database holds its own Layer and makes it active while it is in use."""

    def __init__(self, fields=None, choices=None, naming=None):
        from types import MappingProxyType
        self.fields, self.choices, self.naming = dict(fields or {}), dict(choices or {}), dict(naming or {})
        self.declared = {model: MappingProxyType({**model.__app_fields__, **extra}) for model, extra in self.fields.items()}
        self.stored = {model: MappingProxyType({name: field for name, field in declared.items() if field.stored})
                       for model, declared in self.declared.items()}


EMPTY_LAYER = Layer()
# (database, Layer) in use for this request, job or transaction; None outside them.
ACTIVE = ContextVar("evlet_layer", default=None)


def active_layer():
    current = ACTIVE.get()
    return EMPTY_LAYER if current is None else current[1]


class _CurrentUser:
    """`default=CurrentUser` fills a Text field with the signed-in user's username, or an Integer field
    with their account id, when a record is created without a value. Outside a signed-in write (an
    action input, a migration backfill) it is no value."""
    def __call__(self):
        return None

    def __repr__(self):
        return 'CurrentUser'


CurrentUser = _CurrentUser()
MAX_INTEGER = 2**63 - 1
ROUNDING = ("half_up", "half_even")
# Finite-v1 expression options a field may declare, besides compute=.
RULES = ("applies_when", "required_when", "locked_when")


def rounding_mode(value, default):
    """How a finite calculation quantizes a result to this field's scale."""
    if value is None:
        return default
    if value not in ROUNDING:
        raise ValueError("rounding must be 'half_up' or 'half_even'")
    return value


def storage_name(model):
    from .models import storage_name
    return storage_name(model)


def _operand_like(value):
    from .calc import operand_like
    return operand_like(value)


def _expr(op, left, *right):
    from .calc import operand
    return operand(op, left, *right)


_TEMPLATE = re.compile(r'\{\{|\}\}|\{([^{}]*)\}|[{}]')
_REFERENCE = re.compile(r'(parent\.)?[A-Za-z_][A-Za-z0-9_]*')


def help_references(text):
    """The fields a help text names: "per {uom}" -> ('uom',), "in {parent.currency}" -> ('parent.currency',).
    {{ and }} are literal braces. A help text without references is plain text. Raises ValueError on a
    stray brace or a reference that is not a field name (docs/reference/fields.md#reactive-help-text)."""
    found = []
    for match in _TEMPLATE.finditer(text):
        token = match.group(0)
        if token in ('{{', '}}'):
            continue
        name = match.group(1)
        if name is None:
            raise ValueError(f'help_text {text!r} has a stray {token!r}; write {token * 2} for a literal brace')
        if not _REFERENCE.fullmatch(name):
            raise ValueError(f'help_text {text!r}: {{{name}}} must name a field, as {{uom}} or {{parent.currency}}')
        if name not in found:
            found.append(name)
    return tuple(found)


def check_help_references(model, field, fields, parent=None):
    """A help text's references name fields of its model, and parent. ones fields of the record that owns its
    Table (`parent` is that model; None when the model is checked on its own, which leaves parent. ones for the
    Table check). Raises ValueError naming the model, field and missing name."""
    for name in help_references(field.help_text):
        if name.startswith('parent.') and parent is None:
            continue
        owner, key, known = (parent, name[7:], parent.__app_fields__) if name.startswith('parent.') else (model, name, fields)
        if key not in known:
            raise ValueError(f'{model.__name__}.{field.name}: help_text names {{{name}}}, but {owner.__name__} has no field {key!r}'
                             + (' (parent. names a field of the record that owns the Table)' if owner is parent else ''))


# A model script method name: an identifier, not one of the names evlet.Model gives every script.
SCRIPT_METHOD = re.compile(r'[A-Za-z_$][A-Za-z0-9_$]{0,63}')
SCRIPT_RESERVED = frozenset(('constructor', 'model', 'id', 'is_new', 'state', 'field', 'table', 'call', 'move', 'save', 'reload', 'api', 'ui'))
# The fixed looks a field may declare (look="muted"); look=Js("method") chooses one from the record.
LOOKS = ('strong', 'muted', 'success', 'warning', 'danger')


def script_method(value, where):
    """A method name of the model's script (docs/guides/model-scripts.md), checked; raises ValueError naming `where`."""
    if type(value) is not str or not SCRIPT_METHOD.fullmatch(value) or value in SCRIPT_RESERVED:
        raise ValueError(f'{where} names a method of the model script, such as "customer_changed", not {value!r}')
    return value


class Js:
    """A value the model script works out in the browser: tooltip=Js("method") or look=Js("method")."""

    __slots__ = ('method',)

    def __init__(self, method):
        self.method = script_method(method, 'Js')

    def __repr__(self):
        return f'Js({self.method!r})'


def _finite_option(value, name):
    """initial= and rule options take a finite expression or a field, never text or a callable."""
    from .calc import Expr
    if value is None or isinstance(value, (Expr, Field)):
        return value
    raise ValueError(f"{name} takes a finite expression such as F('stage') == 'lost'")


def check_visible_when(visible_when, *, required=False, required_when=None, hidden=False, visible_if=None):
    """visible_when hides a value people may still need to enter, so it cannot be combined with what would ask
    for that value while it is hidden. Use applies_when for a value that is required only when it shows."""
    if visible_when is None:
        return
    if required or required_when is not None:
        raise ValueError("A required field must stay visible, so it cannot have visible_when; use applies_when "
                         "with required_when to hide it and ask for it only while it shows")
    if hidden:
        raise ValueError("A hidden field is never shown; drop visible_when or hidden=True")
    if visible_if is not None:
        raise ValueError("Use visible_when or visible_if, not both")


class Field:
    kind = "field"
    sql_type = "TEXT"

    def __new__(cls, *args, **kwargs):
        # The arguments as written in models.py, so Controls can export a field line with its overrides.
        field = super().__new__(cls)
        field.arguments = (args, dict(kwargs))
        return field

    def __init__(self, *, required=False, default=MISSING, unique=False, index=False, validator=None,
                 label=None, help_text="", tooltip="", placeholder="", suffix="", hidden=False, read_only=False,
                 compute=None, stored=True, query=None, fetch=None, filters=None,
                 visible_if=None, required_if=None, read_only_if=None,
                 initial=None, applies_when=None, required_when=None, locked_when=None, visible_when=None, versioned=True, tracking="value",
                 panel=True, copy=True, column=True, derived=False, on_change=None, look=None, control=None, remember=False):
        if tracking not in ("value", "mask", "exclude"):
            raise ValueError("tracking is value, mask or exclude")
        self.tracking = tracking
        self.required = required
        self.default = default
        if default is CurrentUser and self.kind not in ('text', 'integer'):
            raise ValueError('default=CurrentUser fills Text (the username) or Integer (the account id) fields')
        self.unique = unique
        self.index = index
        self.validator = validator
        self.name = ""
        if label is not None and (not isinstance(label, str) or not label):
            raise ValueError("label must be nonempty text")
        # The model script's hooks on this field ({hook: method}); the browser calls them (docs/guides/model-scripts.md).
        self.hooks = {hook: script_method(value, f'{hook}=') for hook, value in (('on_change', on_change), ('control', control)) if value is not None}
        if isinstance(tooltip, Js):
            self.hooks['tooltip'], tooltip = tooltip.method, ""
        if isinstance(look, Js):
            self.hooks['look'], look = look.method, None
        if look is not None and look not in LOOKS:
            raise ValueError(f"look is one of {', '.join(LOOKS)}, or Js(\"method\")")
        self.look = look
        if not isinstance(help_text, str) or not isinstance(tooltip, str) or not isinstance(placeholder, str) or not isinstance(suffix, str) or len(suffix) > 20:
            raise ValueError("Field help, tooltip, placeholder and suffix must be text; a suffix has at most 20 characters")
        if type(hidden) is not bool or type(read_only) is not bool:
            raise ValueError("hidden and read_only must be booleans")
        # help_text shows under the input; tooltip behind a ? icon at its right end. {field} and {parent.field}
        # in help_text are filled in the browser from the record's values (checked again when the model is built).
        help_references(help_text)
        self.label, self.help_text, self.tooltip, self.placeholder, self.suffix = label, help_text, tooltip, placeholder, suffix
        self.hidden, self.read_only = hidden, read_only
        # Whether the field shows when a list opens the record in its side panel. Display only: the full page
        # and every permission check ignore it.
        if type(panel) is not bool:
            raise ValueError("panel must be True or False")
        self.panel = panel
        # Whether the browser's Duplicate copies this value into the new record. Display only: a create
        # validates whatever it is sent, and permissions never read it.
        if type(copy) is not bool:
            raise ValueError("copy must be True or False")
        self.copy = copy
        # Whether the field is one of the default columns of a list and of a Table's grid. Display only: the
        # value still travels with each record (a currency source, say), and people can still pick it in Columns.
        if type(column) is not bool:
            raise ValueError("column must be True or False")
        self.column = column
        # Set by the document's derive() on every write and preview (docs/guides/derived-values.md).
        if type(derived) is not bool:
            raise ValueError("derived must be True or False")
        self.derived = derived
        self.compute, self.stored, self.query, self.fetch = compute, stored, query, fetch
        # A dict is one group of conditions that must all hold; a list of dicts holds when any group does.
        # filter_groups is always the tuple of groups (empty without filters).
        if isinstance(filters, (list, tuple)):
            if not filters or not all(isinstance(group, dict) and group for group in filters):
                raise ValueError('Link filters are a dict, or a list of non-empty dicts (any one of them may match)')
            self.filters = [dict(group) for group in filters]
            self.filter_groups = tuple(self.filters)
        else:
            self.filters = dict(filters or {})
            self.filter_groups = (self.filters,) if self.filters else ()
        self.visible_if, self.required_if, self.read_only_if = visible_if, required_if, read_only_if
        if type(stored) is not bool or (not stored and (index or unique)):
            raise ValueError('Virtual fields cannot have database indexes')
        if compute is not None and query is not None:
            raise ValueError('Choose compute or query for a field')
        if fetch is not None and (not isinstance(fetch, str) or len(fetch.split('.')) != 2 or compute is not None or query is not None):
            raise ValueError('Fetch uses link_field.target_field and cannot also compute/query')
        if query is not None and (not callable(query) or not hasattr(query, '__depends__') or stored):
            raise ValueError('Queries require @depends and stored=False')
        self.initial, self.applies_when = _finite_option(initial, "initial"), _finite_option(applies_when, "applies_when")
        self.required_when = _finite_option(required_when, "required_when")
        self.locked_when = _finite_option(locked_when, "locked_when")
        self.visible_when = _finite_option(visible_when, "visible_when")
        check_visible_when(visible_when, required=required, required_when=required_when, hidden=hidden, visible_if=visible_if)
        if initial is not None and (compute is not None or query is not None or fetch is not None or default is not MISSING):
            raise ValueError("initial= suggests a value; it cannot be combined with compute, default, fetch or query")
        if (compute is not None or query is not None) and any(getattr(self, key) is not None for key in RULES):
            raise ValueError("Calculated fields are read only; applies_when, required_when and locked_when apply to editable fields")
        if applies_when is not None and required:
            raise ValueError("A field that may not apply cannot be required; use required_when instead")
        if required_when is not None and required_if is not None or locked_when is not None and read_only_if is not None:
            raise ValueError("Use required_when or required_if, and locked_when or read_only_if, not both")
        if type(versioned) is not bool:
            raise ValueError("versioned must be a boolean")
        if not versioned and (compute is not None or query is not None):
            raise ValueError("Calculated fields are read only; versioned=False applies to editable fields")
        # versioned=False: where the document is in its process, not what it says. Editable in a locked
        # state, outside releases and their hash, and kept by a restore.
        self.versioned = versioned
        if compute is not None or query is not None:
            self.read_only = True
        # remember=True: a new record's form suggests the value this person last saved in the field (docs/concepts/models.md).
        if type(remember) is not bool:
            raise ValueError("remember must be True or False")
        if remember and (compute is not None or query is not None or fetch is not None or not stored or read_only
                         or self.kind in ('sequence', 'state', 'image', 'reference')):
            raise ValueError("remember=True suggests a value people enter: a stored, editable field that is not calculated, "
                             "fetched, a Sequence, a State, an Image or an AnyLink")
        self.remember = remember

    def __set_name__(self, owner, name):
        if self.name and self.name != name:
            raise ValueError("Create a separate Field instance for each field name")
        self.name = name

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        return instance._values.get(self.name)

    def __set__(self, instance, value):
        raise AttributeError("Records are snapshots; use Database.update() to save changes")

    # Finite calculations: descriptors build expressions. Field-to-field equality stays
    # identity-based so fields remain safe dictionary keys; compare two fields with F("a") == F("b").
    __hash__ = object.__hash__

    def __eq__(self, other):
        # Fields and MISSING compare by identity (dictionary and list safety). Comparing with any
        # other value, including None, builds an expression so formulas never miscompile silently;
        # plain code should use `field is None`.
        if not isinstance(other, Field) and other is not MISSING and not _operand_like(other): return NotImplemented
        return self is other if isinstance(other, Field) or other is MISSING else _expr('eq', self, other)

    def __ne__(self, other):
        if not isinstance(other, Field) and other is not MISSING and not _operand_like(other): return NotImplemented
        return self is not other if isinstance(other, Field) or other is MISSING else _expr('ne', self, other)

    def __add__(self, other): return _expr('add', self, other)
    def __radd__(self, other): return _expr('add', other, self)
    def __sub__(self, other): return _expr('sub', self, other)
    def __rsub__(self, other): return _expr('sub', other, self)
    def __mul__(self, other): return _expr('mul', self, other)
    def __rmul__(self, other): return _expr('mul', other, self)
    def __truediv__(self, other): return _expr('div', self, other)
    def __rtruediv__(self, other): return _expr('div', other, self)
    def __neg__(self): return _expr('neg', self)
    def __lt__(self, other): return _expr('lt', self, other)
    def __le__(self, other): return _expr('lte', self, other)
    def __gt__(self, other): return _expr('gt', self, other)
    def __ge__(self, other): return _expr('gte', self, other)
    def __and__(self, other): return _expr('and', self, other)
    def __rand__(self, other): return _expr('and', other, self)
    def __or__(self, other): return _expr('or', self, other)
    def __ror__(self, other): return _expr('or', other, self)
    def __invert__(self): return _expr('not', self)

    def isin(self, *choices):
        """A finite expression: true when this field equals one of the choices."""
        from .calc import isin
        return isin(self, *choices)

    def clean(self, value):
        if value is MISSING:
            value = self.default() if callable(self.default) else self.default
        if value is MISSING or value is None:
            if self.required:
                raise ValueError("This field is required")
            return None
        value = self.validate(value)
        if self.validator is not None:
            self.validator(value)
        return value

    def validate(self, value):
        return value

    def to_storage(self, value):
        return value

    def from_storage(self, value):
        return value

    def serialize(self, value):
        return value

    # A field normally occupies one column named after it; Reference uses two.
    def columns(self, name):
        return ((name, self.sql_type),)

    def to_columns(self, value):
        return (self.to_storage(value),)

    def from_columns(self, row, name):
        return self.from_storage(row[name])

    def metadata(self):
        return {"name": self.name, "type": self.kind, "required": self.required,
                "unique": self.unique, "index": self.index}


class Text(Field):
    kind = "text"

    def __init__(self, *, max_length=255, **kwargs):
        super().__init__(**kwargs)
        if type(max_length) is not int or max_length < 1:
            raise ValueError("max_length must be a positive integer")
        self.max_length = max_length

    def validate(self, value):
        if not isinstance(value, str):
            raise ValueError("Expected text")
        try:
            value.encode("utf-8")
        except UnicodeError as exc:
            raise ValueError("Expected valid Unicode text") from exc
        if "\x00" in value:
            raise ValueError("Text must not contain NUL characters")
        if self.required and not value.strip():
            raise ValueError("This field must not be blank")
        if len(value) > self.max_length:
            raise ValueError(f"Use at most {self.max_length} characters")
        return value

    def from_storage(self, value):
        if value is not None and type(value) is not str:
            raise ValueError("Stored text has the wrong type")
        return value

    def metadata(self):
        return {**super().metadata(), "max_length": self.max_length}


class Integer(Field):
    kind = "integer"
    sql_type = "INTEGER"
    default_rounding = "half_up"

    def __init__(self, *, minimum=None, maximum=None, rounding=None, grouping=True, **kwargs):
        super().__init__(**kwargs)
        self.rounding = rounding_mode(rounding, self.default_rounding)
        # grouping=False shows the number without thousands separators, such as a year (2023, not 2,023).
        # Display only: it never changes storage or migrations.
        if type(grouping) is not bool:
            raise ValueError("Integer grouping must be True or False")
        self.grouping = grouping
        for bound in (minimum, maximum):
            if bound is not None and type(bound) is not int:
                raise ValueError("Integer bounds must be integers")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ValueError("minimum exceeds maximum")
        self.minimum = minimum
        self.maximum = maximum

    def validate(self, value):
        if type(value) is not int and not isinstance(value, RecordId):
            raise ValueError("Expected an integer")
        if not -MAX_INTEGER - 1 <= value <= MAX_INTEGER:
            raise ValueError("Integer is outside SQLite's supported range")
        if self.minimum is not None and value < self.minimum:
            raise ValueError(f"Must be at least {self.minimum}")
        if self.maximum is not None and value > self.maximum:
            raise ValueError(f"Must be at most {self.maximum}")
        return value

    def from_storage(self, value):
        if value is not None and type(value) is not int:
            raise ValueError("Stored integer has the wrong type")
        return value

    def metadata(self):
        return {**super().metadata(), "minimum": self.minimum, "maximum": self.maximum}


class Decimal(Field):
    """Exact fixed-scale decimal stored as signed 64-bit scaled integer."""

    kind = "decimal"
    sql_type = "INTEGER"
    default_rounding = "half_even"

    def __init__(self, *, scale=4, minimum=None, maximum=None, rounding=None, display_scale=None, **kwargs):
        super().__init__(**kwargs)
        self.rounding = rounding_mode(rounding, self.default_rounding)
        from .calc import Expr
        if scale is None and (self.stored or not isinstance(self.compute, Expr)):
            raise ValueError("scale=None is only for virtual finite calculations: stored=False with compute=")
        if scale is not None and (type(scale) is not int or not 0 <= scale <= 9):
            raise ValueError("scale must be an integer between 0 and 9")
        self.scale = scale
        # Display only: shown with at most this many decimal places and no trailing zeros (0.000000 as 0, 1.500000 as
        # 1.5); stored and validated at `scale`. Not on Currency, whose places come from its currency.
        if display_scale is not None and (type(display_scale) is not int or not 0 <= display_scale <= (9 if scale is None else scale)
                                          or self.kind == 'currency'):
            raise ValueError("display_scale is a whole number from 0 to the field's scale, on a Decimal or Percent")
        self.display_scale = display_scale
        self.minimum = DecimalValue(str(minimum)) if minimum is not None else None
        self.maximum = DecimalValue(str(maximum)) if maximum is not None else None
        if any(bound is not None and not bound.is_finite() for bound in (self.minimum, self.maximum)):
            raise ValueError("Decimal bounds must be finite")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("minimum exceeds maximum")

    def validate(self, value):
        if isinstance(value, bool) or not isinstance(value, (str, int, DecimalValue)):
            raise ValueError("Use a decimal string, e.g. '12.50'")
        # The grammar of evlet.calc.NUMBER and the browser: no underscores, exponents, spaces or non-ASCII digits.
        if isinstance(value, str) and not DECIMAL_TEXT.fullmatch(value):
            raise ValueError("Use a decimal string, e.g. '12.50'")
        try:
            with localcontext(Context(prec=40)) as context:
                context.prec = 40
                amount = DecimalValue(value)
                if self.scale is None:
                    if not amount.is_finite():
                        raise ValueError("Decimal is outside the supported range")
                    return amount
                if not amount.is_finite() or amount.copy_abs() > DecimalValue(MAX_INTEGER).scaleb(-self.scale):
                    raise ValueError("Decimal is outside the supported range")
                rounded = amount.quantize(DecimalValue(1).scaleb(-self.scale))
                if rounded != amount:
                    raise ValueError(f"Use at most {self.scale} decimal places")
        except InvalidOperation as exc:
            raise ValueError("Expected a valid decimal amount") from exc
        if self.minimum is not None and amount < self.minimum:
            raise ValueError(f"Must be at least {self.minimum}")
        if self.maximum is not None and amount > self.maximum:
            raise ValueError(f"Must be at most {self.maximum}")
        return rounded

    def to_storage(self, value):
        with localcontext(Context(prec=40)) as context:
            context.prec = 40
            return None if value is None else int(value.scaleb(self.scale))

    def from_storage(self, value):
        if value is not None and type(value) is not int:
            raise ValueError("Stored decimal has the wrong type")
        with localcontext(Context(prec=40)) as context:
            context.prec = 40
            return None if value is None else DecimalValue(value).scaleb(-self.scale)

    def serialize(self, value):
        if value is not None and self.scale is None:
            from .calc import parse, text
            return text(parse(value))
        return None if value is None else format(value, f".{self.scale}f")

    def metadata(self):
        return {**super().metadata(), "scale": self.scale,
                "minimum": None if self.minimum is None else str(self.minimum),
                "maximum": None if self.maximum is None else str(self.maximum)}


def _tidy(value):
    """A Currency amount with its trailing zeros dropped down to 2 places: Decimal("12.500000") is Decimal("12.50")."""
    if value is None:
        return None
    exponent = value.normalize().as_tuple().exponent
    places = max(2, -exponent if isinstance(exponent, int) else 0)
    return value.quantize(DecimalValue(1).scaleb(-places))


# Decimal text a write accepts: the same grammar as evlet.calc.NUMBER (ASCII digits only).
DECIMAL_TEXT = re.compile(r'-?(0|[1-9][0-9]*)(\.[0-9]+)?', re.ASCII)

CURRENCY_SOURCE = re.compile(r"[A-Z]{3}|[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)?|settings\.[a-z][a-z0-9_]{0,62}\.[a-z][a-z0-9_]{0,40}")


class Currency(Decimal):
    """An exact amount of money. Stored at a fixed 6 decimal places (MONEY_SCALE) whatever its currency; each
    write is checked against the decimals of the currency it resolves to (evlet.currencies), and calculations
    round to them. `scale` is the storage scale, not the number of decimals shown."""
    kind = "currency"
    default_rounding = "half_up"

    def __init__(self, *, currency=None, **kwargs):
        from .currencies import MONEY_SCALE
        super().__init__(scale=MONEY_SCALE, **kwargs)
        # Display metadata only, never a conversion. Where the code comes from:
        #   "AED"                            an ISO 4217 code
        #   "currency"                       a Text or Select field on the same record
        #   "company.company_currency"       a Text or Select field of the record a Link points at
        #   "settings.billing.currency"      an app setting ("For everyone"), read when the UI loads
        if currency is not None and (not isinstance(currency, str) or not CURRENCY_SOURCE.fullmatch(currency)):
            raise ValueError("currency takes an ISO 4217 code such as 'AED', a field name, link.field "
                             "or settings.app.key")
        self.currency = currency

    def validate(self, value):
        return _tidy(super().validate(value))

    def from_storage(self, value):
        return _tidy(super().from_storage(value))

    def serialize(self, value):
        # At least 2 places, more only when the amount carries them: "12.50", "1.250" stays "1.25", "0.12345".
        # Amounts typed before amounts were stored at 6 places read and travel exactly as they did.
        return None if value is None else format(_tidy(value), "f")

    def currency_source(self):
        """The currency source as the UI schema sends it: {'code'}, {'field'}, {'link', 'field'} or {'setting'}."""
        code = self.currency
        if code is None:
            return None
        if re.fullmatch("[A-Z]{3}", code):
            return {"code": code}
        if code.startswith("settings.") and code.count(".") == 2:
            _, app, key = code.split(".")
            return {"setting": {"app": app, "key": key}}
        if "." in code:
            link, field = code.split(".")
            return {"link": link, "field": field}
        return {"field": code}


class Percent(Decimal):
    """A percentage with two decimal places, 0 to 100 unless other bounds are given."""
    kind = "percent"

    def __init__(self, *, minimum="0", maximum="100", **kwargs):
        super().__init__(scale=2, minimum=minimum, maximum=maximum, **kwargs)


class Boolean(Field):
    kind = "boolean"
    sql_type = "INTEGER"

    def validate(self, value):
        if type(value) is not bool:
            raise ValueError("Expected true or false")
        return value

    def to_storage(self, value):
        return None if value is None else int(value)

    def from_storage(self, value):
        if value is None:
            return None
        if type(value) is not int or value not in (0, 1):
            raise ValueError("Stored boolean must be 0 or 1")
        return bool(value)


class Date(Field):
    kind = "date"

    def validate(self, value):
        if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            try:
                value = date.fromisoformat(value)
            except ValueError:
                pass
        if type(value) is not date:
            raise ValueError("Expected a date in YYYY-MM-DD format")
        return value

    def to_storage(self, value):
        return None if value is None else value.isoformat()

    serialize = to_storage

    def from_storage(self, value):
        return None if value is None else self.validate(value)


class DateTime(Field):
    kind = "datetime"

    def validate(self, value):
        # Python 3.15 accepts an hour of 24 (end of day) and 3.12 does not; refuse it everywhere.
        if isinstance(value, str) and not re.search(r"[T ]24", value):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                pass
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Expected an ISO datetime with a timezone")
        try:
            return value.astimezone(timezone.utc)
        except (OverflowError, ValueError) as exc:
            raise ValueError("Datetime is outside the supported UTC range") from exc

    def to_storage(self, value):
        return None if value is None else value.isoformat(timespec="microseconds").replace("+00:00", "Z")

    serialize = to_storage

    def from_storage(self, value):
        return None if value is None else self.validate(value)


# Colours a status badge may take (Select colors=), the tints of Evlet's UI.
COLORS = ("blue", "green", "amber", "rose", "violet", "teal", "slate")


class Select(Text):
    """One of fixed choices. `colors` maps choices to badge colours (COLORS) for status badges;
    choices it leaves out take the UI's usual tint."""
    kind = "select"

    def __init__(self, choices, *, colors=None, **kwargs):
        if not isinstance(choices, (list, tuple)) or not choices or any(not isinstance(x, str) or not x for x in choices):
            raise ValueError("choices must be a nonempty list of strings")
        if len(set(choices)) != len(choices):
            raise ValueError("choices must be distinct")
        super().__init__(**kwargs)
        self.choices = tuple(choices)
        for choice in choices:
            Text.validate(self, choice)
        if colors is not None:
            if not isinstance(colors, dict) or set(colors) - set(self.choices):
                raise ValueError("Select colors maps some of its choices to colours")
            if any(color not in COLORS for color in colors.values()):
                raise ValueError("Select colors are " + ", ".join(COLORS))
        self.colors = dict(colors) if colors else None

    def validate(self, value):
        value = super().validate(value)
        added = active_layer().choices.get(self, ())
        if value not in self.choices and value not in added:
            raise ValueError("Choose one of: " + ", ".join((*self.choices, *added)))
        return value

    def metadata(self):
        return {**super().metadata(), "choices": list(self.choices), **({"colors": dict(self.colors)} if self.colors else {})}


class Email(Text):
    kind = "email"

    def __init__(self, **kwargs):
        super().__init__(max_length=254, **kwargs)

    def validate(self, value):
        value = super().validate(value)
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Expected an email address")
        return value


class URL(Text):
    kind = "url"

    def __init__(self, **kwargs):
        super().__init__(max_length=2048, **kwargs)

    def validate(self, value):
        value = super().validate(value)
        try:
            parsed = urlsplit(value)
            valid = parsed.scheme in ("http", "https") and parsed.hostname and not re.search(r"\s", value)
            parsed.port
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Expected an absolute http or https URL")
        return value


class LongText(Text):
    kind = "longtext"

    def __init__(self, *, max_length=65535, **kwargs):
        super().__init__(max_length=max_length, **kwargs)


class Link(Integer):
    """A foreign key to another model's id. The value is a RecordId: an int in Python and SQL,
    the 13-character text id in JSON (evlet/identity.py). Writes accept either form."""
    kind = "link"

    def __init__(self, target, *, option=None, **kwargs):
        super().__init__(minimum=1, **kwargs)
        self.target = target
        # What each choice shows in the dropdown (title and subtext); without it, the target's Meta.option.
        from .declarations import Option
        if option is not None and not isinstance(option, Option):
            raise ValueError('option= takes an Option(title=, subtext=, hook=)')
        self.option = option

    @property
    def ledger_target(self):
        """Whether the target is a ledger model, whose rows have plain integer ids (evlet/ledger.py)."""
        return getattr(self.target, '__ledger__', False) is True

    def validate(self, value):
        if self.ledger_target:
            if type(value) is not int or not 1 <= value <= MAX_INTEGER:
                raise ValueError("Use the integer id of a row")
            return value
        try:
            return RecordId(value)
        except ValueError:
            raise ValueError("Use a record id") from None

    def from_storage(self, value):
        if value is None:
            return None
        value = super().from_storage(value)
        return value if self.ledger_target else RecordId(value)

    def serialize(self, value):
        # A RecordId: JSON responses write its text form (identity.jsonable). A ledger row id stays an int.
        if value is None:
            return None
        return int(value) if self.ledger_target else RecordId(value)

    def metadata(self):
        target = self.target if isinstance(self.target, str) else storage_name(self.target)
        return {**super().metadata(), "target": target}


class Phone(Text):
    """Digits, spaces, +, - and parentheses; a number starting with + is stored in E.164 form."""
    kind = "phone"

    def __init__(self, *, max_length=32, **kwargs):
        super().__init__(max_length=max_length, **kwargs)

    def validate(self, value):
        value = super().validate(value).strip()
        if not re.fullmatch(r"\+?[0-9 ()-]+", value) or "+" in value[1:]:
            raise ValueError("Use digits, spaces, +, - and parentheses only")
        digits = re.sub(r"[^0-9]", "", value)
        if not 3 <= len(digits) <= 15:
            raise ValueError("A phone number has 3 to 15 digits")
        return "+" + digits if value.startswith("+") else value


class Time(Field):
    """A time of day, HH:MM:SS, without a timezone."""
    kind = "time"

    def validate(self, value):
        if isinstance(value, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-9]{2}(:[0-9]{2})?", value):
            # The hour is limited here because Python 3.15 accepts 24:00 and 3.12 does not.
            try:
                value = TimeValue.fromisoformat(value)
            except ValueError:
                pass
        if type(value) is not TimeValue or value.tzinfo is not None:
            raise ValueError("Expected a time in HH:MM:SS format without a timezone")
        if value.microsecond:
            raise ValueError("Use whole seconds")
        return value

    def to_storage(self, value):
        return None if value is None else value.isoformat(timespec="seconds")

    serialize = to_storage

    def from_storage(self, value):
        return None if value is None else self.validate(value)


DURATION = re.compile(r"P(?:([0-9]{1,9})D)?(?:T(?:([0-9]{1,9})H)?(?:([0-9]{1,9})M)?(?:([0-9]{1,9})S)?)?")


def duration_seconds(value):
    """Whole seconds from an ISO 8601 duration such as PT1H30M or P2DT4H, or None."""
    match = DURATION.fullmatch(value) if isinstance(value, str) else None
    if match is None or not any(match.groups()) or value.endswith("T"):
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def duration_text(seconds):
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, seconds = divmod(rest, 60)
    clock = "".join(f"{amount}{unit}" for amount, unit in ((hours, "H"), (minutes, "M"), (seconds, "S")) if amount)
    return ("P" + (f"{days}D" if days else "") + ("T" + clock if clock else "")) if days or clock else "PT0S"


def size_text(size):
    """A byte limit as people read it: 2 MiB, 512 KiB, 1536 bytes."""
    for unit, scale in (("MiB", 1024 * 1024), ("KiB", 1024)):
        if size % scale == 0:
            return f"{size // scale} {unit}"
    return "1 byte" if size == 1 else f"{size} bytes"


class Duration(Integer):
    """Whole seconds stored as an integer; serialized as ISO 8601 (PT1H30M). Accepts that format or seconds."""
    kind = "duration"

    def __init__(self, *, minimum=0, **kwargs):
        super().__init__(minimum=minimum, **kwargs)

    def validate(self, value):
        if isinstance(value, str):
            seconds = duration_seconds(value)
            if seconds is None:
                raise ValueError("Use an ISO 8601 duration such as PT1H30M, or whole seconds")
            value = seconds
        return super().validate(value)

    def serialize(self, value):
        return None if value is None else duration_text(value) if value >= 0 else "-" + duration_text(-value)


TAG_LIMIT, TAG_LENGTH = 20, 40


class Tags(Field):
    """Up to 20 distinct short labels stored as a JSON array; the contains filter matches one tag.

    A text value is split on commas, so a plain text input can edit the list.
    """
    kind = "tags"

    def validate(self, value):
        if isinstance(value, str):
            value = [part for part in value.split(",") if part.strip()]
        if not isinstance(value, (list, tuple)):
            raise ValueError("Expected a list of tags")
        if len(value) > TAG_LIMIT:
            raise ValueError(f"Use at most {TAG_LIMIT} tags")
        tags, seen = [], set()
        for tag in value:
            tag = Tags.tag(tag)
            if tag.casefold() in seen:
                raise ValueError(f"Remove the repeated tag {tag}")
            seen.add(tag.casefold())
            tags.append(tag)
        if self.required and not tags:
            raise ValueError("This field is required")
        return tuple(tags)

    @staticmethod
    def tag(value):
        if not isinstance(value, str):
            raise ValueError("Each tag must be text")
        value = value.strip()
        # Quotes, backslashes, commas and control characters are refused so a stored array can be matched exactly.
        if not value or len(value) > TAG_LENGTH or re.search(r'["\\,\x00-\x1f\x7f]', value):
            raise ValueError(f"Each tag has 1 to {TAG_LENGTH} characters and no quotes, backslashes or commas")
        return value

    @staticmethod
    def encode(tag):
        return json.dumps(tag, ensure_ascii=False)

    def to_storage(self, value):
        return None if value is None else "[" + ",".join(Tags.encode(tag) for tag in value) + "]"

    def from_storage(self, value):
        if value is None:
            return None
        if type(value) is not str:
            raise ValueError("Stored tags have the wrong type")
        try:
            tags = json.loads(value)
        except ValueError as exc:
            raise ValueError("Stored tags are not a JSON array") from exc
        return tuple(tags) if isinstance(tags, list) and all(isinstance(tag, str) for tag in tags) else self.validate(tags)

    def serialize(self, value):
        return None if value is None else list(value)


class MultiSelect(Tags):
    """Some of a fixed list of choices, stored as a JSON array in the order of the choices.

    The contains filter matches one choice, as it does for Tags.
    """
    kind = "multiselect"

    def __init__(self, choices, **kwargs):
        if not isinstance(choices, (list, tuple)) or not choices or len(set(choices)) != len(choices):
            raise ValueError("choices must be a nonempty list of distinct strings")
        for choice in choices:
            Tags.tag(choice)
        if len(choices) > TAG_LIMIT:
            raise ValueError(f"Use at most {TAG_LIMIT} choices")
        super().__init__(**kwargs)
        self.choices = tuple(choices)

    def validate(self, value):
        chosen = super().validate(value)
        unknown = [item for item in chosen if item not in self.choices]
        if unknown:
            raise ValueError("Choose from: " + ", ".join(self.choices))
        return tuple(choice for choice in self.choices if choice in chosen)

    def metadata(self):
        return {**super().metadata(), "choices": list(self.choices)}


class AnyLink(Field):
    """A link to a record of any registered model, stored as <name>_model and <name>_id; no SQL foreign key.
    Named Reference before 0.4.x; that name still works and warns (docs/reference/api-stability.md).

    The value is {"model": "<storage name>", "id": "<text id>"}. Writes check that the record exists.
    index=True creates one index over both columns, (<name>_model, <name>_id).
    """
    kind = "reference"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if self.unique:
            raise ValueError("AnyLink fields cannot be unique")

    def validate(self, value):
        if isinstance(value, (list, tuple)) and len(value) == 2:
            value = {"model": value[0], "id": value[1]}
        if not isinstance(value, dict) or set(value) != {"model", "id"}:
            raise ValueError('Expected {"model": "<name>", "id": <id>}')
        model, record_id = value["model"], value["id"]
        if not isinstance(model, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", model):
            raise ValueError("Use a registered model name")
        try:
            return (model, RecordId(record_id))
        except ValueError:
            raise ValueError("Use a record id") from None

    def columns(self, name):
        return ((name + "_model", "TEXT"), (name + "_id", "INTEGER"))

    def to_columns(self, value):
        return (None, None) if value is None else value

    def from_columns(self, row, name):
        model, record_id = row[name + "_model"], row[name + "_id"]
        if model is None and record_id is None:
            return None
        if type(model) is not str or type(record_id) is not int:
            raise ValueError("Stored reference has the wrong type")
        return (model, RecordId(record_id))

    def to_storage(self, value):
        raise ValueError("Reference fields use two columns")

    def serialize(self, value):
        return None if value is None else {"model": value[0], "id": RecordId(value[1])}


# The framework's own modules still import the old name from here; apps get evlet.AnyLink.
Reference = AnyLink


class RichText(LongText):
    """Formatted text, stored as the canonical HTML the server's sanitiser writes (evlet/richtext.py)
    in <name> and its plain-text extract in <name>_text, for search, filters and list cells.

    max_length limits the plain text; the HTML may be ten times as long (at least 4,096 characters).
    Every write is sanitised here, whatever route it came through: the browser is never trusted.
    """
    kind = "richtext"

    def __init__(self, *, max_length=20000, **kwargs):
        super().__init__(max_length=max_length, **kwargs)
        if self.unique or self.index:
            raise ValueError("RichText fields cannot be unique or indexed")

    @property
    def html_limit(self):
        return max(4096, self.max_length * 10)

    def clean(self, value):
        if value is MISSING:
            value = self.default() if callable(self.default) else self.default
        value = None if value is MISSING or value is None else self.validate(value)
        if value is None:
            if self.required:
                raise ValueError("This field is required")
            return None
        if self.validator is not None:
            self.validator(value)
        return value

    def validate(self, value):
        from .richtext import sanitise
        if not isinstance(value, str):
            raise ValueError("Expected HTML text")
        try:
            value.encode("utf-8")
        except UnicodeError as exc:
            raise ValueError("Expected valid Unicode text") from exc
        # Refuse oversized input before parsing it.
        if len(value) > self.html_limit * 4:
            raise ValueError(f"Use at most {self.max_length} characters")
        markup, text = sanitise(value)
        if not markup:
            return None
        if len(text) > self.max_length:
            raise ValueError(f"Use at most {self.max_length} characters")
        if len(markup) > self.html_limit:
            raise ValueError("This text has too much formatting to save. Remove some formatting and try again.")
        return markup

    def columns(self, name):
        return ((name, "TEXT"), (name + "_text", "TEXT"))

    def to_columns(self, value):
        from .richtext import plain_text
        return (None, None) if value is None else (value, plain_text(value))

    def from_columns(self, row, name):
        return self.from_storage(row[name])


class Image(Field):
    """One image per record, such as a photo or logo: a private image attachment of the record
    (evlet/images.py), stored here as that attachment's id. PNG, JPEG, GIF and WebP only, decided by the
    bytes; SVG is refused. JSON carries the id as text; the browser loads the image through the record's
    permission-checked attachment route.

    Duplicate never copies it (copy=False): an image belongs to one record."""
    kind = "image"
    sql_type = "INTEGER"

    def __init__(self, **kwargs):
        if kwargs.get("copy", False) is not False:
            raise ValueError("Image fields are not copied by Duplicate; an image belongs to one record")
        if kwargs.get("unique") or kwargs.get("index"):
            raise ValueError("Image fields cannot be unique or indexed")
        if kwargs.get("default", MISSING) is not MISSING or kwargs.get("compute") is not None or kwargs.get("query") is not None or kwargs.get("fetch") is not None:
            raise ValueError("An Image field holds an uploaded image; it has no default, compute, query or fetch")
        super().__init__(**{**kwargs, "copy": False})

    def validate(self, value):
        if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value):
            value = int(value)
        if type(value) is not int or not 1 <= value <= MAX_INTEGER:
            raise ValueError("Use the id of an uploaded image")
        return value

    def from_storage(self, value):
        return None if value is None else int(value)

    def serialize(self, value):
        return None if value is None else str(value)

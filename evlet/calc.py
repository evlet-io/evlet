"""Conditions on saved records: the `F(...)` expressions of a move's `when=`, an action's `available_when=`, a remark's
`required_when=` and a measure's `where=`.

A condition is compiled once into a typed tree and evaluated with exact numbers. Evaluation is pure: no database,
clock, network or callbacks. Values are calculated in a document's derive(). See docs/reference/conditions.md.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal as PyDecimal
import re

from .identity import RecordId

# collection_rows is the most any owned table may declare (Table max_rows); each plan table carries its own.
LIMITS = {'expression_nodes': 128, 'expression_depth': 32, 'table_depth': 8, 'collection_rows': 1000,
          'document_rows': 5000, 'evaluation_steps': 1000000, 'decimal_text': 128}
MAX_DIGITS, MAX_SCALE, DIVISION_SCALE = 40, 36, 18
SAFE_INTEGER = 2**53 - 1
OPERATIONS = {'add', 'sub', 'mul', 'div', 'neg', 'eq', 'ne', 'lt', 'lte', 'gt', 'gte', 'and', 'or', 'not',
              'coalesce', 'bool_to_decimal', 'days', 'when'}
MAX_HOPS = 3
MIN_DAY, MAX_DAY = 1, 3652059  # 0001-01-01 and 9999-12-31 as proleptic Gregorian ordinals


class CalcError(ValueError):
    """A finite-language failure with a stable code and closed-path or field causes."""
    def __init__(self, code, message, causes=()):
        self.code, self.message, self.causes = code, message, tuple(causes)
        super().__init__(f'{code}: {message}')


class TruthTestError(CalcError, TypeError):
    """Truth-testing an expression; also a TypeError, so sorting fields raises TypeError."""


# Exact numbers: (coefficient, scale) with value coefficient * 10**-scale.

@dataclass(frozen=True)
class Num:
    coef: int
    scale: int

    def __str__(self):
        return text(self)


def normalize(coef, scale):
    if coef == 0:
        return Num(0, 0)
    while scale > 0 and coef % 10 == 0:
        coef //= 10
        scale -= 1
    if scale > MAX_SCALE or len(str(abs(coef))) > MAX_DIGITS:
        raise CalcError('COMPUTE_RANGE_ERROR', 'Calculation exceeds the supported range')
    return Num(coef, scale)


NUMBER = re.compile(r'-?(0|[1-9][0-9]*)(\.[0-9]+)?')


def integer(value):
    """JSON integers as both runtimes see them: safe whole numbers, never Booleans."""
    if type(value) is float and value.is_integer():
        value = int(value)
    return value if type(value) is int and abs(value) <= SAFE_INTEGER else None


def link_id(value):
    """A Link value as a RecordId: an id from storage, its text form, or a whole number. Booleans are not ids."""
    if isinstance(value, RecordId):
        return value
    if isinstance(value, str) and value.isdigit() and len(value) < 13:
        value = int(value)
    # A plain JSON number above 2^53 is not exact in a browser, so neither runtime takes it as an id.
    value = integer(value) if not isinstance(value, str) else value
    try:
        return None if value is None else RecordId(value)
    except ValueError:
        return None


def parse(value):
    """Strict numeric input: decimal strings, safe integers or exact Python decimals."""
    if isinstance(value, Num):
        return value
    if type(value) in (int, float):
        if integer(value) is None:
            raise CalcError('COMPUTE_RANGE_ERROR' if type(value) is int or value.is_integer() else 'COMPUTE_TYPE_ERROR',
                            'Use an exact decimal string or a safe integer')
        return normalize(integer(value), 0)
    if isinstance(value, PyDecimal):
        if not value.is_finite():
            raise CalcError('COMPUTE_TYPE_ERROR', 'Use a finite decimal value')
        sign, digits, exponent = value.as_tuple()
        if exponent > MAX_DIGITS or exponent < -(MAX_SCALE + MAX_DIGITS) or len(digits) > 2 * MAX_DIGITS + MAX_SCALE:
            raise CalcError('COMPUTE_RANGE_ERROR', 'Calculation exceeds the supported range')
        coef = int(''.join(map(str, digits)) or '0') * (-1 if sign else 1)
        return normalize(coef * 10**exponent, 0) if exponent >= 0 else normalize(coef, -exponent)
    if isinstance(value, str) and len(value) <= LIMITS['decimal_text'] and NUMBER.fullmatch(value):
        whole, _, fraction = value.lstrip('-').partition('.')
        coef = int(whole + fraction) * (-1 if value.startswith('-') else 1)
        return normalize(coef, len(fraction))
    raise CalcError('COMPUTE_TYPE_ERROR', 'Use an exact decimal string')


def text(value, scale=None):
    """Canonical decimal text; with a scale, fixed to exactly that many places."""
    coef, current = value.coef, value.scale
    if scale is not None and scale > current:
        coef, current = coef * 10**(scale - current), scale
    digits = str(abs(coef)).rjust(current + 1, '0')
    result = digits[:len(digits) - current] + ('.' + digits[len(digits) - current:] if current else '')
    return ('-' if coef < 0 else '') + result


def aligned(a, b):
    scale = max(a.scale, b.scale)
    return a.coef * 10**(scale - a.scale), b.coef * 10**(scale - b.scale), scale


def compare(a, b):
    x, y, _ = aligned(a, b)
    return (x > y) - (x < y)


def add(a, b):
    x, y, scale = aligned(a, b)
    return normalize(x + y, scale)


def sub(a, b):
    x, y, scale = aligned(a, b)
    return normalize(x - y, scale)


def mul(a, b):
    return normalize(a.coef * b.coef, a.scale + b.scale)


def half_up(numerator, denominator):
    """Nearest integer to numerator/denominator, exact ties away from zero."""
    negative = (numerator < 0) != (denominator < 0)
    quotient, remainder = divmod(abs(numerator), abs(denominator))
    if 2 * remainder >= abs(denominator):
        quotient += 1
    return -quotient if negative else quotient


def div(a, b):
    if b.coef == 0:
        raise CalcError('COMPUTE_DIVISION_BY_ZERO', 'Division by zero')
    power = DIVISION_SCALE + b.scale - a.scale
    numerator, denominator = a.coef * 10**max(power, 0), b.coef * 10**max(-power, 0)
    return normalize(half_up(numerator, denominator), DIVISION_SCALE)


def quantize(value, scale):
    if value.scale <= scale:
        return value
    return normalize(half_up(value.coef, 10**(value.scale - scale)), scale)


def total(values):
    """One exact aggregate: a wide accumulator, bounded only at the final result."""
    if not values:
        return Num(0, 0)
    scale = max(value.scale for value in values)
    return normalize(sum(value.coef * 10**(scale - value.scale) for value in values), scale)


DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')


def day_number(value):
    """An ISO date (YYYY-MM-DD) as its proleptic Gregorian ordinal."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.toordinal()
    if isinstance(value, str) and DATE.fullmatch(value):
        try:
            return date.fromisoformat(value).toordinal()
        except ValueError:
            pass
    raise CalcError('COMPUTE_TYPE_ERROR', 'Use a date in YYYY-MM-DD format')


def day_text(number):
    if not MIN_DAY <= number <= MAX_DAY:
        raise CalcError('COMPUTE_RANGE_ERROR', 'The date is outside 0001-01-01 to 9999-12-31')
    return date.fromordinal(number).isoformat()


def shift(day, count, sign):
    """A date moved by a whole number of days."""
    if count.scale:
        raise CalcError('COMPUTE_TYPE_ERROR', 'days() needs a whole number')
    if abs(count.coef) > MAX_DAY:
        raise CalcError('COMPUTE_RANGE_ERROR', 'The date is outside 0001-01-01 to 9999-12-31')
    return day_text(day_number(day) + sign * count.coef)


def to_decimal(value):
    from decimal import Context
    return PyDecimal(value.coef).scaleb(-value.scale, context=Context(prec=MAX_DIGITS + MAX_SCALE + 2))


# Authoring expressions. They are immutable and only build a closed tree.

class Expr:
    __slots__ = ('op', 'args', 'meta')
    __hash__ = None

    def __init__(self, op, args=(), **meta):
        object.__setattr__(self, 'op', op)
        object.__setattr__(self, 'args', tuple(args))
        object.__setattr__(self, 'meta', meta)

    def __setattr__(self, name, value):
        raise AttributeError('Expressions are immutable')

    def __getattr__(self, name):
        raise CalcError('UNSUPPORTED_EXPRESSION', f'Expressions have no attribute {name!r}; use a named field or relay')

    def __bool__(self):
        raise TruthTestError('EXPRESSION_TRUTH_TEST', 'Calculations cannot use Python if/and/or/not or chained comparisons; use &, |, ~ and safe functions')

    def __repr__(self):
        return f'Expr({self.op!r}, {self.args!r}, {self.meta!r})'

    def __add__(self, other): return Expr('add', (self, lift(other)))
    def __radd__(self, other): return Expr('add', (lift(other), self))
    def __sub__(self, other): return Expr('sub', (self, lift(other)))
    def __rsub__(self, other): return Expr('sub', (lift(other), self))
    def __mul__(self, other): return Expr('mul', (self, lift(other)))
    def __rmul__(self, other): return Expr('mul', (lift(other), self))
    def __truediv__(self, other): return Expr('div', (self, lift(other)))
    def __rtruediv__(self, other): return Expr('div', (lift(other), self))
    def __neg__(self): return Expr('neg', (self,))
    def __eq__(self, other): return Expr('eq', (self, lift(other)))
    def __ne__(self, other): return Expr('ne', (self, lift(other)))
    def __lt__(self, other): return Expr('lt', (self, lift(other)))
    def __le__(self, other): return Expr('lte', (self, lift(other)))
    def __gt__(self, other): return Expr('gt', (self, lift(other)))
    def __ge__(self, other): return Expr('gte', (self, lift(other)))
    def __and__(self, other): return Expr('and', (self, lift(other)))
    def __rand__(self, other): return Expr('and', (lift(other), self))
    def __or__(self, other): return Expr('or', (self, lift(other)))
    def __ror__(self, other): return Expr('or', (lift(other), self))
    def __invert__(self): return Expr('not', (self,))
    def isin(self, *choices): return isin(self, *choices)


def lift(value):
    from .fields import Field
    if isinstance(value, Expr):
        return value
    if isinstance(value, Field):
        return Expr('ref', scope='self', field=value)
    if value is None:
        return Expr('literal', type='null', value=None)
    if type(value) is bool:
        return Expr('literal', type='boolean', value=value)
    if type(value) is int or isinstance(value, (PyDecimal, Num)):
        return Expr('literal', type='decimal', value=text(parse(value)))
    if type(value) is str:
        return Expr('literal', type='text', value=value)
    raise CalcError('UNSUPPORTED_EXPRESSION', f'Unsupported calculation operand {type(value).__name__}; use D("1.5") for decimals')


UNARY = object()


def operand_like(value):
    """Whether a value can be lifted into an expression (fields, expressions, literals)."""
    from .fields import Field
    return value is None or isinstance(value, (Expr, Field, PyDecimal, Num, str)) or type(value) in (bool, int)


def operand(op, left, right=UNARY):
    """Field descriptors build expressions through these operators."""
    return Expr(op, (lift(left),) if right is UNARY else (lift(left), lift(right)))


def D(value):
    """An exact decimal literal, e.g. D("0.05"). It never parses code."""
    if type(value) is bool or isinstance(value, float):
        raise CalcError('UNSUPPORTED_EXPRESSION', 'Use a decimal string or integer, not a float or boolean')
    return Expr('literal', type='decimal', value=text(parse(value)))


def F(name):
    """A local field by name, for forward references, or a dotted path through Link fields."""
    if not isinstance(name, str) or len(name) > 256 or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*', name):
        raise CalcError('UNSUPPORTED_EXPRESSION', 'F() takes one declared field name or a link path such as "customer.credit_days"')
    return Expr('ref', scope='self', name=name)


class _Scope:
    __slots__ = ('_scope',)

    def __init__(self, scope):
        object.__setattr__(self, '_scope', scope)

    def __getattr__(self, name):
        if name.startswith('_') or name in ('constructor', 'prototype'):
            raise CalcError('UNSUPPORTED_EXPRESSION', f'{self._scope}.{name} is not a field reference')
        return Expr('ref', scope=self._scope, name=name)

    def __setattr__(self, name, value):
        raise AttributeError('Row references are read only')

    def __bool__(self):
        raise CalcError('EXPRESSION_TRUTH_TEST', 'Row references cannot be truth-tested')


row = _Scope('row')


def coalesce(value, fallback):
    return Expr('coalesce', (lift(value), lift(fallback)))


def days(count):
    """A whole number of days to add to or subtract from a date."""
    return Expr('days', (lift(count),))


def today():
    """The current date, supplied by the host (the server uses the instance timezone)."""
    return Expr('today')


def month_start():
    """The first day of the current month, for a measure's where= only (docs/guides/measures.md)."""
    return Expr('month_start')


def is_empty(value):
    """True when the value is empty (null). The same formula as `value == None`, without a lint warning."""
    return Expr('eq', (lift(value), lift(None)))


def has_value(value):
    """True when the value is filled in. The same formula as `value != None`."""
    return Expr('ne', (lift(value), lift(None)))


def isin(value, *choices):
    """True when the value equals one of the choices: `isin(F('status'), 'new', 'failed')`.

    It is the same formula as `(F('status') == 'new') | (F('status') == 'failed')`.
    """
    if not choices:
        raise CalcError('UNSUPPORTED_EXPRESSION', 'isin() needs at least one choice')
    subject = lift(value)
    result = Expr('eq', (subject, lift(choices[0])))
    for choice in choices[1:]:
        result = Expr('or', (result, Expr('eq', (subject, lift(choice)))))
    return result


class Selection:
    """Rows of one owned table, filtered by typed predicates combined with AND."""
    def __init__(self, table, where=None):
        self.table, self.predicate = table, where

    def where(self, predicate=None, **equals):
        parts = [] if self.predicate is None else [self.predicate]
        if predicate is not None:
            if isinstance(predicate, str):
                raise CalcError('UNSUPPORTED_EXPRESSION', 'where() takes a typed predicate such as row.amount > 0, not text')
            parts.append(lift(predicate))
        for name, value in sorted(equals.items()):
            parts.append(Expr('eq', (Expr('ref', scope='row', name=name), lift(value))))
        if not parts:
            raise CalcError('UNSUPPORTED_EXPRESSION', 'where() needs a predicate')
        result = parts[0]
        for part in parts[1:]:
            result = Expr('and', (result, part))
        return Selection(self.table, result)

    def _aggregate(self, kind, field):
        if field is not None and (not isinstance(field, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', field)):
            raise CalcError('UNSUPPORTED_EXPRESSION', f'{kind}() takes one direct row field name')
        return Expr('aggregate', kind=kind, table=self.table, field=field, where=self.predicate)

    def sum(self, field): return self._aggregate('sum', field)
    def min(self, field): return self._aggregate('min', field)
    def max(self, field): return self._aggregate('max', field)
    def count(self): return self._aggregate('count', None)


# Compilation

def field_type(field):
    from . import fields
    if isinstance(field, fields.Boolean): return 'boolean'
    if isinstance(field, fields.Link): return 'link'
    if isinstance(field, (fields.Decimal, fields.Integer)): return 'decimal'
    if isinstance(field, fields.DateTime): return 'datetime'
    if isinstance(field, fields.Date): return 'date'
    if isinstance(field, fields.Text): return 'text'
    return field.kind


# Field kinds that conditions cannot read.
OPAQUE = ('tags', 'multiselect', 'reference', 'time', 'richtext', 'image')


@dataclass
class _Context:
    model: object
    children: dict
    row: object = None
    table: str = None
    registry: object = None
    measure: bool = False  # a measure's where=, which alone may read month_start()


def compile_expression(expr, context, target):
    """(tree, type, reads) of one condition, typed against the model."""
    nodes = [0]
    reads = []

    def fail(code, message):
        raise CalcError(code, f'{context.model.__name__}.{target}: {message}')

    def resolve(node, scope):
        name = node.meta.get('name')
        field = node.meta.get('field')
        owner = context.row if scope == 'row' else context.model
        if field is not None:
            name = field.name
            if not any(candidate is field for candidate in owner.__declared_fields__.values()):
                fail('UNSUPPORTED_EXPRESSION', f'{name} belongs to another model; name a field of this one')
        if name in owner.__tables__:
            fail('UNSUPPORTED_EXPRESSION', f'{name} is a table; use {name}.sum(...) or another aggregate')
        if name not in owner.__declared_fields__ or name in getattr(owner, '__internal_fields__', ()):
            fail('UNSUPPORTED_EXPRESSION', f'{scope}.{name} is not a declared field' if scope != 'self' else f'unknown field {name}')
        kind = field_type(owner.__declared_fields__[name])
        if kind in OPAQUE:
            fail('UNSUPPORTED_EXPRESSION', f'{name} is a {kind} field; conditions cannot read it')
        return name, kind

    def link_path(path):
        """A dotted path through Link fields; every step after the first reads a host-supplied lookup."""
        from .fields import Link
        parts = path.split('.')
        if len(parts) - 1 > MAX_HOPS:
            fail('CALCULATION_LIMIT_EXCEEDED', f'{path} follows more than {MAX_HOPS} links')
        first, kind = resolve(Expr('ref', scope='self', name=parts[0]), 'self')
        reads.append(('self', None, first))
        link, steps = context.model.__declared_fields__[first], []
        for index, name in enumerate(parts[1:], 1):
            if kind != 'link':
                fail('COMPUTE_TYPE_ERROR', f'{path}: {parts[index - 1]} is not a Link field')
            target = link.target
            field = target.__declared_fields__.get(name)
            if field is None or name in target.__tables__ or name in getattr(target, '__internal_fields__', ()):
                fail('UNSUPPORTED_EXPRESSION', f'{path}: {target.__name__} has no field {name}')
            if not field.stored or field.query is not None:
                fail('UNSUPPORTED_EXPRESSION', f'{path}: {target.__name__}.{name} is not stored, so it cannot be looked up')
            kind = field_type(field)
            if kind == 'datetime':
                fail('COMPUTE_TYPE_ERROR', f'{path}: {name} is a DateTime; Link paths support Date fields only')
            if kind not in HOP_TYPES:
                fail('UNSUPPORTED_EXPRESSION', f'{path}: {name} is a {kind} field; conditions cannot read it')
            model_name = context.registry.name_for(target)
            steps.append([model_name, name, 'duration' if field.kind == 'duration' else kind])
            reads.append(('lookup', model_name, name))
            link = field if isinstance(field, Link) else None
        return {'$expr': 'hop', 'field': first, 'steps': steps}, kind

    def visit(node, depth, scope):
        nodes[0] += 1
        if nodes[0] > LIMITS['expression_nodes'] or depth > LIMITS['expression_depth']:
            raise CalcError('CALCULATION_LIMIT_EXCEEDED', f'{context.model.__name__}.{target}: expression is too large')
        if not isinstance(node, Expr):
            node = lift(node)
        op = node.op
        if op == 'literal':
            kind, value = node.meta['type'], node.meta['value']
            return {'$expr': 'literal', 'type': kind, 'value': value}, kind
        if op == 'today':
            reads.append(('today', None, None))
            return {'$expr': 'today'}, 'date'
        if op == 'month_start':
            if not context.measure:
                fail('UNSUPPORTED_EXPRESSION', 'month_start() belongs only in a measure where=; use today() and days() here')
            return {'$expr': 'month_start'}, 'date'
        if op == 'ref' and node.meta['scope'] == 'self' and '.' in (node.meta.get('name') or ''):
            return link_path(node.meta['name'])
        if op == 'ref':
            ref_scope = node.meta['scope']
            if ref_scope == 'row' and scope != 'where':
                fail('UNSUPPORTED_EXPRESSION', 'row is only available inside a table filter')
            name, kind = resolve(node, ref_scope)
            if ref_scope == 'row':
                reads.append(('member', context.table, name))
            else:
                reads.append((ref_scope, None, name))
            return {'$expr': 'ref', 'scope': ref_scope, 'field': name}, kind
        if op == 'aggregate':
            if scope == 'where':
                fail('UNSUPPORTED_EXPRESSION', 'aggregates cannot be nested in a filter')
            table = node.meta['table']
            name = next((key for key, value in context.model.__tables__.items() if value is table), None)
            if name is None:
                fail('UNSUPPORTED_EXPRESSION', 'aggregate a table declared on this model')
            child = context.children[name]
            kind, member_field = node.meta['kind'], node.meta['field']
            reads.append(('membership', name, None))
            ir = {'$expr': 'aggregate', 'kind': kind, 'table': name, 'field': member_field, 'where': None}
            if member_field is not None:
                if member_field in child.__tables__ or member_field not in child.__declared_fields__:
                    fail('UNSUPPORTED_EXPRESSION', f'{name} rows have no scalar field {member_field}')
                if field_type(child.__declared_fields__[member_field]) != 'decimal':
                    fail('COMPUTE_TYPE_ERROR', f'{kind}() requires a numeric row field')
                reads.append(('member', name, member_field))
            if node.meta['where'] is not None:
                saved = (context.row, context.table)
                context.row, context.table = child, name
                predicate, predicate_type = visit(node.meta['where'], depth + 1, 'where')
                context.row, context.table = saved
                if predicate_type != 'boolean':
                    fail('COMPUTE_TYPE_ERROR', 'a table filter must be a Boolean predicate')
                ir['where'] = predicate
            return ir, 'decimal'
        if op not in OPERATIONS or op == 'bool_to_decimal':
            fail('UNSUPPORTED_EXPRESSION', f'unknown operation {op!r}')
        args = [visit(arg, depth + 1, scope) for arg in node.args]
        kinds = [kind for _, kind in args]
        error = 'COMPUTE_TYPE_ERROR'

        def numeric(item):
            ir, kind = item
            if kind == 'boolean':
                return {'$expr': 'bool_to_decimal', 'args': [ir]}
            if kind != 'decimal':
                fail(error, f'{op} requires numeric or Boolean operands, not {kind}')
            return ir
        if 'days' in kinds and op not in ('add', 'sub'):
            fail(error, 'days() can only be added to or subtracted from a date')
        if op == 'days':
            if kinds[0] != 'decimal':
                fail(error, f'days() needs a number, not {kinds[0]}')
            return args[0][0], 'days'
        if op in ('add', 'sub') and ('date' in kinds or 'days' in kinds):
            if kinds == ['date', 'days']:
                return {'$expr': 'date_' + op, 'args': [args[0][0], args[1][0]]}, 'date'
            if op == 'add' and kinds == ['days', 'date']:
                return {'$expr': 'date_add', 'args': [args[1][0], args[0][0]]}, 'date'
            if op == 'sub' and kinds == ['date', 'date']:
                return {'$expr': 'date_diff', 'args': [args[0][0], args[1][0]]}, 'decimal'
            fail(error, f'cannot {op} {kinds[0]} and {kinds[1]}; use date + days(n), date - days(n) or date - date')
        if op in ('add', 'sub', 'mul', 'div', 'neg'):
            return {'$expr': op, 'args': [numeric(item) for item in args]}, 'decimal'
        if op in ('eq', 'ne'):
            if 'null' not in kinds and kinds[0] != kinds[1]:
                fail(error, f'cannot compare {kinds[0]} with {kinds[1]}')
            return {'$expr': op, 'args': [item[0] for item in args]}, 'boolean'
        if op in ('lt', 'lte', 'gt', 'gte'):
            if kinds[0] != kinds[1] or kinds[0] not in ('decimal', 'date'):
                fail(error, 'ordered comparisons require two numbers or two dates')
            return {'$expr': op, 'args': [item[0] for item in args]}, 'boolean'
        if op in ('and', 'or', 'not'):
            if any(kind != 'boolean' for kind in kinds):
                fail(error, f'{op} requires Boolean predicates')
            return {'$expr': op, 'args': [item[0] for item in args]}, 'boolean'
        if op == 'coalesce':
            if kinds[0] != 'null' and kinds[1] != 'null' and kinds[0] != kinds[1]:
                fail(error, 'coalesce() operands must share a type')
            return {'$expr': op, 'args': [item[0] for item in args]}, kinds[0] if kinds[0] != 'null' else kinds[1]
        fail('UNSUPPORTED_EXPRESSION', f'unknown operation {op!r}')

    ir, kind = visit(expr, 0, 'self')
    try:
        # Boolean arithmetic adds conversion nodes, so the emitted IR is what must fit the limits.
        check_node(ir, 0, [0], measure=context.measure)
    except CalcError:
        raise CalcError('CALCULATION_LIMIT_EXCEEDED', f'{context.model.__name__}.{target}: expression is too large') from None
    return ir, kind, reads


# Evaluation: pure, exact and state-aware.

@dataclass(frozen=True)
class Result:
    state: str
    value: object = None
    code: str = None
    causes: tuple = ()

    def public(self):
        if self.state == 'ready':
            return {'state': 'ready', 'value': wire(self.value)}
        return {'state': self.state, 'code': self.code, 'causes': list(self.causes)}


def wire(value, scale=None):
    if isinstance(value, Num):
        return text(value, scale)
    return value


def ready(value): return Result('ready', value)
def pending(code, causes): return Result('pending', None, code, tuple(sorted(set(causes))))
def error(code, causes): return Result('error', None, code, tuple(sorted(set(causes))))


def blocked(results):
    """Strict operations: errors first, then pending, with deterministic causes."""
    errors = [result for result in results if result.state == 'error']
    if errors:
        return error(min(result.code for result in errors), [cause for result in errors for cause in result.causes])
    waiting = [result for result in results if result.state == 'pending']
    if waiting:
        return pending(min(result.code for result in waiting), [cause for result in waiting for cause in result.causes])
    return None


class Budget:
    def __init__(self, limit=LIMITS['evaluation_steps']):
        self.limit, self.steps = limit, 0

    def charge(self, amount=1):
        self.steps += amount
        if self.steps > self.limit:
            raise CalcError('CALCULATION_LIMIT_EXCEEDED', 'The calculation exceeded its evaluation budget')


def evaluate(node, scope, budget):
    """Evaluate one IR node. `scope` resolves refs and table members for this row."""
    budget.charge()
    op = node['$expr']
    if op == 'literal':
        kind, value = node['type'], node['value']
        return ready(parse(value) if kind == 'decimal' else value)
    if op == 'ref':
        return scope.read(node['scope'], node['field'])
    if op == 'aggregate':
        return aggregate(node, scope, budget)
    if op == 'today':
        return scope.document.today_result()
    if op == 'hop':
        return hop(node, scope)
    if op == 'coalesce':
        first = evaluate(node['args'][0], scope, budget)
        return evaluate(node['args'][1], scope, budget) if first.state == 'ready' and first.value is None else first
    if op == 'when':
        # Only the naming conditions write it (evlet/expressions.py): it reads the branch its test picks.
        test = evaluate(node['args'][0], scope, budget)
        return evaluate(node['args'][1 if test.value else 2], scope, budget) if test.state == 'ready' else test
    if op in ('and', 'or'):
        results = [evaluate(arg, scope, budget) for arg in node['args']]
        stop = blocked(results)
        if stop: return stop
        if any(result.value is None for result in results):
            return pending('COMPUTE_INPUT_MISSING', scope.causes())
        values = [result.value for result in results]
        return ready(all(values) if op == 'and' else any(values))
    results = [evaluate(arg, scope, budget) for arg in node['args']]
    stop = blocked(results)
    if stop: return stop
    values = [result.value for result in results]
    if op in ('eq', 'ne'):
        a, b = values
        same = a is None and b is None if a is None or b is None else (compare(a, b) == 0 if isinstance(a, Num) else a == b)
        return ready(same if op == 'eq' else not same)
    stop = missing(results, scope)
    if stop: return stop
    if op == 'not': return ready(not values[0])
    if op == 'bool_to_decimal': return ready(Num(1 if values[0] else 0, 0))
    if op in ('lt', 'lte', 'gt', 'gte'):
        a, b = values
        order = compare(a, b) if isinstance(a, Num) else (a > b) - (a < b)
        return ready({'lt': order < 0, 'lte': order <= 0, 'gt': order > 0, 'gte': order >= 0}[op])
    if op == 'neg': return ready(Num(-values[0].coef, values[0].scale))
    if op == 'date_add': return guarded(lambda: shift(values[0], values[1], 1), scope)
    if op == 'date_sub': return guarded(lambda: shift(values[0], values[1], -1), scope)
    if op == 'date_diff': return guarded(lambda: normalize(day_number(values[0]) - day_number(values[1]), 0), scope)
    return guarded(lambda: {'add': add, 'sub': sub, 'mul': mul, 'div': div}[op](*values), scope)


def hop(node, scope):
    """Follow a Link path through host-supplied lookups. A null link is a ready null at that step."""
    current = scope.read('self', node['field'])
    lookups = scope.document.lookups
    for model, name, kind in node['steps']:
        if current.state != 'ready' or current.value is None:
            return current
        record_id = link_id(current.value)
        if record_id is None:
            return error('COMPUTE_TYPE_ERROR', scope.causes())
        values = lookups.get(model, {}).get(record_id)
        if values is None or name not in values:
            scope.misses.add((model, record_id))
            return pending('COMPUTE_INPUT_MISSING', [f'@{model}.{record_id}.{name}'])
        current = source_value({'type': kind}, values[name], f'@{model}.{record_id}.{name}')
    return current


def missing(results, scope):
    if any(result.value is None for result in results):
        return pending('COMPUTE_INPUT_MISSING', scope.causes())
    return None


def guarded(operation, scope):
    try:
        return ready(operation())
    except CalcError as exc:
        return error(exc.code, scope.causes())


def aggregate(node, scope, budget):
    kind, field, condition = node['kind'], node['field'], node['where']
    selected, problems = [], []
    for member in scope.members(node['table']):
        budget.charge()
        if condition is not None:
            keep = evaluate(condition, member, budget)
            if keep.state != 'ready':
                problems.append(keep)
                continue
            if keep.value is None:
                problems.append(pending('COMPUTE_INPUT_MISSING', member.causes()))
                continue
            if not keep.value:
                continue
        if field is None:
            selected.append(None)
            continue
        value = member.read('row', field)
        if value.state == 'ready' and value.value is None:
            value = pending('COMPUTE_INPUT_MISSING', [member.address(field)])
        if value.state != 'ready':
            problems.append(value)
            continue
        selected.append(value.value)
    stop = blocked(problems)
    if stop: return stop
    if kind == 'count': return ready(Num(len(selected), 0))
    if kind == 'sum': return guarded(lambda: total(selected), scope)
    if not selected: return ready(None)
    best = selected[0]
    for value in selected[1:]:
        if (compare(value, best) < 0) == (kind == 'min'):
            best = value
    return ready(best)


def source_value(meta, raw, at):
    """Interpret one submitted source value for evaluation."""
    if isinstance(raw, dict) and raw.get('$state') == 'pending':
        return pending('COMPUTE_INPUT_MISSING', [at])
    if raw is None or raw == '' and meta['type'] != 'text':
        return ready(None)
    try:
        if meta['type'] == 'duration' or meta.get('kind') == 'duration':
            return ready(duration(raw))
        if meta['type'] == 'decimal':
            return ready(parse(raw))
        if meta['type'] == 'date':
            return ready(day_text(day_number(raw)))
        if meta['type'] == 'boolean' and type(raw) is not bool:
            raise CalcError('COMPUTE_TYPE_ERROR', 'Expected a Boolean')
        return ready(raw)
    except CalcError as exc:
        return error(exc.code, [at])


def duration(raw):
    """Whole seconds from an ISO 8601 duration (PT1H30M) or a whole number of seconds."""
    from .fields import duration_seconds
    if isinstance(raw, str) and raw.startswith('P'):
        seconds = duration_seconds(raw)
        if seconds is None:
            raise CalcError('COMPUTE_TYPE_ERROR', 'Use an ISO 8601 duration such as PT1H30M')
        return normalize(seconds, 0)
    value = parse(raw)
    if value.scale:
        raise CalcError('COMPUTE_TYPE_ERROR', 'A duration is a whole number of seconds')
    return value


class Saved:
    """A saved record as conditions read it: its values, its owned rows and the linked records looked up so far.

    `rows` maps a Table to (its row model's fields, [each row's values])."""
    __slots__ = ('fields', 'values', 'rows', 'lookups', 'today')

    def __init__(self, fields, values, rows=None, today=None):
        self.fields, self.values, self.rows, self.today, self.lookups = fields, values, rows or {}, today, {}

    def today_result(self):
        return pending('COMPUTE_INPUT_MISSING', ['today']) if self.today is None else ready(self.today)


class Scope:
    """What one condition reads: the record's own fields and, in a table filter, one row's."""
    __slots__ = ('document', 'member', 'at', 'misses')

    def __init__(self, document, member=None, at='', misses=None):
        self.document, self.member, self.at = document, member, at
        self.misses = set() if misses is None else misses

    def read(self, scope, field):
        fields, values = self.member if scope == 'row' else (self.document.fields, self.document.values)
        kind = fields[field]
        return source_value({'type': field_type(kind), 'kind': kind.kind}, values.get(field), field)

    def members(self, table):
        fields, rows = self.document.rows.get(table, ({}, ()))
        return [Scope(self.document, (fields, row), self.at, self.misses) for row in rows]

    def address(self, field):
        return field

    def causes(self):
        return [self.at]


class ValueScope:
    """One record's values outside a document, for conditions such as naming-series rules.

    `values` maps a field name to its Result. Only `self` references are available.
    """
    __slots__ = ('values',)

    def __init__(self, values):
        self.values = values

    def read(self, scope, field):
        if scope != 'self' or field not in self.values:
            raise CalcError('UNSUPPORTED_EXPRESSION', f'{field} is not available here')
        return self.values[field]

    def causes(self):
        return []


# The compiled tree is closed: an unknown operation or shape fails before it is evaluated.

SCOPES = {'self', 'row'}
ARITY = {'add': 2, 'sub': 2, 'mul': 2, 'div': 2, 'neg': 1, 'eq': 2, 'ne': 2, 'lt': 2, 'lte': 2, 'gt': 2, 'gte': 2,
         'and': 2, 'or': 2, 'not': 1, 'coalesce': 2, 'bool_to_decimal': 1, 'date_add': 2, 'date_sub': 2, 'date_diff': 2}
LITERALS = {'decimal': str, 'boolean': bool, 'text': str}
NAME = r'[A-Za-z][A-Za-z0-9_]*'
MODEL_NAME = r'[a-z0-9_]{1,64}'
HOP_TYPES = {'decimal', 'boolean', 'date', 'text', 'link', 'duration'}


def hop_steps(steps):
    """One to three [model, field, type] lookups; every step but the last follows a Link."""
    return isinstance(steps, list) and 1 <= len(steps) <= MAX_HOPS and all(
        isinstance(step, list) and len(step) == 3 and isinstance(step[0], str) and re.fullmatch(MODEL_NAME, step[0]) is not None
        and isinstance(step[1], str) and re.fullmatch(NAME, step[1]) is not None and step[2] in HOP_TYPES
        and (step[2] == 'link' or index == len(steps) - 1) for index, step in enumerate(steps))


def check_node(node, depth, count, measure=False):
    """Closed, bounded IR: unknown operations, arities, scopes or shapes fail before evaluation.

    month_start is valid only in a measure's where= (`measure`).
    """
    count[0] += 1
    if not isinstance(node, dict) or depth > LIMITS['expression_depth'] or count[0] > LIMITS['expression_nodes']:
        raise CalcError('UNSUPPORTED_EXPRESSION', 'Conditions must be bounded expression objects')
    op = node.get('$expr')
    if op == 'literal':
        kind, value = node.get('type'), node.get('value')
        ok = value is None if kind == 'null' else kind in LITERALS and type(value) is LITERALS[kind]
        if ok and kind == 'decimal':
            parse(value)
    elif op == 'ref':
        ok = node.get('scope') in SCOPES and isinstance(node.get('field'), str) and re.fullmatch(NAME, node['field']) is not None
    elif op == 'today' or op == 'month_start' and measure:
        ok = True
    elif op == 'hop':
        ok = isinstance(node.get('field'), str) and re.fullmatch(NAME, node['field']) is not None and hop_steps(node.get('steps'))
    elif op == 'aggregate':
        field = node.get('field', 0)
        ok = node.get('kind') in ('sum', 'min', 'max', 'count') and isinstance(node.get('table'), str) and 'where' in node \
            and (field is None if node['kind'] == 'count' else isinstance(field, str) and re.fullmatch(NAME, field) is not None)
        if ok and node['where'] is not None:
            check_node(node['where'], depth + 1, count, measure=measure)
    else:
        args = node.get('args')
        ok = op in ARITY and isinstance(args, list) and len(args) == ARITY[op]
        for arg in args if ok else []:
            check_node(arg, depth + 1, count, measure)
    if not ok:
        raise CalcError('UNSUPPORTED_EXPRESSION', f'Unknown or malformed condition node {op!r}')

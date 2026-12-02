"""What State, its steps, moves, levels, hooks, actions and derive() refuse when a model is defined."""

import pytest

from evlet import Child, Currency, Decimal, Integer, Link, Model, Registry, State, Table, Text, action, release, state, validate
from evlet.calc import F
from finite_fixtures import FiniteMeta

Step, Move, Level = State.Step, State.Move, State.Level
STEPS = (Step('a'), Step('b', lock=True), Step('c', final=True))


def levels():
    return (Level(by=('manager',), pending='Pending manager approval'),
            Level(by=('cfo', 'manager'), when=F('total') >= 10000, pending='Pending CFO approval'))


@pytest.mark.parametrize('bad', [
    lambda: State(), lambda: State(('a', 'b')), lambda: State(Step('a'), Step('a')), lambda: State(*STEPS, default='x'),
    lambda: State(*STEPS, default='c'), lambda: State(*STEPS, rules=(Move('a', 'x'),)), lambda: State(*STEPS, rules=(Move('c', 'a'),)),
    lambda: State(*STEPS, rules=(Move('a', 'b'), Move('a', 'b'))), lambda: State(*STEPS, rules=('a',)),
    lambda: State(*STEPS, required=False), lambda: State(*STEPS, locked_when=F('a')), lambda: State(*STEPS, show='list'),
    lambda: Step('A'), lambda: Step('a', color='pink'), lambda: Step('a', lock='yes'), lambda: Step('a', label=''),
    lambda: Step('issued', release=True, lock=False), lambda: Step('void', final=True, lock=False),
    lambda: Move('a', 'a'), lambda: Move((), 'b'), lambda: Move('a', 'b', by='editor'), lambda: Move('a', 'b', by=('Not a role',)),
    lambda: Move('a', 'b', when='total > 0'), lambda: Move('a', 'b', label=''), lambda: Move('a', ''),
    lambda: Move('a', 'b', remark='maybe'), lambda: Move('a', 'b', ask='note'), lambda: Move('a', 'b', key='Bad key'),
    lambda: Move('a', 'b', primary=1),
    lambda: Level(by=(), pending='x'), lambda: Level(by=('cfo',)), lambda: Move('a', 'b', self_approve=True),
    lambda: Move('a', 'b', levels=levels(), reject=True), lambda: Move('a', 'b', levels=levels(), by=('cfo',)),
    lambda: Move('a', 'b', levels=('cfo',)),
    lambda: Text(versioned='yes'), lambda: Integer(derived='yes'),
    lambda: action(inputs={'amount': 'Currency'})(lambda self, amount: None),
    lambda: action(inputs={'amount': Currency(compute=F('x'))})(lambda self, amount: None),
])
def test_bad_state_and_move_declarations_are_refused(bad):
    with pytest.raises(ValueError):
        bad()


def test_moves_steps_and_levels_fill_their_defaults():
    rule = Move('a', 'b')
    assert State(*STEPS).default == 'a' and rule.label == 'B' and rule.key == 'a_to_b' and rule.roles == ('admin', 'editor')
    assert Move(('a', 'c'), 'b').key == 'a_c_to_b' and Move('a', 'b', by=()).system
    assert Move('a', 'b', by=('manager', F('approver'))).users == ('approver',)
    # final and release imply lock.
    assert State(*STEPS, rules=(Move('a', 'b'), Move('a', 'b', key='other'))).locked == ('b', 'c')
    assert Step('done', final=True, lock=True).lock and not Step('draft').lock
    cfo = next(level for level in Move('a', 'b', levels=levels()).levels if level.pending.startswith('Pending CFO'))
    assert cfo.roles == ('cfo', 'manager')


def test_state_rule_is_the_deprecated_name_of_state_move(monkeypatch):
    from evlet import fields
    monkeypatch.setattr(fields, '_WARNED', set())
    with pytest.warns(DeprecationWarning, match='State.Rule was renamed State.Move'):
        assert State.Rule is State.Move


@pytest.mark.parametrize('namespace, message', [
    (lambda: {'one': State(Step('a'), Step('b')), 'two': State(Step('a'), Step('b'))}, 'more than one State'),
    (lambda: {'docstate': State(Step('a'), Step('b'), rules=(Move('a', 'b', ask=('missing',)),))}, 'not a field'),
    (lambda: {'title': Text(), 'go': state('x')(lambda self: None)}, 'need a State'),
    (lambda: {'docstate': State(Step('a'), Step('b')), 'go': state.exit('c')(lambda self: None)}, 'unknown state'),
    (lambda: {'title': Text(), 'gone': release.exit(lambda self: None)}, r'@release.exit need a State'),
    (lambda: {'title': Text(), 'before_close': lambda self, *args: None}, 'removed in 0.4.6'),
    (lambda: {'title': Text(), 'changed': lambda self, *args: None}, 'removed in 0.4.6'),
    (lambda: {'title': Text(), 'check_lifecycle': lambda self, *args: None}, 'removed in 0.4.6'),
    (lambda: {'title': Text(), 'validate': lambda self: None}, 'removed in 0.4.6'),
    (lambda: {'title': Text(), 'confirmable': True}, 'removed in 0.4.6'),
    (lambda: {'count': Integer(derived=True)}, r'Bad.count is derived=True: declare a derive\(self\) method'),
    (lambda: {'rows': Table(type('Row', (Child,), {'qty': Integer()}), derived=True)}, 'Bad.rows is derived=True'),
    (lambda: {'count': Integer(), 'derive': lambda self: None}, 'declare the fields and Tables it sets with derived=True'),
    (lambda: {'total': Decimal(scale=2, stored=False, derived=True), 'derive': lambda self: None}, 'calculated, State, Sequence'),
    (lambda: {'lines': Table(type('Line', (Child,), {'net': Integer(derived=True)}))}, r'Bad.lines.net is derived=True: declare a derive\(self\)'),
    (lambda: {'lines': Table(type('Line', (Child,), {'qty': Integer(), 'net': Integer(stored=False, derived=True)})),
      'derive': lambda self: None}, r'Line.net: derive\(\) sets stored source fields'),
    (lambda: {'lines': Table(type('Line', (Child,), {'qty': Integer(derived=True)}), derived=True), 'derive': lambda self: None},
     'builds its rows whole; Line.qty cannot also be derived=True'),
    (lambda: {'Meta': type('Meta', (), {'ledger': True}), 'amount': Decimal(scale=2), 'double': Decimal(scale=2, derived=True),
      'derive': lambda self: None}, r'Bad.double: a ledger model has no derive\(\) \(derived=\)'),
])
def test_bad_model_declarations_are_refused_when_the_class_is_defined(namespace, message):
    with pytest.raises(ValueError, match=message):
        type('Bad', (Model,), namespace())


def test_a_calculated_field_cannot_be_derived():
    with pytest.raises(ValueError, match='calculated, State, Sequence'):
        class Calculated(Model):
            class Meta:
                calculation_language = 'finite-v1'
            amount = Decimal(scale=2)
            total = Decimal(scale=2, compute=amount * 2, derived=True)

            def derive(self):
                pass


@pytest.mark.parametrize('table', [
    lambda: Table(type('Inner', (Child,), {'qty': Integer(derived=True)})),
    lambda: Table(type('Inner', (Child,), {'qty': Integer()}), derived=True),
])
def test_derive_reaches_one_level_of_table(table):
    with pytest.raises(ValueError, match=r'derive\(\) reaches one level of Table'):
        type('Outer', (Child,), {'inner': table()})


@pytest.mark.parametrize('namespace, message', [
    ({'rows': Table(type('Stated', (Child,), {'docstate': State(Step('a'), Step('b'))}))}, 'root document'),
    ({'Meta': type('Meta', (), {'activity': None}),
      'docstate': State(Step('a'), Step('b'), rules=(Move('a', 'b', levels=levels()[:1]),))}, 'approval levels are kept in its Activity'),
    ({'Meta': type('Meta', (), {'effects': ()}), 'title': Text()}, 'Meta.effects was removed: post rows in a @release hook'),
    ({'Meta': type('Meta', (), {'derives': ('count',)}), 'count': Integer()}, 'Bad.Meta.derives is not a Meta option'),
])
def test_bad_model_declarations_are_refused_by_the_registry(namespace, message):
    with pytest.raises(ValueError, match=message):
        Registry(type('Bad', (Model,), namespace)).ui_schema()


def test_hooks_take_only_self_and_a_subclass_replaces_one_by_name():
    with pytest.raises(ValueError, match='take only self'):
        validate(lambda self, other: None)
    with pytest.raises(ValueError, match='at least one state'):
        state()

    class Base(Model):
        docstate = State(Step('a'), Step('b'), rules=(Move('a', 'b'),))

        @state('b')
        def first(self):
            pass

        @state('b')
        def second(self):
            pass

    class Sub(Base):
        def first(self):
            pass
    assert [name for _, _, name in Base.__hooks__] == ['first', 'second'] and [name for _, _, name in Sub.__hooks__] == ['second']


def test_release_needs_release_exit_unless_nothing_leaves_the_released_set():
    with pytest.raises(ValueError, match='@release without @release.exit'):
        class Unpaired(Model):
            docstate = State(Step('draft'), Step('issued', release=True),
                             rules=(Move('draft', 'issued', key='issue'), Move('issued', 'draft', key='reopen')))

            @release
            def post(self):
                pass

    class Forever(Model):
        docstate = State(Step('draft'), Step('issued', release=True), Step('closed', release=True, final=True),
                         rules=(Move('draft', 'issued', key='issue'), Move('issued', 'closed', key='close')))

        @release
        def post(self):
            pass
    assert Forever.__declared_fields__['docstate'].locked == ('issued', 'closed')


def test_action_inputs_are_checked_copied_and_cannot_shadow_context_arguments():
    for inputs, method in (({'amount': Currency()}, lambda self, other: None), ({'amount': Currency()}, lambda self: None)):
        with pytest.raises(ValueError, match='declared inputs'):
            action(inputs=inputs)(method)
    shared = Currency(required=True)
    first = action(inputs={'amount': shared})(lambda self, amount: None)
    second = action(inputs={'total': shared})(lambda self, total: None)
    assert shared.name == '' and first.__action__['inputs']['amount'].name == 'amount'
    assert second.__action__['inputs']['total'].name == 'total' and first.__action__['inputs']['amount'] is not shared
    for name in ('name', 'model', 'record_id', 'self'):
        with pytest.raises(ValueError, match='reserved'):
            action(inputs={name: Text()})(lambda self, **values: None)


def test_the_state_field_is_in_the_finite_plan():
    class Invoice(Model):
        Meta = FiniteMeta
        total = Currency(default=0)
        reference = Text(default='', locked_when=F('docstate') != 'draft')
        docstate = State(Step('draft'), Step('issued', lock=True), rules=(Move('draft', 'issued', 'Issue', when=F('total') > 0),))
    registry = Registry(Invoice)
    fields = registry.plans[Invoice]['tables']['$root']['fields']
    assert fields['docstate']['type'] == 'text' and fields['docstate']['default'] == {'value': 'draft'}
    assert any(entry['field'] == 'reference' and entry.get('kind') == 'locked_when' for entry in registry.plans[Invoice]['fields'])


# Stored results must not read what may change while the record is locked.

class Owner(Model):
    title = Text(default='')


class Extra(Child):
    extra = Integer(default=0, versioned=False)


class Fixed(Child):
    qty = Integer(default=0)


class Noted(Child):
    note = Text(default='', versioned=False)
    copied = Text(compute=F('note'))


def locked_model(fields, meta=False):
    namespace = {'docstate': State(Step('a'), Step('b', lock=True)), **fields}
    if meta:
        namespace['Meta'] = FiniteMeta
    return Registry(Owner, type('Locked', (Model,), namespace))


@pytest.mark.parametrize('fields, meta', [
    ({'remarks': Text(default='', versioned=False), 'shown': Text(compute=F('remarks'))}, False),
    ({'lines': Table(Noted)}, False),
    ({'remarks': Text(default='', versioned=False), 'legacy': Text(compute='remarks')}, False),
    ({'lines': Table(Extra), 'total': Integer(compute='sum(lines.extra)')}, False),
    ({'remarks': Integer(default=0, versioned=False), 'v': Integer(compute='remarks * 2', stored=False), 's': Integer(compute='v + 1')}, False),
    ({'owner': Link(Owner, versioned=False), 'owner_name': Text(fetch='owner.title')}, False),
    ({'owner': Link(Owner, versioned=False), 'owner_name': Text(fetch='owner.title', read_only=True)}, False),
    ({'owner': Link(Owner, versioned=False), 'owner_name': Text(fetch='owner.title'), 'shown': Text(compute=F('owner_name'))}, True),
])
def test_stored_results_cannot_read_fields_editable_while_locked(fields, meta):
    with pytest.raises(ValueError, match='versioned=False field'):
        locked_model(fields, meta)


@pytest.mark.parametrize('fields', [
    {'remarks': Text(default='', versioned=False), 'shown': Text(compute=F('remarks'), stored=False)},
    {'lines': Table(Extra), 'n': Integer(compute='count(lines)')},
    {'lines': Table(Fixed), 'total': Integer(compute='sum(lines.qty)'), 'remarks': Integer(default=0, versioned=False),
     'v': Integer(compute='remarks * 2', stored=False)},
    {'owner': Link(Owner), 'owner_name': Text(fetch='owner.title', read_only=True)},
])
def test_virtual_results_counts_and_fixed_links_may_read_them(fields):
    locked_model(fields)


def test_without_a_state_versioned_false_changes_nothing():
    Registry(type('Plain', (Model,), {'remarks': Text(default='', versioned=False), 'shown': Text(compute=F('remarks'))}))

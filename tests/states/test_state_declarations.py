"""What State, its steps, moves, levels, hooks, actions and derive() refuse when a model is defined."""

import pytest

from evlet import Child, Currency, Decimal, Integer, Link, Model, Registry, State, Table, Text, action, release, state, validate
from evlet.calc import F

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
    lambda: action(inputs={'amount': Currency(derived=True)})(lambda self, amount: None),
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
    (lambda: {'total': Decimal(scale=2, stored=False, derived=True), 'derive': lambda self: None}, 'sets stored fields'),
    (lambda: {'lines': Table(type('Line', (Child,), {'net': Integer(derived=True)}))}, r'Bad.lines.net is derived=True: declare a derive\(self\)'),
    (lambda: {'lines': Table(type('Line', (Child,), {'qty': Integer(), 'net': Integer(stored=False, derived=True)})),
      'derive': lambda self: None}, r'Line.net: derive\(\) sets stored fields'),
    (lambda: {'lines': Table(type('Line', (Child,), {'qty': Integer(derived=True)}), derived=True), 'derive': lambda self: None},
     'builds its rows whole; Line.qty cannot also be derived=True'),
    (lambda: {'Meta': type('Meta', (), {'ledger': True}), 'amount': Decimal(scale=2), 'double': Decimal(scale=2, derived=True),
      'derive': lambda self: None}, r'Bad.double: a ledger model has no derive\(\) \(derived=\)'),
])
def test_bad_model_declarations_are_refused_when_the_class_is_defined(namespace, message):
    with pytest.raises(ValueError, match=message):
        type('Bad', (Model,), namespace())


def test_derive_sets_the_rows_of_rows_but_never_builds_them():
    inner = type('Inner', (Child,), {'qty': Integer(derived=True)})
    outer = type('Outer', (Child,), {'inner': Table(inner), 'count': Integer(derived=True)})
    model = type('Deep', (Model,), {'rows': Table(outer), 'derive': lambda self: None})
    assert set(model.__derives__) == {'rows.inner.qty', 'rows.count'}
    with pytest.raises(ValueError, match=r'derive\(\) builds only the Tables of the document itself'):
        type('Built', (Child,), {'inner': Table(type('Row', (Child,), {'qty': Integer()}), derived=True)})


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


# A stored copy must not follow a Link that may change while the record is locked.

class Owner(Model):
    title = Text(default='')


def locked_model(fields):
    return Registry(Owner, type('Locked', (Model,), {'docstate': State(Step('a'), Step('b', lock=True)), **fields}))


@pytest.mark.parametrize('fields', [
    {'owner': Link(Owner, versioned=False), 'owner_name': Text(fetch='owner.title')},
    {'owner': Link(Owner, versioned=False), 'owner_name': Text(fetch='owner.title', read_only=True)},
    {'lines': Table(type('Row', (Child,), {'owner': Link(Owner, versioned=False), 'owner_name': Text(fetch='owner.title')}))},
])
def test_a_stored_copy_cannot_follow_a_link_editable_while_locked(fields):
    with pytest.raises(ValueError, match='versioned=False field'):
        locked_model(fields)


@pytest.mark.parametrize('fields', [
    {'owner': Link(Owner), 'owner_name': Text(fetch='owner.title', read_only=True)},
    {'owner': Link(Owner, versioned=False), 'owner_name': Text(fetch='owner.title', stored=False)},
    {'owner': Link(Owner, versioned=False), 'owner_name': Text(fetch='owner.title', versioned=False)},
])
def test_fixed_links_and_copies_that_move_with_theirs_are_fine(fields):
    locked_model(fields)

"""Models have no layouts: what was removed fails with a message, and the schema lists fields in the order declared."""

import pytest

import evlet
from evlet import Child, Integer, Model, Prompt, Registry, Select, State, Table, Text


class Stop(Child):
    title = Text()


def trip(**meta):
    return type('Trip', (Model,), {'title': Text(), 'stops': Table(Stop), 'Meta': type('Meta', (), meta)})


@pytest.mark.parametrize('option', ['layout', 'panel', 'panel_summary', 'side_blocks', 'open_in', 'summary', 'cards', 'focus', 'list_tabs',
                                    'list_tab', 'tabs', 'default_tab'])
def test_screen_options_of_meta_fail_when_the_model_is_registered(option):
    with pytest.raises(ValueError, match=rf'Trip.Meta.{option} was removed: models have no layouts.*custom-pages.md'):
        Registry(trip(**{option: ('title',)}))


@pytest.mark.parametrize('name', ['Html', 'Main', 'Section', 'Tab', 'TableSection'])
def test_layout_blocks_cannot_be_imported(name):
    with pytest.raises(ImportError, match=f'evlet.{name} was removed: models have no layouts.*custom-pages.md'):
        getattr(evlet, name)


@pytest.mark.parametrize('make, option', [
    (lambda: Text(panel=False), 'panel'), (lambda: Select(('a', 'b'), panel=False), 'panel'),
    (lambda: State(State.Step('open'), panel=False), 'panel'),
    (lambda: Table(Stop, panel=False), 'panel'), (lambda: Table(Stop, totals=('title',)), 'totals')])
def test_screen_options_of_fields_and_tables_are_refused(make, option):
    with pytest.raises(ValueError, match=f'{option}= was removed: models have no layouts'):
        make()


@pytest.mark.parametrize('option', ['layout', 'focus'])
def test_prompts_have_no_layout(option):
    with pytest.raises(ValueError, match=option):
        type('Ask', (Prompt,), {'title': Text(), 'Meta': type('Meta', (), {option: 'title'})})


def test_the_schema_lists_fields_in_the_order_declared_and_nothing_about_the_screen():
    entry = Registry(trip()).ui_schema()['models'][0]
    assert not {'layout', 'record_layout', 'panel', 'open_in', 'summary', 'side_blocks', 'focus', 'cards'} & set(entry)

    class Machine(Model):
        title = Text()
        year_made = Integer()
        count = Integer()
    names = [field['name'] for field in Registry(Machine).ui_schema()['models'][0]['fields']]
    assert [name for name in names if name != 'name'] == ['title', 'year_made', 'count']


def test_integer_grouping_false_shows_a_year_without_separators_and_is_checked():
    from evlet.ui.metadata import field_schema

    class Machine(Model):
        title = Text()
        year_made = Integer(grouping=False)
        count = Integer()
    fields = {field['name']: field for field in Registry(Machine).ui_schema()['models'][0]['fields']}
    assert fields['year_made']['grouping'] is False and 'grouping' not in fields['count']
    # Display only: the field's metadata (and so its migrations) does not change.
    assert Integer(grouping=False).metadata() == Integer().metadata()
    assert 'grouping' not in field_schema(Integer())
    with pytest.raises(ValueError, match='grouping must be True or False'):
        Integer(grouping='no')

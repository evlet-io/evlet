"""What 0.7 removed says what to use instead: formulas on fields, field rules, the finite language and Recompute."""

import pytest

from evlet import Child, Currency, Database, Integer, Migration, Model, Recompute, Registry, SchemaError, Table, Text
from evlet.calc import F


@pytest.mark.parametrize('option, message', [
    ('compute', r"Declare the field derived=True and set it in the document's derive\(self\)"),
    ('initial', "Use default=, fetch='link.field'"),
    ('applies_when', 'Check the value in a @validate method'), ('required_when', '@validate'), ('locked_when', '@validate'),
    ('visible_when', 'belongs to the page'), ('visible_if', 'belongs to the page'), ('required_if', '@validate'),
    ('read_only_if', '@validate')])
def test_a_removed_field_option_names_its_replacement(option, message):
    for kind in (Text, Integer, Currency):
        with pytest.raises(ValueError, match=f'{kind.__name__}: {option}= was removed.*' + message):
            kind(**{option: F('a') > 1})


def test_tables_and_meta_refuse_what_was_removed():
    class Line(Child):
        text = Text(default='')

    for option in ('applies_when', 'visible_when'):
        with pytest.raises(ValueError, match=f'{option}= was removed'):
            Table(Line, **{option: F('kind') == 'a'})
    with pytest.raises(TypeError, match="unexpected option 'colour'"):
        Text(colour='red')
    for option in ('calculation_language', 'numeric_profile'):
        with pytest.raises(ValueError, match=rf'Bill\.Meta\.{option} was removed with formulas'):
            type('Bill', (Model,), {'title': Text(), 'Meta': type('Meta', (), {option: 'finite-v1'})})


def test_recompute_still_loads_passes_an_empty_table_and_refuses_records(tmp_path):
    class Bill(Model):
        title = Text(default='')
        total = Currency(default='0.00')

    assert Migration('m', Recompute('bill', ('total',))).checksum() != Migration('m', Recompute('bill', ('total', 'other'))).checksum()
    for fields in ((), 'total', ('a', 'a'), (1,)):
        with pytest.raises(ValueError):
            Recompute('bill', fields)
    database = Database(tmp_path / 'db.sqlite3', Registry(Bill))
    database.initialize()
    steps = [Migration('0001', Recompute('bill', ('total',)))]
    assert database.migrate(steps) == ['0001']
    with database.transaction() as tx:
        tx.create(Bill, title='Kept', total='5')
    steps.append(Migration('0002', Recompute('bill', ('total',))))
    with pytest.raises(SchemaError, match='formulas were removed in 0.7.*Evlet 0.6 first'):
        database.migrate(steps)
    assert database.list(Bill)[0].to_dict()['total'] == '5.00'
    database.close()

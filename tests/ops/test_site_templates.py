"""The logic-less site templates: escaping, sections, partials and the limits on hostile input."""

import pytest

from evlet.templates import TemplateError, parse, render


def test_templates_escape_values_loop_branch_and_include_partials():
    data = {'title': '<b>&"', 'author': {'name': "O'Neil"}, 'tags': ['a<', 'b'], 'posts': [{'title': 'One', 'url': '/one'}], 'none': [],
            'zero': 0, 'yes': True}
    partials = {'foot': '<footer>{{title}}</footer>', 'nested/item': '[{{.}}]'}.get
    text = ('{{title}}|{{author.name}}|{{#each tags}}{{> nested/item}}{{/each}}|{{#each posts}}<a href="{{url}}">{{title}} of {{author.name}}</a>{{/each}}'
            '|{{#each none}}x{{else}}empty{{/each}}|{{#if zero}}z{{else}}no zero{{/if}}|{{#if yes}}yes{{/if}}|{{! note }}{{> foot}}|{{missing}}{{yes}}')
    assert render(text, data, partials=partials) == (
        "&lt;b&gt;&amp;&quot;|O&#x27;Neil|[a&lt;][b]|<a href=\"/one\">One of O&#x27;Neil</a>|empty|no zero|yes|<footer>&lt;b&gt;&amp;&quot;</footer>|true")


@pytest.mark.parametrize('template, message', [
    ('{{{title}}}', 'Raw output is not supported'),
    ('{{& title}}', 'is not a name'),
    ('{{title | upper}}', 'is not a name'),
    ('{{title()}}', 'is not a name'),
    ("{{__import__('os').system('id')}}", 'is not a name'),
    ('{{#with author}}x{{/with}}', 'is not a section'),
    ('{{#each}}x{{/each}}', 'needs one name'),
    ('{{#if a}}x', 'is never closed'),
    ('{{#if a}}x{{/each}}', 'closes nothing open here'),
    ('{{/if}}', 'closes nothing open here'),
    ('{{#if a}}{{else}}{{else}}{{/if}}', 'once'),
    ('{{else}}', 'belongs inside'),
    ('{{> ../../etc/passwd}}', 'needs a partial name'),
    ('{{> /abs}}', 'needs a partial name'),
    ('text {{title', 'is never closed'),
    ('{{#if a}}' * 40 + '{{/if}}' * 40, 'nested more than'),
    ('x' * (300 * 1024), 'over 256 KiB'),
])
def test_hostile_templates_are_refused_with_a_reason(template, message):
    with pytest.raises(TemplateError, match=message):
        render(template, {'a': 1, 'title': 'x'})


def test_templates_read_data_keys_only_and_bound_every_render():
    # A name only reads keys of dicts: Python attributes of the data are never reached.
    assert render('{{title.__class__}}{{title.upper}}{{items.__len__}}|{{.}}', {'title': 'x', 'items': [1]}) == '|'
    assert render('{{a}}{{b}}{{c}}', {'a': None, 'b': {'x': 1}, 'c': [1]}) == ''
    assert parse('plain') == (('text', 'plain'),)
    with pytest.raises(TemplateError, match='more than 8 deep'):
        render('{{> me}}', {}, partials={'me': 'x{{> me}}'}.get)
    with pytest.raises(TemplateError, match='there is no partial nope'):
        render('{{> nope}}', {}, partials={}.get)
    with pytest.raises(TemplateError, match='steps'):
        render('{{#each l}}{{#each l}}{{#each l}}{{#each l}}{{/each}}{{/each}}{{/each}}{{/each}}', {'l': list(range(40))})
    with pytest.raises(TemplateError, match='over 100 characters'):
        render('{{#each l}}{{t}}{{/each}}', {'l': list(range(50)), 't': 'abc'}, max_output=100)

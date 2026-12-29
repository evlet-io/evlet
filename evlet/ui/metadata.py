"""Renderer-neutral screen metadata, separate from persistent schema history."""

import re

from ..fields import CurrentUser, LongText, MISSING, Text
from ..declarations import Ref

from ..naming import form_hidden, standard


def label_for(name):
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).replace("_", " ").capitalize()


def plural_for(label):
    """A default plural label by simple English rules; Meta.plural overrides it."""
    lower = label.lower()
    if len(lower) > 1 and lower.endswith('y') and lower[-2] not in 'aeiou':
        return label[:-1] + 'ies'
    if lower.endswith(('s', 'x', 'z', 'ch', 'sh')):
        return label + 'es'
    return label + 's'


# The options a model's Meta may declare; each is public (docs/reference/model-meta.md).
META_OPTIONS = frozenset(('label', 'plural', 'description', 'title_field', 'list_fields', 'search_fields', 'option',
                          'measures', 'key_fields', 'relations', 'attachments',
                          'activity', 'naming', 'mail', 'title', 'api', 'period', 'period_scope', 'autosave',
                          'status', 'board', 'ledger', 'append_only', 'timestamps', 'indexes',
                          'duplicate', 'image', 'abstract', 'importable'))

# Screen options Meta had until 0.7: a generated page draws the fields in the order they are declared.
REMOVED_SCREENS = ('layout', 'panel', 'panel_summary', 'side_blocks', 'open_in', 'summary', 'cards', 'focus', 'list_tabs', 'list_tab', 'tabs',
                   'default_tab')


def refuse_removed(name, meta):
    """Raise ValueError for a removed Meta option, saying what to use."""
    if isinstance(meta, type) and 'effects' in vars(meta):
        raise ValueError(f'{name}.Meta.effects was removed: post rows in a @release hook through self.context.session '
                         'and reverse them in @release.exit (docs/guides/hooks-and-releases.md#hooks)')
    if isinstance(meta, type) and hasattr(meta, 'journal'):
        raise ValueError(f'{name}.Meta.journal was renamed: use Meta.activity = Activity(...), or Meta.activity = None '
                         'to turn it off (docs/guides/activity.md)')
    for removed in REMOVED_SCREENS:
        if isinstance(meta, type) and hasattr(meta, removed):
            raise ValueError(f'{name}.Meta.{removed} was removed: models have no layouts. The generated page shows the fields in the '
                             'order they are declared; write a page of your own for anything else (docs/guides/custom-pages.md)')
    for removed in ('calculation_language', 'numeric_profile'):
        if isinstance(meta, type) and hasattr(meta, removed):
            raise ValueError(f'{name}.Meta.{removed} was removed with formulas: delete it, and set the values in derive(self) '
                             '(docs/guides/derived-values.md)')
    for removed in ('script', 'on_open'):
        if isinstance(meta, type) and hasattr(meta, removed):
            raise ValueError(f'{name}.Meta.{removed} was removed: models have no scripts. Write browser behaviour in a page '
                             'of your own (docs/guides/custom-pages.md)')


def form_fields(model, meta):
    """The fields a form shows, in order: app fields only (Controls adds instance x_ fields).

    The standard name shows first when naming fills it; the standard title never shows."""
    named = getattr(getattr(meta, 'naming', None), 'field', None) == 'name' and standard(model.__app_fields__.get('name')) == 'name'
    visible = {name: field for name, field in model.__app_fields__.items()
               if (standard(field) == 'name' and named) or (not standard(field) and not field.hidden)}
    return {'name': visible.pop('name'), **visible} if named else visible


def view_for(model):
    meta = getattr(model, 'Meta', None)
    refuse_removed(model.__name__, meta)
    allowed = META_OPTIONS
    if meta is not None:
        if not isinstance(meta, type):
            raise ValueError(f'{model.__name__}.Meta must be a class: class Meta: ...')
        unknown = sorted(key for key in vars(meta) if not key.startswith('_') and key not in allowed)
        if unknown:
            import difflib
            close = difflib.get_close_matches(unknown[0], sorted(allowed), n=1)
            raise ValueError(f'{model.__name__}.Meta.{unknown[0]} is not a Meta option'
                             + (f'; did you mean {close[0]}?' if close else '; the options are ' + ', '.join(sorted(allowed))))
    visible = form_fields(model, meta)
    texts = [name for name, field in visible.items() if isinstance(field, Text) and not isinstance(field, LongText)]
    label = getattr(meta, 'label', label_for(model.__name__))
    plural = getattr(meta, 'plural', plural_for(label))
    description = getattr(meta, 'description', '')
    if any(not isinstance(value, str) for value in (label, plural, description)) or not label or not plural:
        raise ValueError(f'{model.__name__}.Meta: label and plural must be nonempty strings and description must be text, '
                         f'not label={label!r}, plural={plural!r}, description={description!r}')
    title = getattr(meta, 'title_field', next((name for name in ('name', 'title', 'reference') if name in texts), texts[0] if texts else 'id'))
    if title != 'id' and title not in texts:
        raise ValueError(f'{model.__name__}.Meta.title_field = {title!r}: use a visible short Text field '
                         f"({', '.join(texts) or 'none'}) or 'id'")
    if not hasattr(meta, 'title_field') and 'title' in model.__app_fields__ and (standard(model.__app_fields__['title']) or 'title' in texts):
        # Without Meta.title_field, records show their title column (a template, the name or the text
        # id). With it, that field holds the same text the title does.
        title = "title"
    # Without Meta.list_fields: the first four visible fields, leaving out those declared column=False.
    columns = getattr(meta, 'list_fields', tuple(name for name, field in visible.items()
                                                 if not isinstance(field, LongText) and getattr(field, 'column', True))[:4])
    search = getattr(meta, 'search_fields', tuple(texts[:8]))
    standard_text = {key for key, field in model.__app_fields__.items() if standard(field)}
    for value, maximum, names in ((columns, 8, {'id', *visible}), (search, 8, {name for name, field in visible.items() if isinstance(field, Text)} | standard_text)):
        if not isinstance(value, (tuple, list)) or len(value) > maximum or any(not isinstance(name, str) or name not in names for name in value) or len(set(value)) != len(value):
            option = 'list_fields' if value is columns else 'search_fields'
            raise ValueError(f'{model.__name__}.Meta.{option} = {value!r}: name at most {maximum} distinct visible '
                             f'fields, from {", ".join(sorted(names))}')
    # Meta.duplicate = False hides the record's Duplicate action. Display only: a create is checked as any other.
    duplicate = getattr(meta, 'duplicate', True)
    if type(duplicate) is not bool:
        raise ValueError(f'{model.__name__}.Meta.duplicate must be True or False, not {duplicate!r}')
    # A list offers a board only when Meta.board names the field its columns follow: the model's State.
    board = getattr(meta, 'board', None)
    if board is not None and (type(board) is not str or board != getattr(model, '__state__', None)):
        raise ValueError(f'{model.__name__}.Meta.board: name the model\'s State field'
                         + (f', {model.__state__!r}' if getattr(model, '__state__', None) else '; this model has no State'))
    # Leaving a record keeps its unsaved edits apart from it (evlet.unsaved); False keeps the leave prompt.
    from ..unsaved import autosave as keeps_unsaved
    autosave = keeps_unsaved(model)
    # Search also finds records by their title and name.
    search = tuple(dict.fromkeys((*search, *(key for key in ('title', 'name') if key in standard_text))))
    return {'label': label, 'plural': plural, 'description': description, 'title_field': title,
            'list_fields': list(dict.fromkeys(('id', *columns))), 'search_fields': list(search),
            'autosave': autosave,
            **({'board': board} if board else {}),
            # Additive keys: only a model that declares them carries them.
            # Meta.image: the Image field shown as the record's avatar or thumbnail (checked when the class is made).
            **({'image': model.__image__} if getattr(model, '__image__', None) else {}),
            **({'duplicate': False} if not duplicate else {})}


def currency_schema(field):
    """A fixed code as currency; any other source as currency_source, resolved per user by /api/schema."""
    source = field.currency_source() if hasattr(field, 'currency_source') else None
    if source is None:
        return {}
    return {'currency': source['code']} if 'code' in source else {'currency_source': source}


def help_schema(field):
    """help_fields: the fields a reactive help text names ("per {uom}" -> ["uom"]); the browser fills them in."""
    from ..fields import help_references
    try:
        names = help_references(field.help_text)
    except ValueError:
        return {}
    return {'help_fields': list(names)} if names else {}


def field_schema(field):
    result = {**field.metadata(), 'label': field.label or label_for(field.name),
              'help_text': field.help_text, **help_schema(field), **({'tooltip': field.tooltip} if field.tooltip else {}), 'placeholder': field.placeholder,
              **({'suffix': field.suffix} if field.suffix else {}),
              # Integer(grouping=False): shown without thousands separators (display only).
              **({'grouping': False} if getattr(field, 'grouping', True) is False else {}),
              # Decimal(display_scale=2): shown with at most that many places, without trailing zeros (display only).
              **({'display_scale': field.display_scale} if getattr(field, 'display_scale', None) is not None else {}),
              # Forms leave out the standard title and a name no naming fills (evlet/naming.py); responses keep them.
              'hidden': field.hidden or form_hidden(field), 'read_only': field.read_only,
              **({'stored': field.stored} if field.query is not None or not field.stored else {}),
              # derive() or a query works the value out: a form shows it from the server's preview and never sends it.
              **({'calculated': True} if field.derived or field.query is not None else {}),
              # Filled from the linked record when the Link changes, until somebody sets a value.
              **({'fetch': field.fetch} if field.fetch is not None else {}),
              **currency_schema(field),
              **({'versioned': False} if not getattr(field, 'versioned', True) else {}),
              # Duplicate leaves this value out of the new record (display only).
              **({'copy': False} if getattr(field, 'copy', True) is False else {}),
              # Left out of the default list and Table columns (display only).
              **({'column': False} if getattr(field, 'column', True) is False else {}),
              # A new record's form suggests this person's last saved value (GET /api/<model>/remembered).
              **({'remember': True} if getattr(field, 'remember', False) else {}),
              # The list shows a small input for it beside its search and Filter (docs/guides/lists.md).
              **({'standard_filter': True} if getattr(field, 'standard_filter', False) else {}),
              **({'sequence': field.schema()} if field.kind == 'sequence' else {}),
              **({'look': field.look} if getattr(field, 'look', None) else {}),
              # The form paths a Link's Option reads (Ref in where=): the dropdown sends their values (evlet/search.py).
              **({'inputs': list(field.option.refs())} if getattr(field, 'option', None) is not None and field.option.refs() else {}),
              'default_kind': 'none' if field.default is MISSING else 'reference' if isinstance(field.default, Ref) else 'user' if field.default is CurrentUser
              else 'callable' if callable(field.default) else 'static'}
    if result['default_kind'] == 'static':
        value = None if field.default is None else field.validate(field.default)
        result['default'] = field.serialize(value)
    if getattr(field, 'ledger_target', False):
        # A Link to a ledger row shows its plain integer id and is never written by a caller (evlet/ledger.py).
        result.pop('target', None)
        # An id, not a quantity: shown without thousands separators.
        result.update(type='integer', read_only=True, grouping=False)
    return result


def ui_schema(registry):
    # A model with Meta.api = None is left out; "read" is stated so screens offer no writes ("full" is the default).
    api = getattr(registry, 'api', {})
    return {'version': 1, 'ui_version': 1, 'models': [
        {'name': name, **view_for(model),
         'fields': [field_schema(field) for field in model.__app_fields__.values()],
         **({'api': 'read'} if api.get(model) == 'read' else {}), **behavior(model, registry)}
        for name, model in registry.models.items() if api.get(model, 'full') is not None
    ]}


def behavior(model, registry):
    from ..reactivity import plans, serialized, graph, map_filters
    if not getattr(model, '__declaration_mode__', False):
        # A plain model still tells the form which other fields its Link filters read.
        filters = {name: {'filters': map_filters(entry['filters'], serialized)}
                   for name, entry in plans(model).items() if entry.get('filters')}
        return {'behavior': filters} if filters else {}
    nodes, order = ({}, []) if any(child.model is model for child in registry.children) else graph(registry, model)
    fields = plans(model)
    return {'document_version': 1, 'resource': getattr(model, '__resource_id__', registry.name_for(model)),
            'behavior': {name: {key: map_filters(item, serialized) if key == 'filters' else serialized(item)
                                for key, item in entry.items()} for name, entry in fields.items()},
            'order': order, 'sources': source_schema(model)}


def source_schema(model):
    return {name: {key: {'type': field.kind, **({'scale': field.scale} if hasattr(field, 'scale') else {})} for key, field in source.fields.items()}
            for name, source in model.__sources__.items()}

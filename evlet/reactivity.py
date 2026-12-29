"""What a document's values read: Ref defaults, Link filters, fetched copies and query functions, in dependency order."""

from dataclasses import dataclass
from functools import lru_cache

from .declarations import Ref, ref_path


@dataclass(frozen=True)
class Expression:
    """One reference to a field path, as the schema sends it."""
    op: str
    args: tuple


def serialized(value):
    return {'$expr': value.op, 'args': [serialized(item) for item in value.args]} if isinstance(value, Expression) else value


def filter_groups(filters):
    """The groups of a Link's planned filters: a dict is one group, a list holds several (any one may match)."""
    return list(filters) if isinstance(filters, list) else [filters] if filters else []


def map_filters(filters, function):
    """The planned filters with function applied to each value, in the shape they were declared (dict or list)."""
    groups = [{key: function(value) for key, value in group.items()} for group in filter_groups(filters)]
    return groups if isinstance(filters, list) else groups[0]


def filter_inputs(definition, parent, filters):
    """The form paths a Link's planned filters read: a Ref through a Link reads the Link ("item" for "item.unit")."""
    paths = set().union(*(references(value) for group in filter_groups(filters) for value in group.values()))
    return {ref_path(definition, parent, path).form for path in paths}


def references(value):
    if not isinstance(value, Expression):
        return set()
    return {value.args[0]} if value.op == 'ref' else set().union(*(references(arg) for arg in value.args))


class Plans(dict):
    """Per-field plans of a model's app fields. An instance field (x_) has no rules, so it has an empty plan."""

    def __missing__(self, name):
        return {}


@lru_cache(maxsize=512)
def plans(model, parent=None):
    result = Plans()
    fields = model.__app_fields__
    for name, field in fields.items():
        entry = {}
        if isinstance(field.default, Ref):
            entry['default_ref'] = Expression('ref', (field.default.path,))
        if field.filters:
            groups = [{key: Expression('ref', (value.path,)) if isinstance(value, Ref) else value for key, value in group.items()}
                      for group in field.filter_groups]
            entry['filters'] = groups if isinstance(field.filters, list) else groups[0]
        if field.query is not None:
            entry['query'] = True
        if field.fetch is not None:
            entry['fetch'] = field.fetch
        result[name] = entry
    return result


def graph(registry, model):
    """Build a template graph across parent fields and each owned row type: (nodes, order)."""
    nodes, order, _, _ = template(registry, model)
    return nodes, order


@lru_cache(maxsize=512)
def template(registry, model):
    """(nodes, order, inputs, owners) of a document's template graph.

    inputs maps each node to the nodes its value derives from (not those only defaults read).
    """
    nodes, dependencies, inputs, owners = {}, {}, {}, {}
    children = {child.name: child.model for child in registry.children if child.parent is model}
    contexts = [('', model, None)] + [(name + '.', children.get(name, table.child), model) for name, table in model.__tables__.items()]
    for prefix, definition, parent in contexts:
        if prefix:
            # Rows of rows are saved and checked, but only the document and its own rows read queries.
            for child in registry.children:
                if child.parent is definition and (child.model.__sources__ or any(field.query is not None for field in child.model.__app_fields__.values())):
                    raise ValueError(f'{child.model.__name__}: a query reads on the document or on the rows of its own Tables, not deeper; '
                                     'set the value in derive() instead')
        for name, source in definition.__sources__.items():
            nodes[prefix + name] = {'source': True}
            paths = {value.path for value in source.filters.values() if isinstance(value, Ref)} | set(getattr(source.target, '__depends__', ()))
            dependencies[prefix + name] = {path[7:] if path.startswith('parent.') and parent else prefix + path.replace('.*.', '.') for path in paths}
            inputs[prefix + name] = dependencies[prefix + name]
            owners[prefix + name] = definition
        for name, field in definition.__app_fields__.items():
            owners[prefix + name] = definition
            entry = plans(definition, parent)[name]
            nodes[prefix + name] = entry
            paths = set().union(*(references(value) for key, value in entry.items() if key != 'filters'))
            paths |= filter_inputs(definition, parent, entry.get('filters'))
            paths |= set(getattr(field.query, '__depends__', ()))
            if field.fetch: paths.add(field.fetch.split('.')[0])
            values = set(getattr(field.query, '__depends__', ()))
            if field.fetch: values.add(field.fetch.split('.')[0])

            def keys(paths):
                deps = set()
                for path in paths:
                    path = path.replace('.*.', '.')
                    # A prompt's source is the record of whichever action returns it, read as the prompt runs.
                    if path.startswith('source.') and (getattr(model, '__source__', None) is not None or getattr(model, '__transient__', False)):
                        if getattr(model, '__source__', None) is not None and path[7:] not in model.__source__.__declared_fields__:
                            raise ValueError('Unknown source field: ' + path)
                        continue
                    if not prefix and path in model.__tables__:
                        continue
                    deps.add(path[7:] if path.startswith('parent.') and parent else prefix + path)
                return deps
            dependencies[prefix + name], inputs[prefix + name] = keys(paths), keys(values)

    def resolve(key, deps):
        resolved = set()
        for dependency in deps:
            owner_path, _, member = dependency.rpartition('.')
            if owner_path in nodes and nodes[owner_path].get('source'):
                source = owners[owner_path].__sources__[owner_path.split('.')[-1]]
                if member not in source.fields: raise ValueError(f'{model.__name__}.{key}: unknown query output {dependency}')
                dependency = owner_path
            if dependency not in nodes:
                raise ValueError(f'{model.__name__}.{key}: unknown dependency {dependency}')
            resolved.add(dependency)
        return resolved
    dependencies = {key: resolve(key, deps) for key, deps in dependencies.items()}
    inputs = {key: frozenset(resolve(key, deps)) for key, deps in inputs.items()}
    visited, active, order = set(), set(), []
    def visit(key):
        if key in active:
            raise ValueError(f'{model.__name__}: circular field dependency at {key}')
        if key in visited: return
        active.add(key)
        for dependency in sorted(dependencies[key]):
            # Defaults do not write values; only queries form value cycles.
            if nodes[dependency].get('source') or nodes[dependency].get('query'):
                visit(dependency)
        active.remove(key)
        visited.add(key)
        order.append(key)
    for key in nodes: visit(key)
    return nodes, order, inputs, owners

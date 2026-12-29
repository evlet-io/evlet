# Models

A model is a Python class. Its fields define the database table, the validation, the HTTP
API and the generated screens. There is no separate schema file, form template or frontend
model map.

```python
from evlet import Application, Currency, Database, Link, Model, Registry, Text

class Customer(Model):
    company = Text(required=True)

class Invoice(Model):
    customer = Link(Customer, required=True)
    reference = Text(required=True, unique=True)
    total = Currency(required=True, minimum="0.01")

database = Database(".data/example.sqlite3", Registry(Customer, Invoice))
database.initialize()

with database.transaction() as transaction:
    customer = transaction.create(Customer, company="Acme")
    invoice = transaction.create(Invoice, customer=customer.id, reference="INV-001", total="100.10")

assert database.get(Invoice, invoice.id).to_dict()["total"] == "100.10"
app = Application(database)  # configure LocalAuth before serving protected records over HTTP
```

- A `Registry` lists the models an application exposes. Nothing is registered implicitly.
- A transaction commits on success and rolls back as a whole on failure.
- `Currency` values are exact decimal strings, never floats.
- `Link` is a real SQLite foreign key. Every record has a server-made `id`, a `name` and a
  `title` ([models and records](../reference/models.md)).
- In an app package, models live in `models/` and are discovered; you do not build the
  registry yourself ([the app layout](../reference/app-layout.md)).

## Where to read more

| Topic | Page |
| --- | --- |
| Field types and their keywords | [Fields](../reference/fields.md) |
| `Meta` options: labels, lists, search, layout | [Model Meta options](../reference/model-meta.md) |
| Ids, names, titles, record times, abstract models, indexes | [Models and records](../reference/models.md) |
| Typed queries from Python | [Queries](../reference/queries.md) |
| Totals and other derived values | [Calculations](calculations.md) |
| Checks | [Validation](../guides/validation.md) |
| States, moves and locks | [Documents and states](documents-and-states.md) |
| Who may read and write | [Permissions](permissions.md) |
| Schema changes | [Migrations](../reference/migrations.md) |

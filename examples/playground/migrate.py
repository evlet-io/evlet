"""Explicitly upgrade the configured Playground database."""

from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3

from evlet import (AddField, AddIndex, AlterField, Boolean, CreateModel, State, Currency, Database, Date, DateTime, Decimal, Image, Integer,
                   Link, LongText, Migration, Model, Percent, Recompute, Registry, RenameField, RetireField, RichText, RunData, Select, Text, qb)
from .items import core_fields, item_fields
from .models import Customer, Invoice, registry

migrations = [Migration('0001_model_engine',
    AddField('customer', 'active', Boolean(required=True, default=True)),
    AddField('customer', 'notes', LongText()),
    AddField('invoice', 'posting_date', Date()),
    AddField('invoice', 'status', Select(['draft', 'sent'], required=True, default='draft')),
    AddField('invoice', 'tax_rate', Decimal(scale=4, minimum='0', maximum='100', default='0.0000')),
    AddField('payment', 'received_at', DateTime()),
)]


class Project(Model):
    """Frozen creation schema for the first Project table."""
    name = Text(required=True, max_length=120)
    customer = Link(Customer)
    status = Select(['planned', 'active', 'done'], required=True, default='planned')
    budget = Currency(minimum='0', default='0.00')
    progress = Integer(minimum=0, maximum=100, default=0)
    starts_on = Date()
    notes = LongText()


migrations.append(Migration('0002_projects', CreateModel(Project)))


class ProjectTask(Model):
    project = Link(Project, required=True, index=True)
    title = Text(required=True, max_length=160)
    done = Boolean(required=True, default=False)


migrations.append(Migration('0003_project_tasks', CreateModel(ProjectTask)))

# Currency sources: the customer's currency for invoices, the payment's own currency.
migrations.append(Migration('0004_currencies',
    AddField('customer', 'currency', Select(['AED', 'SAR', 'USD', 'EUR', 'INR'], required=True, default='AED')),
    AddField('payment', 'currency', Select(['AED', 'SAR', 'USD', 'EUR', 'INR'], required=True, default='AED')),
))


# Items: about 200 fields and two child tables (examples/playground/items.py), frozen here.
FrozenItem = type('Item', (Model,), {'__module__': __name__, **core_fields(), **item_fields(), 'default_customer': Link(Customer)})


class Price(Model):
    storage_name = 'item_prices'
    evlet_owner = Link(FrozenItem, required=True, index=True)
    evlet_position = Integer(required=True, default=0)
    price_list = Select(['standard selling', 'wholesale', 'export', 'standard buying'], required=True, default='standard selling')
    customer = Link(Customer)
    currency = Select(['AED', 'SAR', 'USD', 'EUR', 'INR'], required=True, default='AED')
    rate = Currency(minimum='0', default='0.00')
    min_qty = Integer(minimum=0, default=0)
    valid_from = Date()


class Barcode(Model):
    storage_name = 'item_barcodes'
    evlet_owner = Link(FrozenItem, required=True, index=True)
    evlet_position = Integer(required=True, default=0)
    barcode = Text(required=True, max_length=40)
    barcode_type = Select(['EAN', 'UPC', 'Code 128'], default='EAN')


migrations.append(Migration('0005_items', CreateModel(FrozenItem), CreateModel(Price), CreateModel(Barcode)))


# Invoice numbers from the naming series (Invoice.Meta.naming). Invoices saved before this keep an empty number.
migrations.append(Migration('0006_invoice_number', AddField('invoice', 'number', Text(unique=True, max_length=40))))


class Employee(Model):
    """Frozen creation schema for the team demo."""
    name = Text(required=True, max_length=120)
    email = Text(max_length=254)
    reports_to = Link('employee', index=True)


# The frozen model is in no registry, so its Link to itself names the class directly.
Employee.__fields__['reports_to'].target = Employee
migrations.append(Migration('0007_employees', CreateModel(Employee)))


def invoice_numbers_become_names(session):
    """Records have a standard name now: invoice numbers move into it and their counters follow."""
    session.add_standard_columns(session.registry.models['invoice'])
    session.connection.execute('UPDATE invoice SET "name" = "number" WHERE "name" IS NULL AND "number" IS NOT NULL')
    found = session.connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'evlet_sequence'" if isinstance(session.connection, sqlite3.Connection)
                                       else "SELECT to_regclass('evlet_sequence')").fetchone()
    if found and found[0]:
        session.connection.execute("UPDATE evlet_sequence SET field = 'name' WHERE model = 'invoice' AND field = 'number'")


# Record identity: `name` is the standard record name, so the customer's, project's and employee's own
# fields move aside (the project's becomes its declared title) and invoice numbers become names.
migrations.append(Migration('0008_record_names',
    RenameField('customer', 'name', 'customer_name'),
    RenameField('project', 'name', 'title'),
    RenameField('employee', 'name', 'full_name'),
    RetireField('invoice', 'number'),
    RunData(invoice_numbers_become_names),
))



class LedgerEntry(Model):
    """Frozen creation schema for the ledger written by Post to ledger."""
    invoice = Link(Invoice, required=True, index=True)
    customer = Link(Customer, required=True)
    posting_date = Date(required=True)
    amount = Currency(required=True)
    memo = Text(max_length=120)


migrations.append(Migration('0009_ledger', CreateModel(LedgerEntry)))

# Invoice.project: a Link whose filters read the invoice's customer (Ref('customer')).
migrations.append(Migration('0010_invoice_project', AddField('invoice', 'project', Link(Project))))

# Rich text: a project's brief (docs/internal/rich-text.md).
migrations.append(Migration('0011_project_brief', AddField('project', 'brief', RichText(label='Brief'))))

class NothingPaidYet(Recompute):
    """Sets each saved invoice's payment status, when nothing had been paid on any of them.

    It was a Recompute before 0.7 took formulas out. Being one keeps the migration's checksum, so databases that ran
    it still match."""
    def apply(self, connection):
        connection.run(qb.update('invoice', payment_status='unpaid').where(payment_status=None))


# What has been paid on an invoice, and the payment status that follows from it (the header badge).
migrations.append(Migration('0012_invoice_payment_status',
    AddField('invoice', 'amount_paid', Currency(minimum='0', default='0.00')),
    AddField('invoice', 'payment_status', Select(['unpaid', 'partly_paid', 'paid'])),
    NothingPaidYet('invoice', ('payment_status',)),
))


class PointMove(Model):
    """Frozen creation schema of the customer points ledger."""
    customer = Link(Customer, required=True)
    on_date = Date(required=True)
    reason = Text(default='', max_length=120)
    points = Integer(required=True)

    class Meta:
        ledger = True
        append_only = True
        timestamps = 'created'
        indexes = [('customer', 'on_date')]


class PointBalance(Model):
    """Frozen creation schema of the customer points totals."""
    customer = Link(Customer, required=True)
    points = Integer(required=True, default=0)

    class Meta:
        ledger = True
        timestamps = 'modified'
        indexes = [(('customer',), {'unique': True})]


# Customer points: an append-only ledger and its balance cache (docs/guides/ledger.md).
migrations.append(Migration('0013_points', CreateModel(PointMove), CreateModel(PointBalance)))

# Open tasks of a project: a Meta.indexes entry on a normal model.
migrations.append(Migration('0014_project_task_index', AddIndex('projecttask', ('project', 'done'))))



class Recognition(Model):
    """Frozen creation schema of the employee recognition ledger."""
    employee = Link(Employee, required=True)
    on_date = Date(required=True)
    reason = Text(default='', max_length=120)
    points = Integer(required=True)

    class Meta:
        ledger = True
        append_only = True
        timestamps = 'created'
        indexes = [('employee', 'on_date')]


# Employee recognition points, written by the Recognise action through self.context.session.
migrations.append(Migration('0015_recognition', CreateModel(Recognition)))


class EmployeeSkill(Model):
    """Frozen creation schema of an employee's Skills table."""
    storage_name = 'employee_skills'
    evlet_owner = Link(Employee, required=True, index=True)
    evlet_position = Integer(required=True, default=0)
    skill = Text(required=True, max_length=80)
    level = Select(['learning', 'practised', 'expert'], required=True, default='practised')


# An employee's department and skills, shown by the declared record layout (Employee.Meta.layout).
migrations.append(Migration('0016_employee_profile',
    AddField('employee', 'department', Select(['sales', 'finance', 'operations', 'people'])),
    CreateModel(EmployeeSkill),
))


class EmployeeSkillLevel(Model):
    """Frozen creation schema of an employee's Skill levels table, which Employee.derive fills."""
    storage_name = 'employee_skill_levels'
    evlet_owner = Link(Employee, required=True, index=True)
    evlet_position = Integer(required=True, default=0)
    level = Select(['learning', 'practised', 'expert'])
    skills = Integer(default=0)


# Skill counts that Employee.derive sets on every save; saved employees get them when next saved.
migrations.append(Migration('0017_employee_skill_levels',
    AddField('employee', 'skill_count', Integer()),
    CreateModel(EmployeeSkillLevel),
))


# A photo for each item (Item.Meta.image shows it as the record's avatar). Existing items start without one.
migrations.append(Migration('0018_item_photo', AddField('item', 'photo', Image())))


# Customers and payments may be in KWD (3 decimal places) or the demo's 5-place credit unit XCR.
migrations.append(Migration('0019_more_currencies',
    AlterField('customer', 'currency', Select(['AED', 'SAR', 'USD', 'EUR', 'INR', 'KWD', 'XCR'], required=True, default='AED')),
    AlterField('payment', 'currency', Select(['AED', 'SAR', 'USD', 'EUR', 'INR', 'KWD', 'XCR'], required=True, default='AED')),
))

# Project Start and Complete became rules of a State (0.4.6): the column and its values stay as they are.
migrations.append(Migration('0020_project_state', AlterField('project', 'status', State(
    State.Step('planned', 'Planned'), State.Step('active', 'Active', color='blue'), State.Step('done', 'Done', color='green', lock=True)))))

# A State field is always named docstate: the column and its values move, and so do the Controls
# overrides and workspace shortcuts that named project.status.
migrations.append(Migration('0021_project_docstate', RenameField('project', 'status', 'docstate')))



def legacy_registry():
    """Frozen Milestone 1 definitions used only to validate a legacy baseline."""
    class Customer(Model):
        name = Text(required=True, max_length=120)
        email = Text(max_length=254)
    class Invoice(Model):
        customer = Link(Customer, required=True)
        reference = Text(required=True, unique=True, max_length=40)
        total = Currency(required=True, minimum='0.01')
    class Payment(Model):
        invoice = Link(Invoice, required=True)
        reference = Text(required=True, unique=True, max_length=40)
        amount = Currency(required=True, minimum='0.01')
    return Registry(Customer, Invoice, Payment)


class ExpenseRecord(Model):
    """Frozen creation schema of an expense claim."""
    storage_name = 'expense'
    title = Text(required=True, max_length=120)
    amount = Currency(minimum='0', default='0.00')
    payment = Select(['cash', 'card', 'split'], required=True, default='cash')
    card_last4 = Text(max_length=4)
    split_total = Currency()


class ExpenseSplitRow(Model):
    """Frozen creation schema of an expense's Split between table."""
    storage_name = 'expense_splits'
    evlet_owner = Link(ExpenseRecord, required=True, index=True)
    evlet_position = Integer(required=True, default=0)
    person = Text(required=True, max_length=80)
    amount = Currency(minimum='0', default='0.00')


class ExpenseReceiptRow(Model):
    """Frozen creation schema of an expense's Receipts table."""
    storage_name = 'expense_receipts'
    evlet_owner = Link(ExpenseRecord, required=True, index=True)
    evlet_position = Integer(required=True, default=0)
    reference = Text(required=True, max_length=40)
    note = Text(max_length=120)


# Expense claims, with the people a split payment is shared between and the receipts.
migrations.append(Migration('0022_expenses', CreateModel(ExpenseRecord), CreateModel(ExpenseSplitRow), CreateModel(ExpenseReceiptRow)))


class QuoteRecord(Model):
    """Frozen creation schema of a quote."""
    storage_name = 'quote'
    title = Text(required=True, max_length=120)
    customer = Link('customer', required=True)
    valid_until = Date()
    discount_percent = Percent(minimum='0', maximum='100', default='0')
    net_total = Currency()
    discount = Currency()
    grand_total = Currency()
    docstate = State(State.Step('draft'), State.Step('sent', lock=True), State.Step('accepted', final=True), State.Step('declined', final=True))


class QuoteLineRow(Model):
    """Frozen creation schema of a quote's lines."""
    storage_name = 'quote_lines'
    evlet_owner = Link(QuoteRecord, required=True, index=True)
    evlet_position = Integer(required=True, default=0)
    description = Text(required=True, max_length=160)
    qty = Decimal(scale=2, minimum='0.01', default='1')
    rate = Currency(minimum='0', default='0.00')
    amount = Currency()


# Quotes, the model behind the page at /quotes (quotes.py).
migrations.append(Migration('0023_quotes', CreateModel(QuoteRecord), CreateModel(QuoteLineRow)))


def configured_database():
    path = os.environ.get('EVLET_DATABASE', str(Path(__file__).parent / '.data' / 'playground.sqlite3'))
    return Database(path, registry, migrations=migrations)


def upgrade(path):
    path = Path(path)
    if path.exists():
        backup = path.with_name(path.name + '.' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.backup')
        with sqlite3.connect(path) as source, sqlite3.connect(backup) as target:
            source.backup(target)
            has_metadata = source.execute("SELECT 1 FROM sqlite_master WHERE name = 'evlet_schema'").fetchone()
            has_records = source.execute("SELECT 1 FROM sqlite_master WHERE name = 'customer'").fetchone()
        print(f'Backup: {backup}')
        if has_records and not has_metadata:
            Database(path, legacy_registry()).initialize()
    applied = Database(path, registry).migrate(migrations)
    print('Applied: ' + ', '.join(applied) if applied else 'Schema is current.')


def main():
    database = configured_database()
    try:
        upgrade(database.path)
    finally:
        database.close()


if __name__ == '__main__':
    main()

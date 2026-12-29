"""testCRM: organizations, contacts, leads, deals with lines, products, tasks and bookings.

Everything the app shows comes from these models: lists, boards, record views, line tables,
moves, actions, related records, files and measures. Amounts are AED with UAE VAT at 5%.

Roles: admin manages everything. Sales people use the editor role: they see and change only
the deals they own and never see a deal's internal notes. Viewers read, without internal notes.
"""
from datetime import datetime, timedelta
from decimal import Decimal as Whole, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from evlet import (Attachments, Boolean, Child, Count, Currency, CurrentUser, Date, Decimal, Duration, Email,
                   Integer, Activity, Link, LongText, Mail, Main, Model, Percent, Phone, AnyLink, Related, Rule,
                   Select, Sequence, State, Sum, Table, Tags, Text, Time, URL, ValidationError, action, depends, release, state, validate)
from evlet.calc import F, has_value, is_empty, month_start

EVERYTHING = Rule(('read', 'create', 'update', 'delete'))
READ = Rule(('read',))

INDUSTRIES = ('Trading', 'Manufacturing', 'Logistics', 'Fit-out', 'Healthcare', 'Construction', 'FMCG', 'Retail', 'Services')
EMIRATES = ('Abu Dhabi', 'Dubai', 'Sharjah', 'Ajman', 'Umm Al Quwain', 'Ras Al Khaimah', 'Fujairah')
# How likely a deal at each stage is to be won, in percent.
PROBABILITY = {'won': 100, 'negotiation': 75, 'proposal': 50, 'qualified': 25, 'lead': 10}
SOURCES = ('Referral', 'Website', 'LinkedIn', 'Event', 'Google Ads', 'Cold call', 'Partner')


class Organization(Model):
    """A company we sell to. Winning its first deal makes it a customer."""
    permissions = {'admin': EVERYTHING, 'editor': Rule(('read', 'create', 'update')), 'viewer': READ}
    title = Text(required=True, max_length=160, label='Company name')
    industry = Select(INDUSTRIES)
    emirate = Select(EMIRATES, default='Dubai')
    website = URL()
    phone = Phone()
    # The 15-digit UAE VAT registration number (TRN).
    trn = Text(max_length=15, label='TRN')
    payment_days = Integer(default=30, minimum=0, maximum=180)
    status = Select(('prospect', 'customer'), default='prospect')
    customer_since = Date()
    tags = Tags()

    class Meta:
        list_fields = ('title', 'industry', 'emirate', 'status', 'customer_since', 'phone')
        search_fields = ('title', 'trn')
        key_fields = ('status', 'emirate', 'industry', 'payment_days')
        layout = (('Company', ('title', 'industry', 'emirate', 'website', 'phone', 'trn')),
                  ('Account', ('status', 'customer_since', 'payment_days', 'tags')))
        relations = (Related('deal', 'organization', label='Deals', limit=10, order=('-id',)),
                     Related('contact', 'organization', label='People', limit=10, order=('full_name',)))
        measures = {
            'deals': Count('deal', link='organization'),
            'won_value': Sum('total', model='deal', link='organization', where=F('docstate') == 'won'),
            'customers': Count(where=F('status') == 'customer'),
        }
        attachments = Attachments(max_files=10)


class Contact(Model):
    """A person at an organization."""
    permissions = {'admin': EVERYTHING, 'editor': Rule(('read', 'create', 'update')), 'viewer': READ}
    full_name = Text(required=True, max_length=120)
    job_title = Text(max_length=120)
    organization = Link(Organization, index=True)
    email = Email()
    phone = Phone()
    # Read through the organization link, so the list shows where the person sits.
    emirate = Select(EMIRATES, fetch='organization.emirate', read_only=True)

    class Meta:
        title_field = 'full_name'
        list_fields = ('full_name', 'job_title', 'organization', 'email', 'phone')
        search_fields = ('full_name', 'email')
        key_fields = ('organization', 'job_title', 'email', 'phone')
        # Emails with this person, from a salesperson's own mailbox, land in the Activity tab.
        activity = Activity()
        mail = Mail(match=('email',), kind='contact')


class Product(Model):
    """What we sell. Only an administrator changes prices."""
    permissions = {'admin': EVERYTHING, 'editor': READ, 'viewer': READ}
    title = Text(required=True, max_length=120, label='Product name')
    code = Text(required=True, unique=True, max_length=20)
    kind = Select(('licence', 'service', 'subscription'), default='service')
    price = Currency(default=0, minimum=0)
    taxable = Boolean(default=True)
    active = Boolean(default=True)

    class Meta:
        list_fields = ('code', 'title', 'kind', 'price', 'active')
        search_fields = ('title', 'code')


class Booking(Model):
    """Won business: one row per won deal, posted by the deal's @release hook when it is won. Reopening or
    voiding the deal posts a reversing row (@release.exit), so the bookings add up to the business we still have."""
    permissions = {'admin': READ, 'editor': READ, 'viewer': READ}
    organization = Link(Organization)
    owner = Text(default='')
    amount = Currency(required=True)
    booked_on = Date()
    memo = Text(default='')
    source = AnyLink(index=True)
    reversal = Boolean(default=False)

    class Meta:
        api = 'read'
        list_fields = ('booked_on', 'organization', 'owner', 'amount', 'memo', 'reversal')
        measures = {'booked': Sum('amount')}


class Deal(Model):
    """A sales opportunity, from first contact to won or lost."""
    permissions = {
        'admin': Rule(('read', 'create', 'update', 'delete')),
        # Sales people own their deals: they see only those, and never the internal notes.
        'editor': Rule(('read', 'create', 'update'), scope=lambda user: {'owner': user.username},
                       read_fields=('number', 'title', 'organization', 'contact', 'owner', 'lead_source', 'expected_close',
                                    'docstate', 'probability', 'payment_days', 'vat_rate', 'lost_reason', 'next_step',
                                    'follow_up_on', 'won_on', 'tags', 'subtotal', 'vat_total', 'total',
                                    'recurring_total', 'line_count', 'weighted', 'payment_expected', 'days_to_close'),
                       write_fields=('title', 'organization', 'contact', 'owner', 'lead_source', 'expected_close',
                                     'payment_days', 'vat_rate', 'lost_reason', 'next_step', 'tags')),
        'viewer': Rule(('read',), read_fields=('number', 'title', 'organization', 'contact', 'owner', 'lead_source',
                                               'expected_close', 'docstate', 'probability', 'vat_rate', 'subtotal', 'vat_total',
                                               'total', 'weighted', 'won_on', 'lost_reason')),
    }

    # DL-2026-0001, counted per year from the day the deal is created. Only the engine writes it.
    number = Sequence('DL-{year}-{n:04}')
    title = Text(required=True, max_length=160)
    organization = Link(Organization, required=True)
    contact = Link(Contact)
    # The username of the sales person who owns the deal; whoever creates it, unless they name someone.
    owner = Text(required=True, default=CurrentUser, max_length=60)
    lead_source = Select(SOURCES, label='Source')
    expected_close = Date()
    docstate = State(
        State.Step('lead', 'Lead'),
        State.Step('qualified', 'Qualified'),
        State.Step('proposal', 'Proposal'),
        State.Step('negotiation', 'Negotiation'),
        State.Step('won', 'Won', color='green', lock=True, release=True),
        State.Step('lost', 'Lost', color='slate', lock=True),
        State.Step('void', 'Void', color='rose', lock=True, final=True),
        rules=(
            State.Move('lead', 'qualified', 'Qualify', key='qualified', primary=True),
            State.Move('qualified', 'proposal', 'Send proposal', key='proposal', when=F('total') > 0),
            State.Move('proposal', 'negotiation', 'Negotiate', key='negotiation'),
            State.Move(('proposal', 'negotiation'), 'won', 'Mark won', key='won', when=(F('total') > 0) & has_value(F('contact'))),
            State.Move(('lead', 'qualified', 'proposal', 'negotiation'), 'lost', 'Mark lost', key='lost', ask=('lost_reason',)),
            State.Move('lost', 'lead', 'Reopen', key='lead', by=('admin',)),
            State.Move('won', 'negotiation', 'Reopen', key='reopen', by=('admin',), remark='required'),
            State.Move('won', 'void', 'Void', key='void', by=('admin',), remark='required'),
        ), show='bar', label='Stage')  # docstate shows as "Status" unless it has a label
    # A won deal that has to change is reopened with a remark: its postings are reversed and it is won again later.
    probability = Percent(derived=True)
    # Copied from the organization when it is picked; the user may change it.
    payment_days = Integer(fetch='organization.payment_days', minimum=0, maximum=180)
    vat_rate = Percent(default=5)
    # Required once the deal is lost and still editable after it is locked. Mark lost asks for it.
    lost_reason = Text(versioned=False, max_length=200)
    next_step = Text(max_length=200, versioned=False)
    follow_up_on = Date()
    won_on = Date()
    tags = Tags()
    internal_notes = LongText()

    class Line(Child):
        product = Link(Product)
        # Copied from the product when it is picked; the user may change all three.
        description = Text(fetch='product.title', max_length=200)
        rate = Currency(fetch='product.price', minimum=0)
        taxable = Boolean(fetch='product.taxable')
        qty = Decimal(scale=2, default=1, minimum=0)
        discount = Percent(default=0)
        recurring = Boolean(default=False)
        amount = Currency(derived=True)
        vat = Currency(derived=True)

    # Up to 1,000 lines. Clients send only what changed: {"create": [...], "update": [...], "delete": [...], "order": [...]}.
    # sums= adds the two columns up in the table's last line.
    lines = Table(Line, max_rows=1000, sums=('amount', 'vat'))
    subtotal = Currency(derived=True)
    vat_total = Currency(derived=True)
    total = Currency(derived=True)
    recurring_total = Currency(derived=True)
    line_count = Integer(derived=True)
    # The forecast in whole dirhams.
    weighted = Currency(derived=True, label='Weighted value')
    # When the customer should pay, once the deal is won.
    payment_expected = Date(derived=True)

    @depends('expected_close')
    def until_close(self):
        return (self.expected_close - today_in_dubai()).days
    # Not stored: always counted from today.
    days_to_close = Integer(stored=False, query=until_close)

    def derive(self):
        """The totals, on every preview and save. Amounts round half up to fils as they are set."""
        self.probability = PROBABILITY.get(self.docstate, 0)
        for line in self.lines:
            line.amount = (line.qty or 0) * (line.rate or 0) * (100 - (line.discount or 0)) / 100
            line.vat = line.amount * (self.vat_rate or 0) / 100 if line.taxable else 0
        self.subtotal = sum(line.amount for line in self.lines)
        self.vat_total = sum(line.vat for line in self.lines)
        self.total = self.subtotal + self.vat_total
        self.recurring_total = sum(line.amount for line in self.lines if line.recurring)
        self.line_count = len(self.lines)
        self.weighted = (self.total * self.probability / 100).quantize(Whole('1'), ROUND_HALF_UP)
        self.payment_expected = None if self.won_on is None else self.won_on + timedelta(days=self.payment_days or 0)

    @validate
    def say_why_it_was_lost(self):
        if self.docstate == 'lost' and not self.lost_reason:
            raise ValidationError({'lost_reason': 'This field is required'})

    @state.exit('lost')
    def forget_why_it_was_lost(self):
        self.lost_reason = None

    class Meta:
        title_field = 'title'
        list_fields = ('number', 'title', 'organization', 'owner', 'docstate', 'total', 'expected_close')
        board = 'docstate'
        search_fields = ('title', 'number')
        key_fields = ('organization', 'contact', 'total', 'expected_close', 'owner')
        layout = (Main(('number', 'title', 'organization', 'contact', 'owner', 'lead_source', 'tags'), title='Deal'), Main('lines'),
                  ('Forecast', ('docstate', 'probability', 'expected_close', 'days_to_close', 'weighted', 'lost_reason')),
                  ('Amounts', ('subtotal', 'vat_total', 'total', 'recurring_total', 'line_count')),
                  ('Terms', ('payment_days', 'vat_rate', 'next_step', 'follow_up_on', 'won_on', 'payment_expected')),
                  ('Internal', ('internal_notes',)))
        relations = (Related('task', 'deal', label='Tasks', limit=10, order=('due_on',)),)
        measures = {
            'pipeline': Sum('total', where=(F('docstate') != 'won') & (F('docstate') != 'lost') & (F('docstate') != 'void')),
            'won': Sum('total', where=F('docstate') == 'won'),
            'won_this_month': Sum('total', where=(F('docstate') == 'won') & (F('won_on') >= month_start())),
            'deals': Count(),
            'open_tasks': Count('task', link='deal', where=F('done') == False),  # noqa: E712
        }
        attachments = Attachments(max_files=10, max_size=1_048_576)

    @state('won')
    def on_won(self):
        """Winning a deal dates it, makes the organization a customer and books a kick-off."""
        won_on = today_in_dubai()
        self.won_on = won_on
        self.next_step = 'Kick-off meeting'
        organization = self.context.get(Organization, self.organization)
        if organization.status != 'customer':
            self.context.update(Organization, self.organization, status='customer', customer_since=won_on)
        self.context.create(Task, title=f'Kick-off: {self.title}', kind='meeting', deal=self.id, contact=self.contact,
                            assignee=self.owner, due_on=won_on + timedelta(days=7))

    @action('Schedule follow up', inputs={'due_on': Date(required=True), 'note': Text(required=True, max_length=200)},
            available_when=(F('docstate') != 'won') & (F('docstate') != 'lost') & (F('docstate') != 'void'))
    def schedule_follow_up(self, due_on, note):
        """Sets the next step and adds a call task for the owner."""
        self.next_step = note
        self.follow_up_on = due_on
        self.context.create(Task, title=note, kind='call', deal=self.id, contact=self.contact, assignee=self.owner,
                            due_on=due_on)

    def booking(self):
        return {'organization': self.organization, 'owner': self.owner, 'amount': self.total, 'booked_on': self.won_on,
                'memo': f'{self.number} {self.title}', 'source': ('deal', self.id)}

    @release
    def book(self):
        """Winning the deal books it, in the move's transaction."""
        self.context.session.create(Booking, **self.booking())

    @release.exit
    def unbook(self):
        """Reopening or voiding a won deal books the reversal."""
        booking = self.booking()
        self.context.session.create(Booking, **{**booking, 'amount': -booking['amount'], 'reversal': True})


class Task(Model):
    """Something to do, usually for a deal."""
    permissions = {'admin': EVERYTHING, 'editor': EVERYTHING, 'viewer': READ}
    title = Text(required=True, max_length=200)
    kind = Select(('call', 'email', 'meeting', 'todo'), default='todo')
    assignee = Text(max_length=60)
    due_on = Date()
    at = Time(label='Time')
    length = Duration()
    done = Boolean(default=False)
    deal = Link(Deal, index=True)
    contact = Link(Contact)

    @depends('done')
    def past_due(self):
        return not self.done and self.due_on is not None and self.due_on < today_in_dubai()
    overdue = Boolean(stored=False, query=past_due)

    class Meta:
        title_field = 'title'
        list_fields = ('title', 'kind', 'assignee', 'due_on', 'done', 'deal')
        search_fields = ('title', 'assignee')
        key_fields = ('deal', 'due_on', 'assignee', 'done')


class Lead(Model):
    """Someone who might buy. A qualified lead is converted into an organization, a contact and a deal."""
    permissions = {'admin': EVERYTHING, 'editor': Rule(('read', 'create', 'update')), 'viewer': READ}
    full_name = Text(required=True, max_length=120)
    company = Text(required=True, max_length=160)
    email = Email()
    phone = Phone()
    lead_source = Select(SOURCES, label='Source')
    score = Integer(default=50, minimum=0, maximum=100)
    owner = Text(default=CurrentUser, max_length=60)
    docstate = State(
        State.Step('new'),
        State.Step('qualified'),
        State.Step('lost', lock=True),
        rules=(
            State.Move('new', 'qualified', 'Qualify', key='qualified', when=F('score') >= 40),
            State.Move(('new', 'qualified'), 'lost', 'Mark lost', key='lost', ask=('lost_reason',)),
            State.Move('lost', 'new', 'Reopen', key='new'),
        ))
    # Mark lost asks for the reason: the move carries it and checks it in the same transaction.
    lost_reason = Text(versioned=False, max_length=200)
    deal = Link(Deal)

    @validate
    def say_why_it_was_lost(self):
        if self.docstate == 'lost' and not self.lost_reason:
            raise ValidationError({'lost_reason': 'This field is required'})

    class Meta:
        title_field = 'full_name'
        list_fields = ('full_name', 'company', 'lead_source', 'score', 'owner', 'docstate')
        board = 'docstate'
        search_fields = ('full_name', 'company', 'email')
        key_fields = ('company', 'score', 'owner', 'lead_source')
        mail = Mail(match=('email',), kind='lead')

    @action('Convert to deal', inputs={'title': Text(required=True, max_length=160), 'expected_close': Date()},
            available_when=(F('docstate') == 'qualified') & is_empty(F('deal')))
    def convert(self, title, expected_close):
        """Creates the organization, the contact and a deal at qualified, and links the deal here."""
        organization = self.context.create(Organization, title=self.company, phone=self.phone, tags=['From lead'])
        contact = self.context.create(Contact, full_name=self.full_name, organization=organization['id'], email=self.email,
                                      phone=self.phone)
        deal = self.context.create(Deal, title=title, organization=organization['id'], contact=contact['id'],
                                   owner=self.owner or self.context.user.username, lead_source=self.lead_source,
                                   expected_close=expected_close)
        self.context.move(Deal, deal['id'], 'qualified')
        self.deal = deal['id']


def today_in_dubai():
    return datetime.now(ZoneInfo('Asia/Dubai')).date()

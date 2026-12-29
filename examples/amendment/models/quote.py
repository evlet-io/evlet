"""A quote with its totals in derive(): plain Python the server runs for previews and saves alike."""
from datetime import timedelta
from decimal import Decimal as D

from evlet import (Model, Child, Table, Decimal, Currency, Boolean, Text, Rule, Link, Date, Integer, Percent, Tags,
                   State, Sequence, AnyLink, action, release, state, Count, Sum, Activity)
from evlet.calc import F
from amendment.models.masters import Company


class SalesLedger(Model):
    """Won business, one row per won quote, posted by the Quote's @release hook. People only read it."""
    class Meta:
        api = 'read'

    permissions = {'admin': Rule(('read',)), 'editor': Rule(('read',)), 'viewer': Rule(())}
    company = Link(Company)
    amount = Currency(required=True)
    memo = Text(default='')
    # The quote that posted the row, indexed to find a quote's rows.
    source = AnyLink(index=True)


class Quote(Model):
    class Meta:
        # Totals a quote list can show: GET /api/quote/measures, or /api/quote/aggregate to group them.
        measures = {
            'open_total': Sum('grand_total', where=F('docstate') == 'sent'),
            'won_total': Sum('grand_total', where=F('docstate') == 'won'),
            'quotes': Count(),
        }
        # Shown beside the quote.
        key_fields = ('company', 'docstate', 'payable', 'valid_until')
        # A quote has a State, so it keeps an activity anyway; tamper_evident also chains each entry's hash
        # (GET or POST /api/quote/{id}/activity; evlet activity verify <instance> checks the chains).
        activity = Activity(tamper_evident=True)

    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')),
                   'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}
    title = Text(required=True)
    # The stage (docstate) changes only through its rules. Sent, won and lost quotes are locked against ordinary
    # edits; a won quote is final and a release (it posts to the sales ledger). Only an administrator can
    # reopen a sent or lost quote, or void a sent one with a remark (POST /api/quote/{id}/moves/void).
    docstate = State(
        State.Step('draft', 'Draft'),
        State.Step('sent', 'Sent', color='blue', lock=True),
        State.Step('won', 'Won', color='green', lock=True, release=True, final=True),
        State.Step('lost', 'Lost', color='slate', lock=True),
        State.Step('void', 'Void', color='rose', lock=True, final=True),
        rules=(
            State.Move('draft', 'sent', 'Send', key='sent', when=F('grand_total') > 0, primary=True),
            State.Move('sent', 'won', 'Mark won', key='won'),
            State.Move('sent', 'lost', 'Mark lost', key='lost'),
            State.Move(('sent', 'lost'), 'draft', 'Reopen', key='draft', by=('admin',)),
            State.Move('sent', 'void', 'Void', key='void', by=('admin',), remark='required'),
        ), show='bar', label='Stage')
    # The quote number is given when a quote is first sent, counted per year (Q-2026-0001). A reopened
    # and resent quote keeps its number; only the engine writes it.
    number = Sequence('Q-{year}-{n:04}', assign_on='sent')
    inclusive = Boolean(default=False)
    company = Link(Company)
    issued_on = Date()
    # Copied from the company's payment terms whenever the company changes; the user may edit it.
    payment_days = Integer(fetch='company.payment_days', minimum=0)
    valid_until = Date(derived=True)
    # Percent is a two-place decimal from 0 to 100.
    discount_rate = Percent(default='0')
    # Filled in after a quote is lost, so it stays editable while the quote is locked.
    lost_reason = Text(versioned=False)
    labels = Tags()

    class Line(Child):
        description = Text(default='')
        qty = Decimal(default='1', minimum='0')
        rate = Currency(default='0', minimum='0')
        vat_rate = Decimal(scale=2, default='5', minimum='0')
        taxable = Boolean(default=True)
        amount = Currency(derived=True)
        net = Currency(derived=True)
        vat = Currency(derived=True)

    # Up to 500 lines. Clients may send only what changed: {"create": [...], "update": [...], "delete": [...], "order": [...]}.
    lines = Table(Line, max_rows=500, sums=('net', 'vat'))
    net_total = Currency(derived=True)
    vat_total = Currency(derived=True)
    taxable_net = Currency(derived=True)
    grand_total = Currency(derived=True)
    discount = Currency(derived=True)
    payable = Currency(derived=True)

    def derive(self):
        """Each amount is rounded half up to its currency's places as it is set, so the lines below read what is stored."""
        for line in self.lines:
            rate = (line.vat_rate or D(0)) / 100 if line.taxable else D(0)
            line.amount = (line.qty or 0) * (line.rate or 0)
            line.net = line.amount / (1 + rate) if self.inclusive else line.amount
            line.vat = line.amount - line.net if self.inclusive else line.net * rate
        self.net_total = sum(line.net for line in self.lines)
        self.vat_total = sum(line.vat for line in self.lines)
        self.taxable_net = sum(line.net for line in self.lines if line.taxable)
        self.grand_total = self.net_total + self.vat_total
        self.discount = self.net_total * (self.discount_rate or D(0)) / 100
        self.payable = self.grand_total - self.discount
        self.valid_until = None if self.issued_on is None or self.payment_days is None \
            else self.issued_on + timedelta(days=self.payment_days)

    @state.exit('lost')
    def forget_why_it_was_lost(self):
        self.lost_reason = None

    # An action may change a locked quote; the inputs are validated before it runs.
    @action('Extend validity', inputs={'extra_days': Integer(required=True, minimum=1, maximum=365)},
            available_when=F('docstate') == 'sent')
    def extend_validity(self, extra_days):
        self.payment_days = (self.payment_days or 0) + extra_days

    # Winning a quote posts one row to the sales ledger in the same transaction. A won quote is final (no rule
    # leaves the released set), so nothing reverses it and @release needs no @release.exit.
    @release
    def post_to_ledger(self):
        self.context.session.create(SalesLedger, company=self.company, amount=self.payable, memo=self.title, source=('quote', self.id))

"""Quotes: a model with nothing about screens in it, and a page of its own at /quotes (docs/guides/custom-pages.md).

The model keeps fields, checks, states, actions and permissions. Totals are plain Python in derive(), so the page
shows them while somebody types (POST /api/_draft/quote) without repeating the arithmetic. The page is quotes/:
HTML, CSS and one JavaScript file over /assets/evlet-client.js.
"""

from datetime import date, timedelta
from decimal import Decimal as D

from evlet import (Child, Currency, Date, Decimal, Frontend, Link, Model, Outcome, Percent, Prompt, Rule, State, Table, Text,
                   ValidationError, action, validate)
from evlet.calc import F

CENT = D('0.01')
# May the page load? Its data goes through the same permission checks as every other caller's.
quotes = Frontend('quotes', kind='static', dist='quotes', path='/quotes', title='Quotes')


class QuoteLine(Child):
    description = Text(required=True, max_length=160)
    qty = Decimal(scale=2, minimum='0.01', default='1')
    rate = Currency(minimum='0', default='0.00', currency='AED')
    amount = Currency(currency='AED', derived=True)


class ExtendQuote(Prompt):
    """What Extend asks for. The page draws the form itself, from the values the action answers with."""
    class Meta:
        title = 'Extend the quote'
        primary = 'Extend'

    valid_until = Date(required=True)

    def load(self, quote):
        self.valid_until = max(quote.valid_until or date.today(), date.today()) + timedelta(days=30)

    @validate
    def later(self):
        if self.valid_until is not None and self.valid_until < date.today():
            raise ValidationError({'valid_until': 'Pick a date from today on'})

    def submit(self):
        quote = self.source
        quote.valid_until = self.valid_until
        quote.save()
        return Outcome(f'Valid until {self.valid_until:%d-%m-%Y}')


class Quote(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update', 'delete')),
                   'viewer': Rule(('read',))}

    title = Text(required=True, max_length=120)
    customer = Link('customer', required=True)
    # versioned=False: a sent quote is locked, but how long it stands may still change.
    valid_until = Date(versioned=False)
    lines = Table(QuoteLine, sums=('amount',))
    discount_percent = Percent(minimum='0', maximum='100', default='0')
    net_total = Currency(currency='AED', derived=True)
    discount = Currency(currency='AED', derived=True)
    grand_total = Currency(currency='AED', derived=True)
    docstate = State(
        State.Step('draft', 'Draft'),
        State.Step('sent', 'Sent', lock=True),
        State.Step('accepted', 'Accepted', final=True),
        State.Step('declined', 'Declined', final=True),
        rules=(State.Move('draft', 'sent', 'Send', key='send', primary=True),
               State.Move('sent', 'draft', 'Revise', key='revise'),
               State.Move('sent', 'accepted', 'Accept', key='accept', primary=True),
               State.Move('sent', 'declined', 'Decline', key='decline', remark='required')))

    def derive(self):
        for line in self.lines:
            line.amount = ((line.qty or D(0)) * (line.rate or D(0))).quantize(CENT)
        self.net_total = sum((line.amount for line in self.lines), D(0))
        self.discount = (self.net_total * (self.discount_percent or D(0)) / 100).quantize(CENT)
        self.grand_total = self.net_total - self.discount

    @validate
    def has_lines(self):
        if self.docstate != 'draft' and not self.lines:
            raise ValidationError({'lines': 'Add a line before sending the quote'})

    @action('Extend', available_when=(F('docstate') == 'draft') | (F('docstate') == 'sent'))
    def extend(self):
        return ExtendQuote

from collections import defaultdict

from odoo import api, fields, models

COLLECTION_TYPES = [
    ('cash', "Cash"),
    ('check', "Check"),
    ('money_order', "Money Order"),
]
ROUTE_BATCH_DOMAIN = "[('picking_type_code', '=', 'outgoing'), ('state', '!=', 'cancel')]"


def get_collection_type(record):
    """Collection type for a payment or a payment wizard: Cash on a cash journal, otherwise Check,
    keeping a Check or Money Order already chosen. Only customer payments have one."""
    if record.partner_type != 'customer':
        return False
    if record.journal_id.type == 'cash':
        return 'cash'
    return record.collection_type if record.collection_type in ('check', 'money_order') else 'check'


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    collection_type = fields.Selection(
        COLLECTION_TYPES, string="Collection Type",
        compute='_compute_collection_type', store=True, readonly=False)
    collection_number = fields.Char(string="Check / Money Order #")
    picking_batch_id = fields.Many2one(
        'stock.picking.batch', string="Batch Transfer", index='btree_not_null', check_company=True,
        domain=ROUTE_BATCH_DOMAIN, help="Route on which the driver collected this payment.")

    @api.depends('journal_id', 'partner_type')
    def _compute_collection_type(self):
        for payment in self:
            payment.collection_type = get_collection_type(payment)

    def _get_amount_by_invoice(self):
        """Split the payment over its posted invoices in proportion to their totals.

        Credit notes have a negative total, so they get a negative share. The last invoice gets
        the rounding remainder so the shares add up to the payment amount.

        :return: dict {invoice: amount in company currency}
        """
        self.ensure_one()
        invoices = self.invoice_ids.filtered(lambda move: move.state == 'posted')
        total = sum(invoices.mapped('amount_total_signed'))
        if not total:
            return {}
        amount = self.amount_company_currency_signed
        currency = self.company_currency_id
        shares = {}
        for invoice in invoices[:-1]:
            shares[invoice] = currency.round(amount * invoice.amount_total_signed / total)
        shares[invoices[-1]] = currency.round(amount - sum(shares.values()))
        return shares

    def _get_paid_by_invoice(self):
        """Amount of this payment reconciled with each invoice, in company currency.

        A payment without a journal entry (journal without an outstanding receipts account) is
        not reconciled yet; its proportional split stands in for it.

        :return: dict {invoice: amount}
        """
        self.ensure_one()
        if not self.move_id:
            return self._get_amount_by_invoice()
        paid = defaultdict(float)
        receivable = self.move_id.line_ids.filtered(lambda line: line.account_type == 'asset_receivable')
        for partial in receivable.matched_debit_ids:
            paid[partial.debit_move_id.move_id] += partial.amount
        return dict(paid)

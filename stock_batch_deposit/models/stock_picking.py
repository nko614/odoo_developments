from odoo import api, fields, models

INVOICING = 'account.group_account_invoice'


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    deposit_currency_id = fields.Many2one(related='company_id.currency_id')
    deposit_order_amount = fields.Monetary(
        string="Sales Order Total", compute='_compute_deposit_amounts', currency_field='deposit_currency_id',
        groups=INVOICING,
        help="Total of the sales order, ordered quantities.")
    deposit_invoice_amount = fields.Monetary(
        string="Invoice Total", compute='_compute_deposit_amounts', currency_field='deposit_currency_id',
        groups=INVOICING,
        help="Posted invoices minus posted credit notes of the sales order, delivered quantities.")
    deposit_payment_amount = fields.Monetary(
        string="Payment Total", compute='_compute_deposit_amounts', currency_field='deposit_currency_id',
        groups=INVOICING,
        help="Payments linked to this batch transfer and applied to the invoices of this delivery. "
             "A payment covering several invoices is split in proportion to the invoice totals.")
    deposit_payment_types = fields.Char(
        string="Payment Type", compute='_compute_deposit_amounts', groups=INVOICING)
    deposit_payment_memos = fields.Char(
        string="Payment Memo", compute='_compute_deposit_amounts', groups=INVOICING)

    @api.depends(
        'sale_id.amount_total', 'sale_id.invoice_ids.state', 'sale_id.invoice_ids.amount_total_signed',
        'batch_id.payment_ids.state', 'batch_id.payment_ids.invoice_ids', 'batch_id.payment_ids.memo',
        'batch_id.payment_ids.collection_type', 'batch_id.payment_ids.amount_company_currency_signed',
    )
    def _compute_deposit_amounts(self):
        type_labels = dict(self.env['account.payment']._fields['collection_type']._description_selection(self.env))
        for picking in self:
            invoices = picking.sale_id.invoice_ids.filtered(lambda move: move.state == 'posted')
            payments = self.env['account.payment']
            paid = 0.0
            for payment in picking.batch_id.payment_ids:
                share = sum(amount for invoice, amount in payment._get_amount_by_invoice().items() if invoice in invoices)
                if share:
                    paid += share
                    payments |= payment
            picking.deposit_order_amount = picking.sale_id.amount_total
            picking.deposit_invoice_amount = sum(invoices.mapped('amount_total_signed'))
            picking.deposit_payment_amount = paid
            collection_types = dict.fromkeys(payments.filtered('collection_type').mapped('collection_type'))
            picking.deposit_payment_types = ", ".join(type_labels[ctype] for ctype in collection_types)
            picking.deposit_payment_memos = ", ".join(payments.filtered('memo').mapped('memo'))

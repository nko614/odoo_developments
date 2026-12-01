from odoo import api, fields, models

from odoo.addons.stock_batch_deposit.models.account_payment import (
    COLLECTION_TYPES, ROUTE_BATCH_DOMAIN, get_collection_type,
)


class AccountPaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    collection_type = fields.Selection(
        COLLECTION_TYPES, string="Collection Type",
        compute='_compute_collection_type', store=True, readonly=False)
    collection_number = fields.Char(string="Check / Money Order #")
    picking_batch_id = fields.Many2one(
        'stock.picking.batch', string="Batch Transfer", check_company=True, domain=ROUTE_BATCH_DOMAIN,
        help="Route on which the driver collected this payment.")

    @api.depends('journal_id', 'partner_type')
    def _compute_collection_type(self):
        for wizard in self:
            wizard.collection_type = get_collection_type(wizard)

    def _get_collection_vals(self):
        return {
            'collection_type': self.collection_type,
            'collection_number': self.collection_type in ('check', 'money_order') and self.collection_number,
            'picking_batch_id': self.picking_batch_id.id,
        }

    def _create_payment_vals_from_wizard(self, batch_result):
        return super()._create_payment_vals_from_wizard(batch_result) | self._get_collection_vals()

    def _create_payment_vals_from_batch(self, batch_result):
        return super()._create_payment_vals_from_batch(batch_result) | self._get_collection_vals()

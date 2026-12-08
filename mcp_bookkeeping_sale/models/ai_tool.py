from odoo import api, models
from odoo.fields import Command


class AiTool(models.AbstractModel):
    _inherit = 'ai.tool'

    def _bookkeeping_orders_data(self, orders):
        return [{
            'id': order.id,
            'name': order.name,
            'partner': order.partner_id.display_name,
            'state': order.state,
            'validity_date': order.validity_date,
            'amount_untaxed': order.amount_untaxed,
            'amount_total': order.amount_total,
            'currency': order.currency_id.name,
            'invoice_ids': order.invoice_ids.ids,
        } for order in orders]

    @api.model
    def _ai_tool_bookkeeping_create_quotation(self, partner_id, lines, validity_date=None):
        line_vals = []
        for line in lines:
            vals = {key: line[key] for key in ('product_id', 'name', 'product_uom_qty', 'price_unit') if line.get(key) is not None}
            if line.get('tax_ids') is not None:
                vals['tax_ids'] = [Command.set(line['tax_ids'])]
            line_vals.append(Command.create(vals))
        vals = {'partner_id': partner_id, 'order_line': line_vals}
        if validity_date:
            vals['validity_date'] = validity_date
        order = self.env['sale.order'].create(vals)
        return self._bookkeeping_orders_data(order)[0]

    @api.model
    def _ai_tool_bookkeeping_send_quotation(self, order_ids):
        orders = self._bookkeeping_browse('sale.order', order_ids)
        for order in orders:
            # Same composer and template as the Send by Email button.
            composer_context = order.action_quotation_send()['context']
            self.env['mail.compose.message'].with_context(composer_context).create({}).action_send_mail()
        return self._bookkeeping_orders_data(orders)

    @api.model
    def _ai_tool_bookkeeping_confirm_order(self, order_ids, create_invoice=False):
        orders = self._bookkeeping_browse('sale.order', order_ids)
        orders.filtered(lambda order: order.state in ('draft', 'sent')).action_confirm()
        if create_invoice:
            orders._create_invoices()
        return self._bookkeeping_orders_data(orders)

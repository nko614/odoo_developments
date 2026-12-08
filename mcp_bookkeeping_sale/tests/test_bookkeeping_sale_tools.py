from odoo.tests import tagged

from odoo.addons.mcp_bookkeeping.tests.common import BookkeepingMcpCommon


@tagged('post_install', '-at_install')
class TestBookkeepingSaleTools(BookkeepingMcpCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.accountant.group_ids += cls.env.ref('sales_team.group_sale_salesman')
        cls.product_a.invoice_policy = 'order'

    def test_quotation_send_confirm_invoice(self):
        self.assertFalse(self._tool_names(self.accountant)['bookkeeping_create_quotation'])

        quote = self._call('bookkeeping_create_quotation', partner_id=self.partner_a.id, lines=[
            {'product_id': self.product_a.id, 'product_uom_qty': 3, 'price_unit': 50.0, 'tax_ids': []},
        ])
        self.assertEqual((quote['state'], quote['amount_total']), ('draft', 150.0))

        order = self.env['sale.order'].browse(quote['id'])
        sent = self._call('bookkeeping_send_quotation', order_ids=[order.id])
        self.assertEqual(sent[0]['state'], 'sent')
        self.assertTrue(order.message_ids.filtered(lambda message: message.message_type == 'comment' and message.attachment_ids))

        link = self._call('bookkeeping_payment_link', res_model='sale.order', res_id=order.id)
        self.assertIn(f'/my/orders/{order.id}', link['link'])

        confirmed = self._call('bookkeeping_confirm_order', order_ids=[order.id], create_invoice=True)
        self.assertEqual(confirmed[0]['state'], 'sale')
        self.assertEqual(order.invoice_ids.amount_total, 150.0)
        self.assertEqual(order.invoice_ids.state, 'draft')

    def test_bookkeeper_agent_has_quotes_skill(self):
        guide = self._call('bookkeeping_guide')
        self.assertIn('Quotes and Estimates', [workflow['name'] for workflow in guide['workflows']])

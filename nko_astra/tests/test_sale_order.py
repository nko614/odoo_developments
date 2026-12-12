from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Command
from odoo.tests import new_test_user

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class TestAstra(AccountTestInvoicingCommon):
    def test_access(self):
        user = new_test_user(self.env, login='astra_sales', groups='sales_team.group_sale_manager')
        with self.assertRaises(AccessError):
            self.env['sale.order'].with_user(user).get_astra_dashboard()

    def test_reporting(self):
        self.env.user.group_ids = [Command.link(self.env.ref("sales_team.group_sale_manager").id)]
        orders = self.env['sale.order'].with_context(tz='UTC')
        today = fields.Date.today()
        with self.assertRaises(ValidationError):
            orders.get_astra_dashboard(3000)
        baseline = orders.get_astra_dashboard(7)
        orders.create([{
            'partner_id': self.partner_a.id,
            'state': state,
            'date_order': today - timedelta(days=age),
            'order_line': [Command.create({
                'product_id': self.product_a.id,
                'product_uom_qty': 1, 'price_unit': 125, 'tax_ids': [Command.clear()],
            })],
        } for state, age in [('sale', 0), ('sale', 7), ('draft', 0)]])
        self.init_invoice('out_invoice', invoice_date=today, amounts=[100], post=True)
        data = orders.get_astra_dashboard(7)
        self.assertEqual(data['count'], baseline['count'] + 1)
        for index in (-1, -8):
            self.assertEqual(data['series']['sales'][index] - baseline['series']['sales'][index], 125)
        for metric in ('profit', 'revenue'):
            self.assertEqual(data['series'][metric][-1] - baseline['series'][metric][-1], 100)

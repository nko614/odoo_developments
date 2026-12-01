from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install')
class TestDepositList(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('sales_team.group_sale_salesman') | cls.env.ref('stock.group_stock_user')
        cls.partner_b.property_payment_term_id = False  # pay in one installment
        cls.product = cls.env['product.product'].create({
            'name': "Cola 24 Pack", 'type': 'consu', 'list_price': 10.0,
            'invoice_policy': 'delivery', 'taxes_id': False,
        })
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.bank = cls.company_data['default_journal_bank']
        cls.cash = cls.company_data['default_journal_cash']

    def _route(self, quantities, delivered=None):
        """Confirm one sales order per (partner, quantity), deliver them through one batch and post
        the invoices. `delivered` overrides the delivered quantity of the first order."""
        orders = self.env['sale.order'].create([{
            'partner_id': partner.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': qty})],
        } for partner, qty in quantities])
        orders.action_confirm()
        batch = self.env['stock.picking.batch'].create({
            'picking_type_id': self.warehouse.out_type_id.id,
            'picking_ids': [Command.set(orders.picking_ids.ids)],
        })
        batch.action_confirm()
        for move in orders.picking_ids.move_ids:
            move.write({'quantity': move.product_uom_qty, 'picked': True})
        if delivered is not None:
            orders[0].picking_ids.move_ids.quantity = delivered
        batch.with_context(skip_backorder=True, picking_ids_not_to_backorder=orders.picking_ids.ids).action_done()
        invoices = orders._create_invoices(grouped=True)
        invoices.action_post()
        return batch, orders

    def _pay(self, invoices, batch, journal=None, collection_type='check', amount=None, number=None, group=True):
        wizard = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoices.ids,
        ).create({'journal_id': (journal or self.bank).id, 'group_payment': group, 'picking_batch_id': batch.id})
        wizard.write({'collection_type': collection_type, 'collection_number': number})
        if amount:
            wizard.write({'amount': amount, 'payment_difference_handling': 'open'})
        return wizard._create_payments()

    def test_order_and_invoice_totals(self):
        """Sales order total uses ordered quantities, invoice total the delivered quantities minus
        posted credit notes."""
        batch, order = self._route([(self.partner_a, 10)], delivered=8)
        credit_note = order.invoice_ids._reverse_moves()
        credit_note.invoice_line_ids.quantity = 2
        credit_note.action_post()
        picking = batch.picking_ids
        self.assertEqual(picking.deposit_order_amount, 100.0)
        self.assertEqual(picking.deposit_invoice_amount, 60.0)
        self.assertEqual(picking.deposit_payment_amount, 0.0)

    def test_payment_split_proportionally(self):
        """One payment for two deliveries is split in proportion to the invoice totals."""
        batch, orders = self._route([(self.partner_a, 10), (self.partner_a, 5)])
        payment = self._pay(orders.invoice_ids, batch, amount=120.0, number="1052")
        first, second = (order.picking_ids for order in orders)
        self.assertEqual(first.deposit_payment_amount, 80.0)
        self.assertEqual(second.deposit_payment_amount, 40.0)
        self.assertEqual(first.deposit_payment_types, "Check")
        self.assertEqual(first.deposit_payment_memos, payment.memo)
        self.assertEqual(sum(payment._get_amount_by_invoice().values()), 120.0)

    def test_split_rounding_adds_up(self):
        batch, orders = self._route([(self.partner_a, 1), (self.partner_a, 1), (self.partner_a, 1)])
        payment = self._pay(orders.invoice_ids, batch, amount=10.0)
        shares = payment._get_amount_by_invoice()
        self.assertEqual(sorted(shares.values()), [3.33, 3.33, 3.34])

    def test_invoice_and_credit_note_paid_together(self):
        batch, order = self._route([(self.partner_a, 10)])
        credit_note = order.invoice_ids._reverse_moves()
        credit_note.invoice_line_ids.quantity = 3
        credit_note.action_post()
        self._pay(order.invoice_ids, batch, journal=self.cash, collection_type='cash')
        self.assertEqual(batch.picking_ids.deposit_invoice_amount, 70.0)
        self.assertEqual(batch.picking_ids.deposit_payment_amount, 70.0)
        self.assertEqual(batch.cash_payments_registered, 70.0)

    def test_partly_paid_invoice(self):
        batch, order = self._route([(self.partner_a, 10)])
        self._pay(order.invoice_ids, batch, amount=60.0)
        self.assertEqual(batch.picking_ids.deposit_payment_amount, 60.0)
        lines = batch._get_document_register_values()['blocks'][0][1]
        self.assertIn(('', '', "DIFFERENCE", '', '', -40.0), lines)

    def test_payment_on_account(self):
        """A payment on an older invoice counts in the deposit, shows as POA in the reports, and
        does not change the payment total of today's deliveries."""
        _old_batch, old_order = self._route([(self.partner_b, 4)])
        batch, order = self._route([(self.partner_a, 10)])
        self._pay(order.invoice_ids, batch, amount=100.0)
        poa = self._pay(old_order.invoice_ids, batch, collection_type='money_order', number="MO-77")
        self.assertIn(poa, batch.payment_ids)
        self.assertEqual(batch.money_orders_collected, 40.0)
        self.assertEqual(batch.calculated_deposit, 140.0)
        self.assertEqual(batch.picking_ids.deposit_payment_amount, 100.0)
        values = batch._get_deposit_report_values()
        self.assertNotIn(old_order.invoice_ids, values['route_invoices'])
        self.assertEqual(values['poa_payments'], [(poa, {old_order.invoice_ids: 40.0})])
        register = dict(batch._get_document_register_values()['blocks'])
        self.assertIn((old_order.invoice_ids.name, '', "POA INVOICE", "Cash", '', 40.0), register[self.partner_b])

    def test_deposit_totals(self):
        batch, orders = self._route([(self.partner_a, 3), (self.partner_b, 5), (self.partner_a, 2)])
        self._pay(orders[0].invoice_ids, batch, journal=self.cash, collection_type='cash')
        self._pay(orders[1].invoice_ids, batch, number="2210")
        self._pay(orders[2].invoice_ids, batch, collection_type='money_order')
        draft = self.env['account.payment'].create({
            'partner_id': self.partner_a.id, 'amount': 999.0, 'payment_type': 'inbound',
            'collection_type': 'cash', 'picking_batch_id': batch.id,
        })
        self.assertEqual(draft.state, 'draft')
        self.assertNotIn(draft, batch.payment_ids)
        batch.write({'bills_collected': 25.0, 'coins_collected': 4.5, 'actual_deposit': 99.0})
        self.assertEqual(batch.cash_collected, 29.5)
        self.assertEqual(batch.cash_payments_registered, 30.0)
        self.assertEqual(batch.checks_collected, 50.0)
        self.assertEqual(batch.money_orders_collected, 20.0)
        self.assertEqual(batch.calculated_deposit, 99.5)
        self.assertEqual(batch.deposit_variance, 0.5)
        batch.actual_deposit = 99.5
        self.assertEqual(batch.deposit_variance, 0.0)

    def test_wizard_defaults(self):
        _batch, order = self._route([(self.partner_a, 1)])
        with Form(self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=order.invoice_ids.ids,
        )) as wizard:
            wizard.journal_id = self.cash
            self.assertEqual(wizard.collection_type, 'cash')
            wizard.journal_id = self.bank
            self.assertEqual(wizard.collection_type, 'check')
            wizard.collection_type = 'money_order'
            wizard.journal_id = self.company_data['default_journal_bank'].copy()
            self.assertEqual(wizard.collection_type, 'money_order')

    def test_wizard_copies_fields_single_payment(self):
        batch, order = self._route([(self.partner_a, 2)])
        payment = self._pay(order.invoice_ids, batch, amount=5.0, number="4471")
        self.assertRecordValues(payment, [{
            'collection_type': 'check', 'collection_number': "4471", 'picking_batch_id': batch.id,
        }])
        cash_payment = self._pay(order.invoice_ids, batch, journal=self.cash, collection_type='cash', number="9")
        self.assertFalse(cash_payment.collection_number)

    def test_wizard_copies_fields_several_payments(self):
        """Invoices of two customers give one payment each; both get the wizard values."""
        batch, orders = self._route([(self.partner_a, 2), (self.partner_b, 3)])
        payments = self._pay(orders.invoice_ids, batch, collection_type='money_order', number="MO-1", group=False)
        self.assertEqual(len(payments), 2)
        self.assertRecordValues(payments, [
            {'collection_type': 'money_order', 'collection_number': "MO-1", 'picking_batch_id': batch.id},
        ] * 2)
        self.assertEqual(batch.money_orders_collected, 50.0)

    def test_link_payment_after_posting(self):
        batch, order = self._route([(self.partner_a, 2)])
        payment = self._pay(order.invoice_ids, self.env['stock.picking.batch'])
        self.assertNotEqual(payment.state, 'draft')
        payment.write({'picking_batch_id': batch.id, 'collection_type': 'cash'})
        self.assertEqual(batch.cash_payments_registered, 20.0)
        self.assertEqual(batch.picking_ids.deposit_payment_amount, 20.0)

    def test_reports_render(self):
        batch, orders = self._route([(self.partner_a, 2), (self.partner_b, 3)])
        self._pay(orders[0].invoice_ids, batch, number="402")
        report = self.env['ir.actions.report']
        html = report._render_qweb_html('stock_batch_deposit.report_deposit', batch.ids)[0].decode()
        for text in ("Deposit Report", "DSD CASH COLLECTED", "DSD CHECKS COLLECTED", "402", "OPEN AR BALANCE",
                     "CALCULATED DEPOSIT", "VARIANCE", "FUNDS CHECKER"):
            self.assertIn(text, html)
        html = report._render_qweb_html('stock_batch_deposit.report_document_register', batch.ids)[0].decode()
        for text in ("DOCUMENT REGISTER", "CHECK-OUT", "PAYMENT", "INVOICE", "CHECK-IN", "TOTAL DOCUMENTS"):
            self.assertIn(text, html)

    def test_access(self):
        """The Deposit List tab and the reports are for invoicing users only."""
        batch, order = self._route([(self.partner_a, 2)])
        self._pay(order.invoice_ids, batch)
        stock_user = new_test_user(self.env, 'dep_stock', groups='stock.group_stock_user')
        billing_user = new_test_user(self.env, 'dep_billing', groups='stock.group_stock_user,account.group_account_invoice')
        Batch = self.env['stock.picking.batch']
        self.assertNotIn('page_deposit_list', Batch.with_user(stock_user).get_views([(False, 'form')])['views']['form']['arch'])
        self.assertIn('page_deposit_list', Batch.with_user(billing_user).get_views([(False, 'form')])['views']['form']['arch'])
        with self.assertRaises(AccessError):
            batch.with_user(stock_user).calculated_deposit
        with self.assertRaises(AccessError):
            batch.with_user(stock_user).actual_deposit = 1.0
        with self.assertRaises(AccessError):
            batch.picking_ids.with_user(stock_user).deposit_payment_amount
        batch = batch.with_user(billing_user)
        self.assertEqual(batch.checks_collected, 20.0)
        self.assertEqual(batch.picking_ids.deposit_payment_amount, 20.0)
        def report_ids(user):
            bindings = self.env['ir.actions.actions'].with_user(user).get_bindings('stock.picking.batch')
            return {report['id'] for report in bindings['report']}
        ours = {self.ref('stock_batch_deposit.action_report_deposit'), self.ref('stock_batch_deposit.action_report_document_register')}
        self.assertFalse(ours & report_ids(stock_user))
        self.assertEqual(ours & report_ids(billing_user), ours)

    def test_paid_amounts_from_reconciliation(self):
        """The reports use what the payment paid on each invoice; only Payment Total on the Deposit
        List splits a payment in proportion to the invoice totals."""
        _old_batch, old_order = self._route([(self.partner_a, 4)])
        old_order.invoice_ids.invoice_date_due = fields.Date.today() - timedelta(days=7)
        batch, order = self._route([(self.partner_a, 6)])
        payment = self._pay(old_order.invoice_ids | order.invoice_ids, batch, amount=90.0)
        paid = payment._get_paid_by_invoice()
        self.assertEqual(paid, {old_order.invoice_ids: 40.0, order.invoice_ids: 50.0})
        self.assertEqual(batch.picking_ids.deposit_payment_amount, 54.0)  # 90 * 60 / 100
        values = batch._get_deposit_report_values()
        self.assertEqual(values['poa_payments'], [(payment, paid)])
        lines = dict(batch._get_document_register_values()['blocks'])[self.partner_a]
        self.assertIn((old_order.invoice_ids.name, '', "POA INVOICE", "Cash", '', 40.0), lines)
        self.assertIn(('', '', "DIFFERENCE", '', '', -10.0), lines)

    def test_open_ar_balance_as_of_route_date(self):
        """Every customer delivered or paying on the route gets its receivable balance at the end
        of the route date, paid or not; later invoices do not count."""
        batch, orders = self._route([(self.partner_a, 3), (self.partner_b, 5)])
        self._pay(orders[0].invoice_ids, batch)
        later = self._route([(self.partner_b, 2)])[1].invoice_ids
        later.button_draft()
        later.write({'invoice_date': fields.Date.today() + timedelta(days=3)})
        later.action_post()
        values = batch._get_deposit_report_values()
        self.assertEqual(values['route_date'], batch._to_report_tz(batch.scheduled_date).date())
        self.assertEqual(dict(values['ar_balances']), {self.partner_a: 0.0, self.partner_b: 50.0})

    def test_report_time_zone(self):
        """Report times use the warehouse address time zone, then the company's."""
        batch = self._route([(self.partner_a, 1)])[0]
        self.env.user.tz = 'UTC'
        self.warehouse.partner_id.tz = 'America/New_York'
        noon = fields.Datetime.to_datetime('2026-07-01 16:00:00')
        self.assertEqual(batch._to_report_tz(noon).hour, 12)
        self.warehouse.partner_id.tz = False
        batch.company_id.partner_id.tz = 'America/Los_Angeles'
        self.assertEqual(batch._to_report_tz(noon).hour, 9)

    def test_payment_collection_type_from_journal(self):
        """Payments made outside the wizard get Cash on a cash journal, otherwise Check."""
        Payment = self.env['account.payment']
        values = {'partner_id': self.partner_a.id, 'amount': 10.0, 'payment_type': 'inbound', 'partner_type': 'customer'}
        self.assertEqual(Payment.create({**values, 'journal_id': self.cash.id}).collection_type, 'cash')
        payment = Payment.create({**values, 'journal_id': self.bank.id})
        self.assertEqual(payment.collection_type, 'check')
        payment.collection_type = 'money_order'
        payment.journal_id = self.bank.copy()
        self.assertEqual(payment.collection_type, 'money_order')
        vendor = Payment.create({**values, 'payment_type': 'outbound', 'partner_type': 'supplier', 'journal_id': self.cash.id})
        self.assertFalse(vendor.collection_type)

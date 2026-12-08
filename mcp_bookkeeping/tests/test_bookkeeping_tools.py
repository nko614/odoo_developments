import base64
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import BookkeepingMcpCommon


@tagged('post_install', '-at_install')
class TestBookkeepingTools(BookkeepingMcpCommon):

    def _st_line(self, amount, label, **vals):
        return self.env['account.bank.statement.line'].create({
            'journal_id': self.bank_journal.id, 'date': fields.Date.today(), 'payment_ref': label, 'amount': amount, **vals,
        })

    def test_tools_list_and_access(self):
        tools = self._tool_names(self.accountant)
        self.assertTrue(tools['bookkeeping_bank_transactions'])
        self.assertTrue(tools['bookkeeping_financial_report'])
        self.assertFalse(tools['bookkeeping_bank_match'])
        self.assertFalse(tools['bookkeeping_post'])

        invoicing_user = new_test_user(self.env, login='mcp_invoicing', groups='base.group_user,account.group_account_invoice')
        invoicing_tools = self._tool_names(invoicing_user)
        self.assertIn('bookkeeping_create_invoice', invoicing_tools)
        self.assertNotIn('bookkeeping_bank_match', invoicing_tools)
        with self.assertRaises(AccessError):
            self._call('bookkeeping_bank_reconcile', user=invoicing_user)

        employee = new_test_user(self.env, login='mcp_employee', groups='base.group_user')
        self.assertFalse([name for name in self._tool_names(employee) if name.startswith('bookkeeping_')])
        with self.assertRaises(AccessError):
            self._call('bookkeeping_create_invoice', user=employee, move_type='out_invoice', partner_id=self.partner_a.id, lines=[])

    def test_guide(self):
        guide = self._call('bookkeeping_guide')
        self.assertIn('bookkeeper', guide['instructions'])
        self.assertIn('Bank Review', [workflow['name'] for workflow in guide['workflows']])

    def test_financial_report(self):
        self.init_invoice('out_invoice', invoice_date=fields.Date.today(), amounts=[1000.0], post=True)
        result = self._call(
            'bookkeeping_financial_report', report='profit_and_loss',
            date_from=fields.Date.to_string(fields.Date.today().replace(month=1, day=1)), date_to=fields.Date.to_string(fields.Date.today()),
        )
        self.assertEqual(result['report'], 'Profit and Loss')
        self.assertIn(1000.0, [line['values'][0] for line in result['lines']])
        balance_sheet = self._call('bookkeeping_financial_report', report='balance_sheet', date_to=fields.Date.to_string(fields.Date.today()))
        self.assertTrue(balance_sheet['lines'])

    def test_bank_match_invoice(self):
        invoice = self.init_invoice('out_invoice', invoice_date=fields.Date.today(), amounts=[500.0], post=True)
        st_line = self._st_line(invoice.amount_total, 'Customer payment', partner_id=self.partner_a.id)

        listed = self._call('bookkeeping_bank_transactions', journal_id=self.bank_journal.id)
        self.assertIn(st_line.id, [transaction['id'] for transaction in listed['transactions']])

        candidates = self._call('bookkeeping_bank_match_candidates', statement_line_id=st_line.id)
        receivable_line = invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        self.assertIn(receivable_line.id, [candidate['move_line_id'] for candidate in candidates])

        result = self._call('bookkeeping_bank_match', statement_line_id=st_line.id, move_line_ids=receivable_line.ids)
        self.assertTrue(result['is_reconciled'])
        self.assertEqual(invoice.payment_state, 'paid')
        with self.assertRaises(UserError):
            self._call('bookkeeping_bank_match', statement_line_id=st_line.id, move_line_ids=receivable_line.ids)

    def test_bank_categorize(self):
        st_line = self._st_line(-42.0, 'Coffee beans')
        result = self._call('bookkeeping_bank_categorize', statement_line_id=st_line.id, account_id=self.expense_account.id, partner_id=self.partner_b.id)
        self.assertTrue(result['is_reconciled'])
        self.assertEqual(st_line.partner_id, self.partner_b)
        self.assertIn(self.expense_account, st_line.line_ids.account_id)
        self.assertEqual(sum(st_line.line_ids.filtered(lambda line: line.account_id == self.expense_account).mapped('balance')), 42.0)

    def test_bank_rule_and_reconcile(self):
        manual_rule = self._call('bookkeeping_create_bank_rule', name='Bank fees', label_contains='FEE', account_id=self.expense_account.id)
        self.assertEqual(manual_rule['trigger'], 'manual')
        fee = self._st_line(-5.0, 'Monthly fee')
        result = self._call('bookkeeping_bank_reconcile', statement_line_ids=fee.ids, reconcile_model_id=manual_rule['id'])
        self.assertEqual(result['reconciled'], 1)
        self.assertTrue(fee.is_reconciled)

        self._call('bookkeeping_create_bank_rule', name='Software', label_contains='SAAS', account_id=self.expense_account.id, auto_validate=True)
        saas = self._st_line(-20.0, 'SAAS subscription')
        other = self._st_line(-7.0, 'Unknown')
        result = self._call('bookkeeping_bank_reconcile', journal_id=self.bank_journal.id)
        self.assertTrue(saas.is_reconciled)
        self.assertIn(other.id, [transaction['id'] for transaction in result['remaining']])

        mapping = self._call('bookkeeping_create_bank_rule', name='Partner B', label_contains='PARTNER B', partner_id=self.partner_b.id)
        self.assertTrue(mapping['partner_mapping'])
        with self.assertRaises(UserError):
            self._call('bookkeeping_create_bank_rule', name='Nothing', label_contains='X')
        with self.assertRaises(UserError):
            self._call('bookkeeping_bank_reconcile', reconcile_model_id=manual_rule['id'])

    def test_import_bank_transactions(self):
        result = self._call('bookkeeping_import_bank_transactions', journal_id=self.bank_journal.id, transactions=[
            {'date': '2026-01-05', 'label': 'Deposit', 'amount': 100.0, 'partner_name': 'Someone'},
            {'date': '2026-01-06', 'label': 'Card', 'amount': -15.5},
        ])
        st_lines = self.env['account.bank.statement.line'].browse(result['statement_line_ids'])
        self.assertEqual(st_lines.mapped('amount'), [100.0, -15.5])
        self.assertEqual(st_lines.journal_id, self.bank_journal)
        with self.assertRaises(UserError):
            self._call('bookkeeping_import_bank_transactions', journal_id=self.company_data['default_journal_sale'].id, transactions=[])

    def test_invoice_post_send_link_pay(self):
        draft = self._call('bookkeeping_create_invoice', move_type='out_invoice', partner_id=self.partner_a.id, lines=[
            {'product_id': self.product_a.id, 'quantity': 2, 'price_unit': 100.0, 'tax_ids': []},
        ])
        self.assertEqual(draft['state'], 'draft')
        self.assertEqual(draft['amount_total'], 200.0)
        posted = self._call('bookkeeping_post', move_ids=[draft['id']])
        self.assertEqual(posted[0]['state'], 'posted')

        sent = self._call('bookkeeping_send_invoices', move_ids=[draft['id']])
        self.assertTrue(sent[0]['is_sent'])

        link = self._call('bookkeeping_payment_link', res_model='account.move', res_id=draft['id'])
        self.assertIn('access_token', link['link'])
        self.assertEqual(link['amount'], 200.0)

        paid = self._call('bookkeeping_register_payment', move_ids=[draft['id']], payment_date=fields.Date.to_string(fields.Date.today()))
        self.assertEqual(paid['payments'][0]['amount'], 200.0)
        self.assertIn(paid['documents'][0]['payment_state'], ('in_payment', 'paid'))

    def test_vendor_bill_and_attachment(self):
        bill = self._call('bookkeeping_create_invoice', move_type='in_invoice', partner_id=self.partner_b.id, invoice_date='2026-01-10', reference='BILL-77', lines=[
            {'name': 'Paper', 'quantity': 1, 'price_unit': 80.0, 'account_id': self.expense_account.id, 'tax_ids': []},
        ])
        move = self.env['account.move'].browse(bill['id'])
        self.assertEqual((move.move_type, move.ref, move.amount_total), ('in_invoice', 'BILL-77', 80.0))
        self.assertEqual(move.invoice_line_ids.account_id, self.expense_account)

        result = self._call('bookkeeping_attach_file', res_model='account.move', res_id=move.id, filename='bill.txt', content_base64=base64.b64encode(b'bill').decode())
        attachment = self.env['ir.attachment'].browse(result['attachment_ids'])
        self.assertEqual((attachment.res_model, attachment.res_id, bytes(attachment.raw)), ('account.move', move.id, b'bill'))
        with self.assertRaises(UserError):
            self._call('bookkeeping_attach_file', res_model='account.move', res_id=move.id, filename='bad.txt', content_base64='not base64!')

    def test_send_followups(self):
        self.env['account_followup.followup.line'].create({'delay': 5, 'send_email': True, 'company_id': self.env.company.id})
        overdue = fields.Date.today() - timedelta(days=30)
        no_email = self.env['res.partner'].create({'name': 'Customer without email'})
        for partner in (self.partner_a, no_email):
            invoice = self.init_invoice('out_invoice', partner=partner, invoice_date=overdue, amounts=[300.0])
            invoice.invoice_payment_term_id = False
            invoice.action_post()

        result = self._call('bookkeeping_send_followups', partner_ids=[self.partner_a.id, no_email.id, self.partner_b.id])
        self.assertEqual([partner['id'] for partner in result['sent']], [self.partner_a.id], result)
        self.assertEqual(result['missing_email_or_phone'], [no_email.display_name], result)
        self.assertEqual(result['nothing_due'], [self.partner_b.display_name], result)
        self.assertTrue(self.partner_a.unreconciled_aml_ids.move_id.last_reminder)

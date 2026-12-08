import json
from unittest.mock import patch

from odoo.tests import new_test_user

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class BookkeepingMcpCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Follow-up reports are always rendered as PDF; do not run wkhtmltopdf in tests.
        pdf_patcher = patch.object(cls.env.registry['ir.actions.report'], '_run_pdf_engine_without_processing', lambda *args, **kwargs: b'0')
        pdf_patcher.start()
        cls.addClassCleanup(pdf_patcher.stop)
        # Contact Creation is needed to store the follow-up report on the customer, as in the UI.
        cls.accountant = new_test_user(
            cls.env, login='mcp_accountant', email='accountant@example.com',
            groups='base.group_user,base.group_partner_manager,account.group_account_user',
        )
        cls.partner_a.email = 'partner_a@example.com'
        cls.bank_journal = cls.company_data['default_journal_bank']
        cls.expense_account = cls.company_data['default_account_expense']

    def _mcp(self, method, params, user=None):
        env = self.env(user=user or self.accountant)
        return env['ai.mcp.request.dispatcher']._mcp_dispatch({'id': 1, 'method': method, 'params': params})

    def _call(self, tool, user=None, **arguments):
        result = self._mcp('tools/call', {'name': tool, 'arguments': arguments}, user=user)
        return json.loads(result['content'][0]['text'])

    def _tool_names(self, user):
        return {tool['name']: tool['annotations']['readOnlyHint'] for tool in self._mcp('tools/list', {}, user=user)['tools']}

import base64
import binascii

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command, Domain

FINANCIAL_REPORTS = {
    'profit_and_loss': 'account_reports.profit_and_loss',
    'balance_sheet': 'account_reports.balance_sheet',
    'cash_flow': 'account_reports.cash_flow_report',
    'aged_receivable': 'account_reports.aged_receivable_report',
    'aged_payable': 'account_reports.aged_payable_report',
}


class AiTool(models.AbstractModel):
    _inherit = 'ai.tool'

    # ------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------

    def _bookkeeping_browse(self, model_name, ids):
        records = self.env[model_name].browse(ids).exists()
        if len(records) != len(set(ids)):
            missing = set(ids) - set(records.ids)
            raise UserError(self.env._("No %(model)s found with ids %(ids)s.", model=model_name, ids=sorted(missing)))
        records.check_access('read')
        return records

    def _bookkeeping_open_statement_line(self, statement_line_id):
        st_line = self._bookkeeping_browse('account.bank.statement.line', [statement_line_id])
        if st_line.is_reconciled:
            raise UserError(self.env._("Bank transaction %s is already reconciled.", st_line.id))
        return st_line

    def _bookkeeping_statement_lines_data(self, st_lines):
        return [{
            'id': st_line.id,
            'move_id': st_line.move_id.id,
            'date': st_line.date,
            'label': st_line.payment_ref,
            'partner': st_line.partner_id.display_name or st_line.partner_name,
            'partner_id': st_line.partner_id.id,
            'amount': st_line.amount,
            'currency': st_line.currency_id.name,
            'journal': st_line.journal_id.name,
            'is_reconciled': st_line.is_reconciled,
            'open_amount': -st_line.amount_residual or 0.0,
            'counterpart': [
                {'account': line.account_id.display_name, 'partner': line.partner_id.display_name, 'balance': line.balance}
                for line in st_line.line_ids if line.account_id != st_line.journal_id.default_account_id
            ],
        } for st_line in st_lines]

    def _bookkeeping_moves_data(self, moves):
        return [{
            'id': move.id,
            'name': move.name,
            'type': move.move_type,
            'partner': move.partner_id.display_name,
            'date': move.invoice_date or move.date,
            'due_date': move.invoice_date_due,
            'state': move.state,
            'payment_state': move.payment_state,
            'amount_total': move.amount_total,
            'amount_residual': move.amount_residual,
            'currency': move.currency_id.name,
            'is_sent': move.is_move_sent,
        } for move in moves]

    # ------------------------------------------------------------
    # Tools
    # ------------------------------------------------------------

    @api.model
    def _ai_tool_bookkeeping_guide(self):
        agent = self.env.ref('mcp_bookkeeping.ai_agent_bookkeeper')
        return {
            'instructions': agent.system_prompt,
            'workflows': [
                {'name': skill.name, 'use_when': skill.description, 'steps': skill.instructions}
                for skill in agent.skill_ids - self.env.ref('ai.ai_skill_information_retrieval_query')
            ],
        }

    @api.model
    def _ai_tool_bookkeeping_financial_report(self, report, date_to, date_from=None, unfold_all=False):
        root_report = self.env.ref(FINANCIAL_REPORTS[report])
        options = root_report.get_options({
            'date': {'date_from': date_from, 'date_to': date_to},
            'unfold_all': bool(unfold_all),
        })
        report = self.env['account.report'].browse(options['report_id'])
        return {
            'report': report.name,
            'period': options['date']['string'],
            'companies': [company['name'] for company in options['companies']],
            'currency': self.env.company.currency_id.name,
            'columns': [column['name'] for column in options['columns']],
            'lines': [
                {'name': line.name, 'level': line.level, 'values': [column.no_format for column in line.columns]}
                for line in report._get_lines(options)
            ],
        }

    @api.model
    def _ai_tool_bookkeeping_bank_transactions(self, journal_id=None, limit=None):
        domain = Domain('is_reconciled', '=', False) & Domain('state', '!=', 'cancel')
        if journal_id:
            domain &= Domain('journal_id', '=', journal_id)
        StLine = self.env['account.bank.statement.line']
        st_lines = StLine.search(domain, limit=limit or 50, order='date, id')
        return {
            'total_unreconciled': StLine.search_count(domain),
            'transactions': self._bookkeeping_statement_lines_data(st_lines),
        }

    @api.model
    def _ai_tool_bookkeeping_bank_match_candidates(self, statement_line_id, partner_id=None, limit=None):
        st_line = self._bookkeeping_open_statement_line(statement_line_id)
        partner = self.env['res.partner'].browse(partner_id) if partner_id else st_line.partner_id
        domain = Domain(st_line._get_default_amls_matching_domain()) & (
            Domain('amount_residual', '=', st_line.amount)
            | Domain('partner_id', 'child_of', partner.commercial_partner_id.id if partner else [])
        )
        amls = self.env['account.move.line'].search(domain, limit=limit or 20, order='date_maturity, id')
        return [{
            'move_line_id': aml.id,
            'document': aml.move_id.name,
            'move_id': aml.move_id.id,
            'move_type': aml.move_id.move_type,
            'partner': aml.partner_id.display_name,
            'date': aml.date,
            'due_date': aml.date_maturity,
            'account': aml.account_id.display_name,
            'amount_residual': aml.amount_residual,
            'reference': aml.move_id.ref or aml.move_id.payment_reference,
        } for aml in amls]

    @api.model
    def _ai_tool_bookkeeping_bank_match(self, statement_line_id, move_line_ids):
        st_line = self._bookkeeping_open_statement_line(statement_line_id)
        st_line.set_line_bank_statement_line(self._bookkeeping_browse('account.move.line', move_line_ids).ids)
        return self._bookkeeping_statement_lines_data(st_line)[0]

    @api.model
    def _ai_tool_bookkeeping_bank_categorize(self, statement_line_id, account_id=None, partner_id=None):
        if not account_id and not partner_id:
            raise UserError(self.env._("Give an account, a partner or both."))
        st_line = self._bookkeeping_open_statement_line(statement_line_id)
        if partner_id:
            st_line.set_partner_bank_statement_line(self._bookkeeping_browse('res.partner', [partner_id]).id)
        if account_id and not st_line.is_reconciled:
            account = self._bookkeeping_browse('account.account', [account_id])
            _liquidity_line, suspense_lines, _other_lines = st_line._seek_for_lines()
            st_line.set_account_bank_statement_line(suspense_lines.ids, account.id)
        return self._bookkeeping_statement_lines_data(st_line)[0]

    @api.model
    def _ai_tool_bookkeeping_create_bank_rule(self, name, label_contains, account_id=None, partner_id=None, journal_ids=None, auto_validate=False):
        if not account_id and not partner_id:
            raise UserError(self.env._("Give an account, a partner or both."))
        rule = self.env['account.reconcile.model'].create({
            'name': name,
            'match_label': 'contains',
            'match_label_param': label_contains,
            'match_journal_ids': [Command.set(journal_ids or [])],
            'trigger': 'auto_reconcile' if auto_validate else 'manual',
            'line_ids': [Command.create({'account_id': account_id, 'partner_id': partner_id})],
        })
        return {'id': rule.id, 'name': rule.name, 'trigger': rule.trigger, 'partner_mapping': bool(rule.mapped_partner_id)}

    @api.model
    def _ai_tool_bookkeeping_bank_reconcile(self, journal_id=None, statement_line_ids=None, reconcile_model_id=None):
        if reconcile_model_id and not statement_line_ids:
            raise UserError(self.env._("Give the bank transactions to apply the reconciliation model to."))
        domain = Domain('is_reconciled', '=', False) & Domain('state', '!=', 'cancel')
        if journal_id:
            domain &= Domain('journal_id', '=', journal_id)
        if statement_line_ids:
            domain &= Domain('id', 'in', statement_line_ids)
        st_lines = self.env['account.bank.statement.line'].search(domain)
        if reconcile_model_id:
            self._bookkeeping_browse('account.reconcile.model', [reconcile_model_id]).trigger_reconciliation_model(st_lines.ids)
        else:
            st_lines._try_auto_reconcile_statement_lines()
        remaining = st_lines.filtered(lambda st_line: not st_line.is_reconciled)
        return {
            'processed': len(st_lines),
            'reconciled': len(st_lines - remaining),
            'remaining': self._bookkeeping_statement_lines_data(remaining[:50]),
        }

    @api.model
    def _ai_tool_bookkeeping_import_bank_transactions(self, journal_id, transactions):
        journal = self._bookkeeping_browse('account.journal', [journal_id])
        if journal.type not in ('bank', 'cash', 'credit'):
            raise UserError(self.env._("Journal %s is not a bank, cash or credit card journal.", journal.name))
        st_lines = self.env['account.bank.statement.line'].create([{
            'journal_id': journal.id,
            'date': transaction['date'],
            'payment_ref': transaction['label'],
            'amount': transaction['amount'],
            'partner_name': transaction.get('partner_name'),
            'ref': transaction.get('reference'),
        } for transaction in transactions])
        return {'created': len(st_lines), 'statement_line_ids': st_lines.ids}

    @api.model
    def _ai_tool_bookkeeping_create_invoice(self, move_type, partner_id, lines, invoice_date=None, reference=None):
        line_vals = []
        for line in lines:
            vals = {key: line[key] for key in ('product_id', 'name', 'quantity', 'price_unit', 'account_id') if line.get(key) is not None}
            if line.get('tax_ids') is not None:
                vals['tax_ids'] = [Command.set(line['tax_ids'])]
            line_vals.append(Command.create(vals))
        move = self.env['account.move'].create({
            'move_type': move_type,
            'partner_id': partner_id,
            'invoice_date': invoice_date,
            'ref': reference,
            'invoice_line_ids': line_vals,
        })
        return self._bookkeeping_moves_data(move)[0]

    @api.model
    def _ai_tool_bookkeeping_post(self, move_ids):
        moves = self._bookkeeping_browse('account.move', move_ids)
        moves.filtered(lambda move: move.state == 'draft').action_post()
        return self._bookkeeping_moves_data(moves)

    @api.model
    def _ai_tool_bookkeeping_register_payment(self, move_ids, payment_date=None, amount=None, journal_id=None):
        moves = self._bookkeeping_browse('account.move', move_ids)
        vals = {'payment_date': payment_date, 'amount': amount, 'journal_id': journal_id}
        payments = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=moves.ids,
        ).create({key: value for key, value in vals.items() if value})._create_payments()
        return {
            'payments': [{'id': payment.id, 'name': payment.name, 'amount': payment.amount, 'state': payment.state} for payment in payments],
            'documents': self._bookkeeping_moves_data(moves),
        }

    @api.model
    def _ai_tool_bookkeeping_send_invoices(self, move_ids):
        moves = self._bookkeeping_browse('account.move', move_ids)
        for move in moves:
            move._generate_and_send(sending_methods=['email'])
        return self._bookkeeping_moves_data(moves)

    @api.model
    def _ai_tool_bookkeeping_attach_file(self, res_model, res_id, filename, content_base64):
        if res_model not in ('account.move', 'hr.expense') or res_model not in self.env:
            raise UserError(self.env._("Files can be attached to journal entries (account.move) and expenses (hr.expense)."))
        record = self._bookkeeping_browse(res_model, [res_id])
        try:
            content = base64.b64decode(content_base64, validate=True)
        except binascii.Error:
            raise UserError(self.env._("The file content is not valid base64."))
        message = record.message_post(attachments=[(filename, content)])
        return {'attachment_ids': message.attachment_ids.ids, 'res_model': res_model, 'res_id': record.id}

    @api.model
    def _ai_tool_bookkeeping_payment_link(self, res_model, res_id):
        if res_model not in ('account.move', 'sale.order') or res_model not in self.env:
            raise UserError(self.env._("Payment links exist for invoices (account.move) and quotations (sale.order)."))
        record = self._bookkeeping_browse(res_model, [res_id])
        wizard = self.env['payment.link.wizard'].with_context(active_model=res_model, active_id=record.id).create({})
        return {'link': wizard.link, 'amount': wizard.amount, 'currency': wizard.currency_id.name}

    @api.model
    def _ai_tool_bookkeeping_send_followups(self, partner_ids=None):
        Partner = self.env['res.partner']
        if partner_ids:
            requested = self._bookkeeping_browse('res.partner', partner_ids)
            due = Partner.browse(list(requested._query_followup_data()))
        else:
            # Same selection as the automatic follow-up cron.
            today = fields.Date.context_today(self)
            requested = Partner.browse(list(Partner._query_followup_data(all_partners=True)))
            due = requested.filtered(lambda partner: not partner.followup_next_action_date or partner.followup_next_action_date < today)
        action = due.action_manually_process_automatic_followups()
        missing_info = Partner.browse(action['context']['default_partner_ids']) if action else Partner
        return {
            'sent': [{'id': partner.id, 'name': partner.display_name, 'overdue': partner.total_overdue} for partner in due - missing_info],
            'missing_email_or_phone': missing_info.mapped('display_name'),
            'nothing_due': (requested - due).mapped('display_name'),
        }

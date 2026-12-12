from collections import Counter
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    @api.model
    @api.readonly
    def get_astra_dashboard(self, days=30):
        if not self.env.user.has_group('account.group_account_manager'):
            raise AccessError(self.env._("Only accounting managers can open Advanced Dashboard."))
        if type(days) is not int or days not in (7, 30, 90, 365):
            raise ValidationError(self.env._("Select a valid reporting period."))

        company = self.env.company
        today = fields.Date.context_today(self)
        end = today + timedelta(days=1)
        start = end - timedelta(days=days)
        previous = start - timedelta(days=days)
        tz = pytz.timezone(self.env.context.get('tz') or self.env.user.tz or 'UTC')

        def midnight(day):
            local = tz.localize(datetime.combine(day, time.min))
            return fields.Datetime.to_string(local.astimezone(pytz.utc).replace(tzinfo=None))

        scope = [('company_id', '=', company.id)]
        orders = scope + [('state', '=', 'sale'), ('date_order', '<', midnight(end))]
        posted = scope + [('parent_state', '=', 'posted'), ('date', '<=', today)]
        series = {key: [0] * (2 * days) for key in ('sales', 'revenue', 'expenses', 'profit')}
        customers = Counter()
        count = 0
        for stamp, rate, customer, value, qty in self.with_context(tz=tz.zone)._read_group(
            orders + [('date_order', '>=', midnight(previous))],
            ['date_order:day', 'currency_rate', 'partner_id'], ['amount_untaxed:sum', '__count'],
        ):
            day = stamp.date()
            amount = value / (rate or 1)
            series['sales'][(day - previous).days] += amount
            if day >= start:
                customers[customer] += amount
                count += qty

        lines = self.env['account.move.line']
        income = ['income', 'income_other']
        costs = ['expense', 'expense_other', 'expense_depreciation', 'expense_direct_cost']
        for day, kind, balance in lines._read_group(
            posted + [('date', '>=', previous), ('account_type', 'in', income + costs)],
            ['date:day', 'account_id.account_type'], ['balance:sum'],
        ):
            index = (day - previous).days
            if kind in income:
                series['revenue'][index] -= balance
            else:
                series['expenses'][index] += balance
            series['profit'][index] -= balance

        current = posted + [('date', '>=', start)]
        open_items = posted + [('reconciled', '=', False)]
        ar = open_items + [('account_type', '=', 'asset_receivable')]
        domains = {
            'sales': orders + [('date_order', '>=', midnight(start))],
            'revenue': current + [('account_type', 'in', income)],
            'expenses': current + [('account_type', 'in', costs)],
            'profit': current + [('account_type', 'in', income + costs)],
            'cash': posted + [('account_type', '=', 'asset_cash')],
            'payable': open_items + [('account_type', '=', 'liability_payable')],
            'receivable': ar,
            'overdue': ar + [
                '|', ('date_maturity', '<', today),
                '&', ('date_maturity', '=', False), ('date', '<', today),
            ],
        }
        cash, = lines._read_group(domains['cash'], [], ['balance:sum'])[0]
        payable, = lines._read_group(domains['payable'], [], ['amount_residual:sum'])[0]
        receivable, = lines._read_group(ar, [], ['amount_residual:sum'])[0]
        overdue, = lines._read_group(domains['overdue'], [], ['amount_residual:sum'])[0]
        horizon = ['|', ('date_maturity', '=', False), ('date_maturity', '<', today + timedelta(days=90))]
        receipts = ar + [('amount_residual', '>', 0)]
        fixed = open_items + [
            '|', ('account_type', '=', 'liability_payable'),
            '&', ('account_type', '=', 'asset_receivable'), ('amount_residual', '<', 0),
        ]

        def schedule(domain):
            amounts = [0] * 90
            for due, amount in lines._read_group(
                domain + horizon, ['date_maturity:day'], ['amount_residual:sum'],
            ):
                amounts[max(0, ((due or today) - today).days)] += amount
            return amounts

        return {
            'receipts': schedule(receipts), 'fixed': schedule(fixed),
            'company': company.name, 'currency': company.currency_id.name,
            'start': start, 'today': today, 'days': days, 'count': count,
            'series': series, 'domains': domains,
            'cash': cash or 0, 'payable': -(payable or 0),
            'receivable': receivable or 0, 'overdue': overdue or 0,
            'customers': [
                {'id': partner.id, 'name': partner.display_name, 'amount': amount}
                for partner, amount in customers.most_common(5)
            ],
        }

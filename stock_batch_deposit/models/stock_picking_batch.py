import base64
from collections import defaultdict

from reportlab.graphics.barcode import createBarcodeDrawing

from odoo import api, fields, models

COLLECTION_CODES = {'cash': "CA", 'check': "CH", 'money_order': "MO"}
INVOICING = 'account.group_account_invoice'


class StockPickingBatch(models.Model):
    _inherit = 'stock.picking.batch'

    currency_id = fields.Many2one(related='company_id.currency_id')
    payment_ids = fields.One2many(
        'account.payment', 'picking_batch_id', string="Payments Collected", groups=INVOICING,
        domain=[('state', 'not in', ('draft', 'canceled', 'rejected'))])
    bills_collected = fields.Monetary(string="Bills Collected", groups=INVOICING)
    coins_collected = fields.Monetary(string="Coins Collected", groups=INVOICING)
    cash_collected = fields.Monetary(
        string="Cash Collected", compute='_compute_deposit', groups=INVOICING,
        help="Bills collected + coins collected.")
    cash_payments_registered = fields.Monetary(
        string="Cash Payments Registered", compute='_compute_deposit', groups=INVOICING,
        help="Total of the cash payments linked to this batch. When it differs from Cash Collected, "
             "some cash was not registered as a payment, or was not turned in.")
    checks_collected = fields.Monetary(
        string="Checks Collected", compute='_compute_deposit', groups=INVOICING,
        help="Total of the check payments linked to this batch.")
    money_orders_collected = fields.Monetary(
        string="Money Orders Collected", compute='_compute_deposit', groups=INVOICING,
        help="Total of the money order payments linked to this batch.")
    calculated_deposit = fields.Monetary(
        string="Calculated Deposit", compute='_compute_deposit', groups=INVOICING,
        help="Cash collected + checks collected + money orders collected.")
    actual_deposit = fields.Monetary(
        string="Actual Deposit", groups=INVOICING,
        help="Amount counted by the funds checker when the driver checks in.")
    deposit_variance = fields.Monetary(
        string="Variance", compute='_compute_deposit', groups=INVOICING,
        help="Calculated deposit - actual deposit.")

    @api.depends(
        'bills_collected', 'coins_collected', 'actual_deposit',
        'payment_ids.state', 'payment_ids.collection_type', 'payment_ids.amount_company_currency_signed',
    )
    def _compute_deposit(self):
        for batch in self:
            collected = defaultdict(float)
            for payment in batch.payment_ids:
                collected[payment.collection_type] += payment.amount_company_currency_signed
            batch.cash_collected = batch.bills_collected + batch.coins_collected
            batch.cash_payments_registered = collected['cash']
            batch.checks_collected = collected['check']
            batch.money_orders_collected = collected['money_order']
            batch.calculated_deposit = batch.cash_collected + batch.checks_collected + batch.money_orders_collected
            batch.deposit_variance = batch.calculated_deposit - batch.actual_deposit

    # Reports

    def _get_barcode_src(self):
        """Code128 of the batch name as an SVG data URI.

        The QWeb barcode widget renders PNG through reportlab's renderPM backend, which is not
        installed on every server; SVG output needs no extra package and prints sharper.
        """
        drawing = createBarcodeDrawing(
            'Code128', value=self.name, width=600, height=175, humanReadable=False, quiet=False)
        return 'data:image/svg+xml;base64,' + base64.b64encode(drawing.asString('svg').encode()).decode()

    def _to_report_tz(self, dt=None):
        """`dt` (naive UTC, default now) in the time zone of the route: the warehouse address, else
        the company address. Reports are printed by office users whose own time zone may differ."""
        tz = self.picking_type_id.warehouse_id.partner_id.tz or self.company_id.partner_id.tz or 'UTC'
        return fields.Datetime.context_timestamp(self.with_context(tz=tz), dt or fields.Datetime.now())

    def _get_deposit_report_values(self):
        """Data of the Deposit Report besides the batch fields.

        :return: dict with
            'payments': {collection type: payments},
            'poa_payments': [(payment, {invoice: amount paid})] for the payments that paid an
                invoice not delivered on this route (payment on account), from the reconciliation,
            'route_invoices': invoices of the deliveries of this batch,
            'route_date': date of the route,
            'ar_balances': [(customer, receivable balance at the end of the route date)] for the
                customers delivered or paying on this route.
        """
        self.ensure_one()
        payments = self.payment_ids.sorted(lambda payment: (payment.partner_id.ref or '', payment.id))
        route_invoices = self.picking_ids.sale_id.invoice_ids
        paid = {payment: payment._get_paid_by_invoice() for payment in payments}
        route_date = self._to_report_tz(self.scheduled_date).date()
        customers = (self.picking_ids.partner_id | payments.partner_id).commercial_partner_id
        balances = dict(self.env['account.move.line']._read_group([
            ('partner_id', 'in', customers.ids), ('account_type', '=', 'asset_receivable'),
            ('parent_state', '=', 'posted'), ('date', '<=', route_date), ('company_id', '=', self.company_id.id),
        ], ['partner_id'], ['balance:sum']))
        return {
            'payments': {ctype: payments.filtered(lambda payment: payment.collection_type == ctype)
                         for ctype in ('check', 'money_order')},
            'poa_payments': [(payment, paid[payment]) for payment in payments
                             if any(invoice not in route_invoices for invoice in paid[payment])],
            'route_invoices': route_invoices,
            'route_date': route_date,
            'ar_balances': [(customer, balances.get(customer, 0.0))
                            for customer in customers.sorted(lambda partner: partner.ref or '')],
        }

    def _get_document_register_values(self):
        """Documents of the route per customer in delivery order, for the Document Register.

        Each customer block lists its payments, each followed by the invoices it paid (from the
        reconciliation), then the invoices of its deliveries that no payment of this batch paid. A
        DIFFERENCE line follows a cash-terms invoice of the route when the amount paid on this batch
        differs from its total. Voided invoices print with a zero amount.
        """
        self.ensure_one()

        def local_time(dt):
            return self._to_report_tz(dt).strftime('%H:%M:%S') if dt else ''

        def terms(invoice):
            due, date = invoice.invoice_date_due, invoice.invoice_date
            return "Charge" if due and date and due > date else "Cash"

        route_invoices = self.picking_ids.sale_id.invoice_ids
        payments = self.payment_ids.sorted('id')
        paid_by_payment = {payment: payment._get_paid_by_invoice() for payment in payments}
        paid = defaultdict(float)
        for paid_invoices in paid_by_payment.values():
            for invoice, amount in paid_invoices.items():
                paid[invoice] += amount
        pickings = self.picking_ids.sorted(lambda picking: picking.date_done or picking.scheduled_date)
        delivery_time = {}
        blocks = {}
        for picking in pickings:
            blocks.setdefault(picking.partner_id.commercial_partner_id, [])
            for invoice in picking.sale_id.invoice_ids:
                delivery_time.setdefault(invoice, local_time(picking.date_done))
        for payment in payments:
            blocks.setdefault(payment.partner_id.commercial_partner_id, [])

        printed = set()
        counts = defaultdict(int, deliveries=len(pickings.filtered(lambda picking: picking.state == 'done')))

        def invoice_lines(invoice, amount_paid=None):
            printed.add(invoice)
            if invoice.state == 'cancel':
                return [(invoice.name, delivery_time.get(invoice, ''), "VOIDED INVOI", terms(invoice), '', 0.0)]
            counts['charge'] += terms(invoice) == "Charge"
            if invoice not in route_invoices:
                return [(invoice.name, '', "POA INVOICE", terms(invoice), '', amount_paid)]
            total = invoice.amount_total_signed
            lines = [(invoice.name, delivery_time.get(invoice, ''), "INVOICE", terms(invoice), '', total)]
            difference = self.currency_id.round(paid[invoice] - total)
            if terms(invoice) == "Cash" and difference:
                lines.append(('', '', "DIFFERENCE", '', '', difference))
            return lines

        for payment, paid_invoices in paid_by_payment.items():
            lines = blocks[payment.partner_id.commercial_partner_id]
            counts[payment.collection_type] += 1
            ref = (payment.collection_number or "00") if payment.collection_type != 'cash' else ''
            code = COLLECTION_CODES.get(payment.collection_type, '')
            lines.append((payment.name, '', "PAYMENT", code, ref, payment.amount_company_currency_signed))
            for invoice, amount in paid_invoices.items():
                if invoice not in printed:
                    lines += invoice_lines(invoice, amount)
        for picking in pickings:
            for invoice in picking.sale_id.invoice_ids.filtered(lambda move: move.state in ('posted', 'cancel')):
                if invoice not in printed:
                    blocks[picking.partner_id.commercial_partner_id] += invoice_lines(invoice)
        return {
            'blocks': [(partner, lines) for partner, lines in blocks.items() if lines],
            'check_out': local_time(self.scheduled_date),
            'check_in': local_time(max(filter(None, pickings.mapped('date_done')), default=False)),
            'counts': counts,
        }

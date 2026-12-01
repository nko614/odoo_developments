from odoo import api, fields, models

ACCURACY_HELP = "Positions are logged at most every 5 minutes, so this time is accurate to about 5 minutes."


class PlanningRouteStop(models.Model):
    _name = 'planning.route.stop'
    _description = "Route Stop"
    _order = 'route_id, sequence, id'

    route_id = fields.Many2one('planning.route', string="Route", required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    slot_id = fields.Many2one('planning.slot', string="Shift", ondelete='set null',
                              help="Shift this stop comes from.")
    partner_id = fields.Many2one('res.partner', string="Customer", help="Customer of the shift.")
    planned_datetime = fields.Datetime("Planned Time", help="Start of the shift as planned.")
    planned_drive = fields.Float(
        "Planned Drive",
        help="Driving time by road from the previous stop (from the start location for the first stop), "
             "from Mapbox Directions. Empty when Mapbox is not set up or did not answer.")
    arrival_datetime = fields.Datetime(
        "Arrival (GPS)", help="First logged position within 200 m of the customer address. " + ACCURACY_HELP)
    departure_datetime = fields.Datetime(
        "Departure (GPS)", help="Last logged position within 200 m of the customer address. " + ACCURACY_HELP)
    time_spent = fields.Float("Time Spent", help="Time between arrival and departure (GPS). " + ACCURACY_HELP)
    sign_in_datetime = fields.Datetime(
        "Started (Driver Tap)", help="When the driver set the shift to In Progress (Start button or status bar).")
    complete_datetime = fields.Datetime(
        "Completed (Driver Tap)", help="When the driver set the shift to Completed (Complete button or status bar).")
    status = fields.Selection([
        ('completed', "Completed"),
        ('remaining', "Remaining"),
        ('failed', "Failed"),
        ('missed', "Missed"),
    ], help="Completed: the shift is completed.\n"
            "Remaining: the shift is not completed and the day is not over.\n"
            "Failed: the day is over, the driver was at the customer but did not complete the shift.\n"
            "Missed: the day is over and the driver never came within 200 m of the customer.")
    resource_id = fields.Many2one(related='route_id.resource_id', store=True)
    date = fields.Date(related='route_id.date', store=True)
    company_id = fields.Many2one(related='route_id.company_id', store=True)

    @api.depends('sequence', 'partner_id')
    def _compute_display_name(self):
        for stop in self:
            stop.display_name = f"{stop.sequence + 1}. {stop.partner_id.name or ''}"

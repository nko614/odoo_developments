from odoo import fields, models


class PlanningSlot(models.Model):
    _inherit = 'planning.slot'

    planned_start_datetime = fields.Datetime(
        "Planned Start", readonly=True, copy=False,
        help="Start of the shift as planned. Starting a shift moves its start date to the "
             "moment it was started; the planned start is kept here.")
    started_datetime = fields.Datetime("Started On", readonly=True, copy=False,
                                       help="When the shift was set to In Progress.")
    completed_datetime = fields.Datetime("Completed On", readonly=True, copy=False,
                                         help="When the shift was set to Completed.")

    def write(self, vals):
        state = vals.get('state')
        if state == '3_in_progress' and 'start_datetime' in vals:
            for slot in self.filtered(lambda s: not s.planned_start_datetime and s.start_datetime):
                super(PlanningSlot, slot).write({'planned_start_datetime': slot.start_datetime})
        if state in ('3_in_progress', '4_completed'):
            moment = 'started_datetime' if state == '3_in_progress' else 'completed_datetime'
            vals = {moment: fields.Datetime.now(), **vals}
        return super().write(vals)

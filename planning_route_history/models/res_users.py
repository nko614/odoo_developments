from odoo import api, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.model
    def update_resource_live_location(self, latitude, longitude):
        stored = super().update_resource_live_location(latitude, longitude)
        if stored:
            # sudo: drivers have no access to the history; they only add their own position,
            # which the standard method above has just written on their resource with sudo too.
            self.env['planning.route.point'].sudo()._log_position(
                self.env.user.employee_id.resource_id, latitude, longitude)
        return stored

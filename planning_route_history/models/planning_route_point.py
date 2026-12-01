from datetime import timedelta

from odoo import api, fields, models

LOG_INTERVAL = timedelta(minutes=5)


class PlanningRoutePoint(models.Model):
    _name = 'planning.route.point'
    _description = "Position History"
    _order = 'date desc, id desc'
    _rec_name = 'date'

    date = fields.Datetime(required=True, readonly=True, default=fields.Datetime.now)
    user_id = fields.Many2one('res.users', string="User", required=True, readonly=True, ondelete='cascade')
    resource_id = fields.Many2one('resource.resource', string="Resource", required=True, readonly=True,
                                  ondelete='cascade')
    latitude = fields.Float(digits=(10, 7), required=True, readonly=True, aggregator=None)
    longitude = fields.Float(digits=(10, 7), required=True, readonly=True, aggregator=None)
    route_id = fields.Many2one('planning.route', string="Route", readonly=True, index='btree_not_null',
                               ondelete='set null')
    company_id = fields.Many2one(related='resource_id.company_id', store=True)

    _resource_date_idx = models.Index('(resource_id, date)')

    @api.model
    def _log_position(self, resource, latitude, longitude):
        """Keep the position the Live Map just received, unless the user already has
        a position logged in the last 5 minutes."""
        now = fields.Datetime.now()
        if self.search_count([('user_id', '=', self.env.uid), ('date', '>', now - LOG_INTERVAL)], limit=1):
            return self.browse()
        return self.create({
            'date': now,
            'user_id': self.env.uid,
            'resource_id': resource.id,
            'latitude': latitude,
            'longitude': longitude,
        })

import logging
import math
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from itertools import groupby
from zoneinfo import ZoneInfo

import requests

from odoo import api, fields, models, modules
from odoo.fields import Command
from odoo.tools import format_date

from odoo.addons.planning_field_service.models.planning_slot import _haversine_distance

_logger = logging.getLogger(__name__)

STOP_RADIUS_KM = 0.2  # a logged position this close to the customer counts as being there
OFF_ROUTE_KM = 0.5  # a deviation is being further than this from the planned route...
OFF_ROUTE_TIME = timedelta(minutes=10)  # ...for longer than this
DIRECTIONS_LIMIT = 25  # waypoints per Mapbox Directions request
MATCHING_LIMIT = 100  # positions per Mapbox Map Matching request
FALLBACK_RATIO, FALLBACK_EXTRA_KM = 2, 1.0  # a fallback Directions leg longer than 2 x straight + 1 km is a snapping artifact
MATCHING_RADIUS = 50  # meters (Mapbox maximum): phone GPS, trucks parked off the road at customers


def _offsets(points, path):
    """Distance in km from each point to the line `path` ([latitude, longitude] pairs), on a flat
    projection (precise enough at city scale)."""
    if not path:
        return [0.0] * len(points)
    km_lat, km_lon = 110.574, 111.320 * math.cos(math.radians(path[0][0]))
    flat = [(lon * km_lon, lat * km_lat) for lat, lon in path]
    segments = list(zip(flat, flat[1:])) or [(flat[0], flat[0])]
    offsets = []
    for lat, lon in points:
        px, py = lon * km_lon, lat * km_lat
        best = math.inf
        for (ax, ay), (bx, by) in segments:
            dx, dy = bx - ax, by - ay
            length = dx * dx + dy * dy
            ratio = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length)) if length else 0.0
            best = min(best, math.hypot(px - ax - ratio * dx, py - ay - ratio * dy))
        offsets.append(best)
    return offsets


def _runs(flags):
    """(first, last) index of each run of consecutive true values."""
    runs, index = [], 0
    for flag, group in groupby(flags):
        size = len(list(group))
        if flag:
            runs.append((index, index + size - 1))
        index += size
    return runs


def _path_length(path):
    return sum(_haversine_distance(*path[i], *path[i + 1]) for i in range(len(path) - 1))


def _join(legs):
    """One line through consecutive legs, without repeating the point where two legs meet."""
    path = []
    for leg in legs:
        path += leg[1:] if path and leg[:1] == path[-1:] else leg
    return path


def _actual_path(legs, coordinates):
    """Road legs matched so far, then straight lines through the positions not matched yet."""
    legs = legs + [coordinates[k:k + 2] for k in range(len(legs), len(coordinates) - 1)]
    return legs, _join(legs) or coordinates


def _local_date(utc_datetime, tz):
    return utc_datetime.replace(tzinfo=UTC).astimezone(ZoneInfo(tz)).date()


def _coordinates(partner):
    if partner.partner_latitude or partner.partner_longitude:
        return [partner.partner_latitude, partner.partner_longitude]
    return None


def _planned_path(depot, customers):
    """Start location, located customers in visit order, start location."""
    path = [coordinates for customer in customers if (coordinates := _coordinates(customer))]
    if start := _coordinates(depot):
        path = [start, *path, start]
    return path


class PlanningRoute(models.Model):
    _name = 'planning.route'
    _description = "Route"
    _order = 'date desc, resource_id'

    resource_id = fields.Many2one('resource.resource', string="Resource", required=True, readonly=True,
                                  index=True, ondelete='cascade', help="Driver or technician of the route.")
    date = fields.Date(required=True, readonly=True, help="Day of the route, in the resource's timezone.")
    company_id = fields.Many2one('res.company', required=True, readonly=True)
    partner_id = fields.Many2one(
        'res.partner', string="Start Location", readonly=True,
        help="Work address of the employee, or the company address. The planned route starts and ends here.")
    state = fields.Selection([('open', "In Progress"), ('closed', "Closed")], default='open', readonly=True,
                             help="Closed once the day is over: stops not completed are then missed or failed.")
    stop_ids = fields.One2many('planning.route.stop', 'route_id', string="Stops", readonly=True)
    point_ids = fields.One2many('planning.route.point', 'route_id', string="Positions", readonly=True)
    stop_count = fields.Integer("Planned Stops", readonly=True, help="Shifts with a customer on this day.")
    completed_count = fields.Integer("Completed", readonly=True, help="Stops whose shift is completed.")
    remaining_count = fields.Integer(
        "Remaining", readonly=True, help="Stops not completed yet while the day is not over.")
    missed_count = fields.Integer(
        "Missed or Failed", readonly=True, help="Stops not completed when the day is over.")
    point_count = fields.Integer("Logged Positions", readonly=True, help="Positions logged on this day.")
    planned_distance = fields.Float(
        "Planned Distance (km)", digits=(16, 1), readonly=True,
        help="Road distance from the start location through the stops in planned order and back, "
             "from Mapbox Directions. Straight lines when Mapbox is not set up or did not answer.")
    planned_drive = fields.Float(
        "Planned Drive Time", readonly=True,
        help="Driving time of the planned route by road, from Mapbox Directions, return to the start "
             "location included. Empty when Mapbox is not set up or did not answer.")
    actual_distance = fields.Float(
        "Actual Distance (km)", digits=(16, 1), readonly=True,
        help="Length of the logged positions matched to roads by Mapbox Map Matching. Where Mapbox "
             "cannot match positions (they are 5 minutes apart), the Mapbox Directions road path "
             "between them is used as the likely path, except for positions less than 200 m apart "
             "(standing still) and Directions paths longer than twice the straight distance plus 1 km "
             "(snapped to the wrong road), which stay straight lines. Straight lines also between "
             "positions not matched yet, or when Mapbox is not set up.")
    max_deviation = fields.Float(
        "Max. Deviation (km)", digits=(16, 1), readonly=True, aggregator='max',
        help="Largest distance between a logged position and the planned route by road (the straight "
             "planned path when there is no road route).")
    deviation_count = fields.Integer(
        "Deviations", readonly=True,
        help="Times the driver was more than 500 m from the planned route for more than 10 minutes "
             "(consecutive logged positions).")
    off_route_minutes = fields.Integer(
        "Time Off Route (minutes)", readonly=True,
        help="Total time of the deviations, from the first to the last logged position off the route.")
    # Mapbox results, so that a rebuild only asks for what changed
    planned_road = fields.Json(readonly=True)  # {'waypoints', 'path', 'durations'}
    actual_road = fields.Json(readonly=True)  # {'points': ids matched, 'legs': road path between them}
    off_route_paths = fields.Json(readonly=True)

    _resource_date_uniq = models.Constraint('UNIQUE(resource_id, date)', "There is already a route for this resource on this day.")

    @api.depends('resource_id', 'date')
    def _compute_display_name(self):
        for route in self:
            route.display_name = f"{route.resource_id.name} - {format_date(self.env, route.date)}"

    def action_update(self):
        self._build_routes(set(self.mapped('date')), self.resource_id)

    def action_open_map(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('planning_route_history.planning_route_stop_action_map')
        action['domain'] = [('route_id', '=', self.id)]
        action['display_name'] = self.display_name
        return action

    def get_map_paths(self):
        """Lines of the routes, for the map view: {route id: {'planned': [[lat, lng], ...], 'actual': [...],
        'off_route': [[[lat, lng], ...], ...]}}. Read with the access rights of the user."""
        points_by_route = self.point_ids.sorted('date').grouped('route_id')
        return {
            route.id: {
                'planned': route.planned_road['path'] if route.planned_road else route._get_planned_path(),
                'actual': _actual_path(
                    (route.actual_road or {}).get('legs', []),
                    [[p.latitude, p.longitude] for p in points_by_route.get(route, [])],
                )[1],
                'off_route': route.off_route_paths or [],
            }
            for route in self
        }

    def _get_planned_path(self):
        self.ensure_one()
        return _planned_path(self.partner_id, [stop.partner_id for stop in self.stop_ids])

    @api.model
    def _cron_build_routes(self):
        """Update the routes of today, yesterday and of any day still open; past days get closed."""
        today = fields.Date.context_today(self)
        dates = {today - timedelta(days=1), today, *self.search([('state', '=', 'open')]).mapped('date')}
        self._build_routes(dates)

    @api.model
    def _build_routes(self, dates, resources=None):
        """Create or update the routes of the given days (in the resource's timezone) from the
        shifts and the logged positions. Routes of a day that is over are closed."""
        if not dates:
            return self.browse()
        # Days are local to each resource: read one extra day on each side, then keep the
        # records whose local day is asked.
        start = datetime.combine(min(dates) - timedelta(days=1), time.min)
        end = datetime.combine(max(dates) + timedelta(days=2), time.min)
        slot_domain = [
            ('start_datetime', '>=', start), ('start_datetime', '<', end),
            ('partner_id', '!=', False), ('state', '!=', '1_draft'),
        ]
        point_domain = [('date', '>=', start), ('date', '<', end)]
        if resources:
            slot_domain.append(('resource_ids', 'in', resources.ids))
            point_domain.append(('resource_id', 'in', resources.ids))
        slots = self.env['planning.slot'].search(slot_domain)
        points = self.env['planning.route.point'].search(point_domain, order='date, id')

        data = defaultdict(lambda: ([], []))
        for slot in slots:
            for resource in slot.resource_ids:
                if resource.resource_type == 'user' and (not resources or resource in resources):
                    planned = slot.planned_start_datetime or slot.start_datetime
                    data[resource, _local_date(planned, resource.tz)][0].append(slot.id)
        for point in points:
            data[point.resource_id, _local_date(point.date, point.resource_id.tz)][1].append(point.id)
        data = {key: value for key, value in data.items() if key[1] in dates}

        route_domain = [('date', 'in', list(dates))]
        if resources:
            route_domain.append(('resource_id', 'in', resources.ids))
        routes = {(route.resource_id, route.date): route for route in self.search(route_domain)}
        for key in routes:
            data.setdefault(key, ([], []))
        missing = [key for key in data if key not in routes]
        for key, route in zip(missing, self.create([{
            'resource_id': resource.id,
            'date': date,
            'company_id': resource.company_id.id or self.env.company.id,
        } for resource, date in missing])):
            routes[key] = route

        for key, (slot_ids, point_ids) in data.items():
            routes[key]._build(self.env['planning.slot'].browse(slot_ids),
                               self.env['planning.route.point'].browse(point_ids))
        return self.browse().union(routes.values())

    def _build(self, slots, points):
        self.ensure_one()
        closed = self.date < _local_date(fields.Datetime.now(), self.resource_id.tz)
        slots = slots.sorted(lambda s: s.planned_start_datetime or s.start_datetime)
        depot = self.resource_id._get_work_location(self.company_id)
        waypoints = _planned_path(depot, [slot.partner_id for slot in slots])
        road, planned_error = False, None
        if _coordinates(depot) and len(waypoints) > 2:
            road, planned_error = self._get_planned_road(waypoints)
        planned = road['path'] if road else waypoints
        drives = iter(road['durations'] if road else [])

        stop_values = []
        for sequence, slot in enumerate(slots):
            partner = slot.partner_id
            target = _coordinates(partner)
            near = points.filtered(
                lambda p: target and _haversine_distance(p.latitude, p.longitude, *target) <= STOP_RADIUS_KM)
            arrival, departure = near[:1].date, near[-1:].date
            if slot.state == '4_completed':
                status = 'completed'
            elif not closed:
                status = 'remaining'
            else:
                status = 'failed' if near else 'missed'
            stop_values.append({
                'sequence': sequence,
                'slot_id': slot.id,
                'partner_id': partner.id,
                'planned_datetime': slot.planned_start_datetime or slot.start_datetime,
                'planned_drive': next(drives) / 3600 if road and target else 0.0,
                'arrival_datetime': arrival,
                'departure_datetime': departure,
                'time_spent': (departure - arrival).total_seconds() / 3600 if near else 0.0,
                'sign_in_datetime': slot.started_datetime,
                'complete_datetime': slot.completed_datetime,
                'status': status,
            })
        # Update stops in place, matched by shift, so their IDs stay valid in open forms.
        stop_by_slot = {stop.slot_id.id: stop.id for stop in self.stop_ids if stop.slot_id}
        stop_commands = [
            Command.update(stop_by_slot[values['slot_id']], values) if values['slot_id'] in stop_by_slot
            else Command.create(values)
            for values in stop_values
        ]
        kept = {stop_by_slot[values['slot_id']] for values in stop_values if values['slot_id'] in stop_by_slot}
        stop_commands += [Command.unlink(stop_id) for stop_id in self.stop_ids.ids if stop_id not in kept]
        statuses = [values['status'] for values in stop_values]

        coordinates = [[p.latitude, p.longitude] for p in points]
        matched, actual_error = self._get_actual_legs(points)
        legs, actual = _actual_path(matched, coordinates)
        offsets = _offsets(coordinates, planned)
        deviations = [
            (first, last) for first, last in _runs([offset > OFF_ROUTE_KM for offset in offsets])
            if points[last].date - points[first].date > OFF_ROUTE_TIME
        ]
        off_route_paths = []
        for first, last in deviations:
            # The road driven from the last position on the route to the first one back on it,
            # cut to the parts that are off the route.
            path = _join(legs[max(first - 1, 0):last + 1])
            off_route_paths += [
                path[start:end + 1] for start, end in _runs([o > OFF_ROUTE_KM for o in _offsets(path, planned)])
                if end > start
            ]
        if planned_error or actual_error:
            _logger.warning("Route %s: %s", self.display_name, planned_error or actual_error)

        self.write({
            'state': 'closed' if closed else 'open',
            'partner_id': depot.id,
            'stop_ids': stop_commands,
            'stop_count': len(stop_values),
            'completed_count': statuses.count('completed'),
            'remaining_count': statuses.count('remaining'),
            'missed_count': statuses.count('missed') + statuses.count('failed'),
            'point_count': len(points),
            'planned_road': road,
            'planned_distance': _path_length(planned),
            'planned_drive': sum(road['durations']) / 3600 if road else 0.0,
            'actual_road': {'points': points.ids[:len(matched) + 1], 'legs': matched} if matched else False,
            'actual_distance': _path_length(actual),
            'max_deviation': max(offsets, default=0.0),
            'deviation_count': len(deviations),
            'off_route_minutes': round(sum(
                (points[last].date - points[first].date).total_seconds() / 60 for first, last in deviations)),
            'off_route_paths': off_route_paths,
        })
        points.route_id = self

    def _get_planned_road(self, waypoints):
        """Road route through `waypoints` from Mapbox Directions: ({'waypoints', 'path', 'durations'
        (seconds per leg)}, error). Mapbox is called only when the waypoints changed; False when it
        could not give the route, so that the next build asks again."""
        if self.planned_road and self.planned_road['waypoints'] == waypoints:
            return self.planned_road, None
        legs, error = self._fetch_directions_legs(waypoints)
        if not legs or not all(legs):
            return False, error
        return {
            'waypoints': waypoints,
            'path': _join([leg['path'] for leg in legs]),
            'durations': [leg['duration'] for leg in legs],
        }, None

    def _get_actual_legs(self, points):
        """Road path between each pair of consecutive positions, ([path, ...], error). Positions
        matched at a previous build are kept; the next ones are sent to Mapbox Map Matching in
        chunks, each starting at the last matched position so that the line joins. Pairs Map
        Matching cannot match get the Mapbox Directions path."""
        done = self.actual_road
        legs = done['legs'] if done and points.ids[:len(done['points'])] == done['points'] else []
        coordinates = [[p.latitude, p.longitude] for p in points]
        while len(legs) < len(coordinates) - 1:
            chunk = coordinates[len(legs):len(legs) + MATCHING_LIMIT]
            chunk_legs, error = self._fetch_mapbox_legs('matching', chunk)
            straight = [_haversine_distance(*a, *b) for a, b in zip(chunk, chunk[1:])]
            # Unmatched pairs closer than a stop radius are standing still: they stay straight lines.
            moving = [leg is None and straight[i] >= STOP_RADIUS_KM for i, leg in enumerate(chunk_legs or [])]
            for first, last in _runs(moving):
                directions, error = self._fetch_directions_legs(chunk[first:last + 2])
                if directions is None:
                    chunk_legs = None
                    break
                chunk_legs[first:last + 1] = [
                    leg if leg and _path_length(leg['path'])
                    <= FALLBACK_RATIO * straight[first + i] + FALLBACK_EXTRA_KM else None
                    for i, leg in enumerate(directions)
                ]
            if chunk_legs is None:
                return legs, error
            # A pair Directions cannot route either stays a straight line.
            legs = legs + [leg['path'] if leg else chunk[i:i + 2] for i, leg in enumerate(chunk_legs)]
        return legs, None

    @api.model
    def _fetch_directions_legs(self, coordinates):
        """Mapbox Directions legs through `coordinates`, in requests of up to 25 waypoints."""
        legs = []
        for start in range(0, len(coordinates) - 1, DIRECTIONS_LIMIT - 1):
            chunk_legs, error = self._fetch_mapbox_legs('directions', coordinates[start:start + DIRECTIONS_LIMIT])
            if chunk_legs is None:
                return None, error
            legs += chunk_legs
        return legs, None

    @api.model
    def _fetch_mapbox_legs(self, service, coordinates):
        """Driving path between each pair of consecutive `coordinates` ([latitude, longitude]) from
        Mapbox `service` ('directions' or 'matching'). Returns (legs, error): one {'path': [[lat, lng],
        ...], 'duration': seconds} per pair, None for a pair Mapbox could not route or match; legs is
        None when Mapbox could not be used (no token, not reachable, refused)."""
        if modules.module.current_test or not self.env.registry.ready:
            return None, None
        # sudo: the token is a system parameter; it is only sent to Mapbox
        token = self.env['ir.config_parameter'].sudo().get_str('web_enterprise.token_map_box')
        if not token:
            return None, None
        params = {'access_token': token, 'geometries': 'geojson', 'overview': 'false', 'steps': 'true'}
        if service == 'matching':
            params['radiuses'] = ';'.join([str(MATCHING_RADIUS)] * len(coordinates))
        waypoints = ';'.join(f'{longitude},{latitude}' for latitude, longitude in coordinates)
        try:
            response = requests.get(
                f'https://api.mapbox.com/{service}/v5/mapbox/driving/{waypoints}', params=params, timeout=30)
            data = response.json()
        except requests.exceptions.RequestException:
            # The exception text holds the URL, with the token: only a generic message is returned.
            return None, self.env['planning.slot']._handle_mapbox_error(0)
        except ValueError:
            data = {}
        # 422: the points cannot be matched or routed (too far apart, ...): handled as unmatched pairs.
        if not response.ok and response.status_code != 422:
            return None, self.env['planning.slot']._handle_mapbox_error(response.status_code, data)
        if service == 'directions':
            routes = data.get('routes', [])[:1]
            tracepoints = [{'matchings_index': 0, 'waypoint_index': i} for i in range(len(coordinates))] if routes else []
        else:
            routes, tracepoints = data.get('matchings', []), data.get('tracepoints') or []
        legs = [None] * (len(coordinates) - 1)
        for index, (start, end) in enumerate(zip(tracepoints, tracepoints[1:])):
            if (start and end and start['matchings_index'] == end['matchings_index']
                    and end['waypoint_index'] == start['waypoint_index'] + 1):
                leg = routes[start['matchings_index']]['legs'][start['waypoint_index']]
                legs[index] = {
                    'path': _join([[[lat, lng] for lng, lat in step['geometry']['coordinates']] for step in leg['steps']]),
                    'duration': leg['duration'],
                }
        return legs, None

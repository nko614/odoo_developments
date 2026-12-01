from datetime import date, datetime, timedelta
from unittest.mock import Mock, call, patch

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, freeze_time, new_test_user, tagged

from odoo.addons.planning_field_service.models.planning_slot import _haversine_distance

DEPOT = (27.954547, -82.401878)
CUSTOMER_A = (27.9447525, -82.5162814)
CUSTOMER_B = (27.893544, -82.489922)
CUSTOMER_C = (28.0117718, -82.4513944)
DETOUR = (27.99, -82.70)
KM_LAT = 110.574  # km per degree of latitude, as the module measures


def _road(a, b):
    """Fake road between two points: north-south first, then east-west."""
    return [list(a), [b[0], a[1]], list(b)]


def _length(path):
    return sum(_haversine_distance(*path[i], *path[i + 1]) for i in range(len(path) - 1))


def fake_mapbox(unmatched=(), long=()):
    """Fake `_fetch_mapbox_legs`: Directions gives the fake road of each pair with a drive of 5, 10,
    15, ... minutes; Map Matching gives the same, except for the pairs starting at the
    coordinates in `unmatched`. Directions goes 11 km north and back for pairs starting in `long`."""
    def fetch(service, coordinates):
        return [
            None if service == 'matching' and tuple(a) in unmatched else
            {'path': [list(a), [a[0] + 0.1, a[1]], list(b)], 'duration': 600} if tuple(a) in long else
            {'path': _road(a, b), 'duration': 300 * (index + 1)}
            for index, (a, b) in enumerate(zip(coordinates, coordinates[1:]))
        ], None
    return fetch


@tagged('post_install', '-at_install')
class TestRouteHistory(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['res.config.settings'].create({'group_field_service_allow_geolocation': True}).execute()

        def partner(name, coordinates):
            return cls.env['res.partner'].create({
                'name': name, 'partner_latitude': coordinates[0], 'partner_longitude': coordinates[1]})

        cls.depot = partner("Depot", DEPOT)
        cls.customer_a = partner("Customer A", CUSTOMER_A)
        cls.customer_b = partner("Customer B", CUSTOMER_B)
        cls.customer_c = partner("Customer C", CUSTOMER_C)
        cls.driver = new_test_user(cls.env, login='driver', groups='planning.group_planning_user', tz='UTC')
        cls.manager = new_test_user(cls.env, login='dispatcher', groups='planning.group_planning_manager')
        cls.employee = cls.env['hr.employee'].create({
            'name': "Driver", 'user_id': cls.driver.id, 'address_id': cls.depot.id, 'tz': 'UTC'})
        cls.resource = cls.employee.resource_id

    def _slot(self, partner, start, end, state='2_published'):
        return self.env['planning.slot'].create({
            'resource_ids': self.resource.ids, 'partner_id': partner.id,
            'start_datetime': start, 'end_datetime': end, 'state': state})

    def _points(self, *timed_coordinates):
        return self.env['planning.route.point'].create([{
            'date': moment, 'user_id': self.driver.id, 'resource_id': self.resource.id,
            'latitude': coordinates[0], 'longitude': coordinates[1],
        } for moment, coordinates in timed_coordinates])

    def _route(self, day):
        return self.env['planning.route'].search([('resource_id', '=', self.resource.id), ('date', '=', day)])

    def _patch_mapbox(self, fetch):
        return patch.object(type(self.env['planning.route']), '_fetch_mapbox_legs', side_effect=fetch)

    def test_live_location_is_logged_at_most_every_five_minutes(self):
        self._slot(self.customer_a, datetime(2026, 12, 1, 8), datetime(2026, 12, 1, 18))
        update = self.env['res.users'].with_user(self.driver).update_resource_live_location
        History = self.env['planning.route.point']
        with freeze_time('2026-12-01 10:00:00'):
            self.assertTrue(update(*CUSTOMER_A))
        with freeze_time('2026-12-01 10:04:00'):
            self.assertTrue(update(*CUSTOMER_B), "The standard Live Map still gets every position")
        self.assertEqual(self.resource.live_latitude, CUSTOMER_B[0])
        self.assertRecordValues(History.search([('resource_id', '=', self.resource.id)]), [{
            'date': datetime(2026, 12, 1, 10), 'user_id': self.driver.id,
            'latitude': CUSTOMER_A[0], 'longitude': CUSTOMER_A[1],
        }])
        with freeze_time('2026-12-01 10:05:01'):
            update(*CUSTOMER_C)
        self.assertEqual(History.search_count([('resource_id', '=', self.resource.id)]), 2)

    def test_position_outside_shifts_is_not_logged(self):
        with freeze_time('2026-12-01 10:00:00'):
            self.assertFalse(self.env['res.users'].with_user(self.driver).update_resource_live_location(*DEPOT))
        self.assertFalse(self.env['planning.route.point'].search([('resource_id', '=', self.resource.id)]))

    def test_one_day_cleanup_keeps_history(self):
        self._slot(self.customer_a, datetime(2026, 12, 1, 8), datetime(2026, 12, 1, 18))
        with freeze_time('2026-12-01 10:00:00'):
            self.env['res.users'].with_user(self.driver).update_resource_live_location(*CUSTOMER_A)
        with freeze_time('2026-12-03 03:00:00'):
            self.env['resource.resource']._cron_remove_outdated_live_location()
        self.assertFalse(self.resource.live_location_last_update)
        self.assertEqual(self.env['planning.route.point'].search_count([('resource_id', '=', self.resource.id)]), 1)

    def test_auto_check_out_keeps_history(self):
        if self.env['ir.module.module']._get('planning_field_service_hr_attendance').state != 'installed':
            self.skipTest("The auto check-out comes with planning_field_service_hr_attendance")
        self._slot(self.customer_a, datetime(2026, 12, 1, 8), datetime(2026, 12, 1, 18))
        with freeze_time('2026-12-01 10:00:00'):
            self.env['res.users'].with_user(self.driver).update_resource_live_location(*CUSTOMER_A)
            self.env['hr.attendance'].create({
                'employee_id': self.employee.id, 'check_in': datetime(2026, 12, 1, 8),
                'check_out': datetime(2026, 12, 1, 9, 59), 'out_mode': 'auto_check_out'})
            self.env['hr.attendance']._cron_auto_check_out()
        self.assertFalse(self.resource.live_location_last_update, "the standard auto check-out erased the live location")
        self.assertEqual(self.env['planning.route.point'].search_count([('resource_id', '=', self.resource.id)]), 1)

    def test_start_keeps_planned_time(self):
        slot = self._slot(self.customer_a, datetime(2026, 12, 1, 9), datetime(2026, 12, 1, 10))
        with freeze_time('2026-12-01 09:20:00'):
            slot.action_sign_in()
        self.assertEqual(slot.start_datetime, datetime(2026, 12, 1, 9, 20))
        self.assertEqual(slot.planned_start_datetime, datetime(2026, 12, 1, 9))

    def test_status_bar_change_records_times(self):
        """Started and Completed come from the state change, also when the shift times do not move."""
        slot = self._slot(self.customer_a, datetime(2026, 12, 1, 9), datetime(2026, 12, 1, 10))
        with freeze_time('2026-12-01 09:10:00'):
            slot.state = '3_in_progress'
        with freeze_time('2026-12-01 09:40:00'):
            slot._action_complete(from_status_bar=True)
        self.assertRecordValues(slot, [{
            'start_datetime': datetime(2026, 12, 1, 9), 'end_datetime': datetime(2026, 12, 1, 10),
            'started_datetime': datetime(2026, 12, 1, 9, 10), 'completed_datetime': datetime(2026, 12, 1, 9, 40),
        }])

    @freeze_time('2026-12-01 12:00:00')
    def test_past_route(self):
        day = date(2026, 11, 30)
        slot_a = self._slot(self.customer_a, datetime(2026, 11, 30, 9), datetime(2026, 11, 30, 9, 30))
        with freeze_time('2026-11-30 08:55:00'):
            slot_a.action_sign_in()
        with freeze_time('2026-11-30 09:25:00'):
            slot_a.action_complete()
        self._slot(self.customer_b, datetime(2026, 11, 30, 10), datetime(2026, 11, 30, 10, 30))
        self._slot(self.customer_c, datetime(2026, 11, 30, 11), datetime(2026, 11, 30, 11, 30))
        path = [
            (datetime(2026, 11, 30, 8, 0), DEPOT),
            (datetime(2026, 11, 30, 8, 50), (CUSTOMER_A[0] + 0.0005, CUSTOMER_A[1])),  # 55 m away
            (datetime(2026, 11, 30, 9, 10), CUSTOMER_A),
            (datetime(2026, 11, 30, 9, 30), (CUSTOMER_A[0], CUSTOMER_A[1] + 0.001)),  # 98 m away
            (datetime(2026, 11, 30, 10, 5), CUSTOMER_B),
            (datetime(2026, 11, 30, 10, 15), CUSTOMER_B),
            (datetime(2026, 11, 30, 11, 0), DETOUR),
            (datetime(2026, 11, 30, 12, 0), DEPOT),
        ]
        self._points(*path)
        self.env['planning.route']._build_routes({day}, self.resource)
        route = self._route(day)

        self.assertRecordValues(route, [{
            'state': 'closed', 'partner_id': self.depot.id, 'stop_count': 3, 'completed_count': 1,
            'remaining_count': 0, 'missed_count': 2, 'point_count': 8,
        }])
        self.assertRecordValues(route.stop_ids, [{
            'partner_id': self.customer_a.id, 'status': 'completed',
            'planned_datetime': datetime(2026, 11, 30, 9),
            'arrival_datetime': datetime(2026, 11, 30, 8, 50),
            'departure_datetime': datetime(2026, 11, 30, 9, 30),
            'time_spent': 40 / 60,
            'sign_in_datetime': datetime(2026, 11, 30, 8, 55),
            'complete_datetime': datetime(2026, 11, 30, 9, 25),
        }, {
            'partner_id': self.customer_b.id, 'status': 'failed',
            'planned_datetime': datetime(2026, 11, 30, 10),
            'arrival_datetime': datetime(2026, 11, 30, 10, 5),
            'departure_datetime': datetime(2026, 11, 30, 10, 15),
            'time_spent': 10 / 60,
            'sign_in_datetime': False, 'complete_datetime': False,
        }, {
            'partner_id': self.customer_c.id, 'status': 'missed',
            'planned_datetime': datetime(2026, 11, 30, 11),
            'arrival_datetime': False, 'departure_datetime': False, 'time_spent': 0,
            'sign_in_datetime': False, 'complete_datetime': False,
        }])

        def length(points):
            return sum(_haversine_distance(*points[i], *points[i + 1]) for i in range(len(points) - 1))
        self.assertAlmostEqual(route.planned_distance, length([DEPOT, CUSTOMER_A, CUSTOMER_B, CUSTOMER_C, DEPOT]), 1)
        self.assertAlmostEqual(route.actual_distance, length([coordinates for _moment, coordinates in path]), 1)
        # The detour is about 18 km west of the closest planned leg (customer C back to the depot is east).
        self.assertGreater(route.max_deviation, 15)
        self.assertLess(route.max_deviation, 25)

        paths = route.with_user(self.manager).get_map_paths()[route.id]
        self.assertEqual(len(paths['planned']), 5)
        self.assertEqual(len(paths['actual']), 8)

    @freeze_time('2026-12-01 12:00:00')
    def test_today_route_is_open(self):
        self._slot(self.customer_a, datetime(2026, 12, 1, 15), datetime(2026, 12, 1, 16))
        self._points((datetime(2026, 12, 1, 11, 55), DEPOT))
        self.env['planning.route']._cron_build_routes()
        route = self._route(date(2026, 12, 1))
        self.assertRecordValues(route, [{'state': 'open', 'remaining_count': 1, 'missed_count': 0, 'point_count': 1}])
        self.assertEqual(route.stop_ids.status, 'remaining')
        self.assertEqual(route.max_deviation, 0)

        with freeze_time('2026-12-02 01:00:00'):
            self.env['planning.route']._cron_build_routes()
        self.assertRecordValues(route, [{'state': 'closed', 'remaining_count': 0, 'missed_count': 1}])
        self.assertEqual(route.stop_ids.status, 'missed')

    @freeze_time('2026-12-01 12:00:00')
    def test_rebuild_keeps_stop_ids(self):
        day = date(2026, 12, 1)
        slot_a = self._slot(self.customer_a, datetime(2026, 12, 1, 9), datetime(2026, 12, 1, 10))
        slot_b = self._slot(self.customer_b, datetime(2026, 12, 1, 14), datetime(2026, 12, 1, 15))
        self.env['planning.route']._build_routes({day}, self.resource)
        route = self._route(day)
        stops = route.stop_ids
        self.assertEqual(stops.slot_id, slot_a | slot_b)

        slot_a.action_sign_in()
        self.env['planning.route']._build_routes({day}, self.resource)
        route.action_update()
        self.assertEqual(route.stop_ids, stops)
        self.assertTrue(stops[0].sign_in_datetime)

        slot_b.unlink()
        slot_c = self._slot(self.customer_c, datetime(2026, 12, 1, 16), datetime(2026, 12, 1, 17))
        route.action_update()
        self.assertEqual(route.stop_ids[0], stops[0])
        self.assertFalse(stops[1].exists())
        self.assertEqual(route.stop_ids.slot_id, slot_a | slot_c)
        self.assertEqual(route.stop_count, 2)

    def test_access(self):
        self._points((datetime(2026, 12, 1, 8), DEPOT))
        self.env['planning.route']._build_routes({date(2026, 12, 1)})
        with self.assertRaises(AccessError):
            self.env['planning.route.point'].with_user(self.driver).search([])
        with self.assertRaises(AccessError):
            self.env['planning.route'].with_user(self.driver).search([])
        route = self.env['planning.route'].with_user(self.manager).search([('resource_id', '=', self.resource.id)])
        self.assertEqual(route.point_count, 1)
        route.action_update()

    @freeze_time('2026-12-01 12:00:00')
    def test_planned_route_by_road(self):
        """One Directions call depot > stops in shift order > depot gives the planned road, its
        distance and the drive before each stop; it is called again only when the stops change."""
        day = date(2026, 11, 30)
        self.assertEqual(self.env['planning.route']._fetch_mapbox_legs('directions', [DEPOT, CUSTOMER_A]), (None, None),
                         "no outgoing call in tests")
        self._slot(self.customer_a, datetime(2026, 11, 30, 9), datetime(2026, 11, 30, 9, 30))
        slot_b = self._slot(self.customer_b, datetime(2026, 11, 30, 10), datetime(2026, 11, 30, 10, 30))
        waypoints = [list(DEPOT), list(CUSTOMER_A), list(CUSTOMER_B), list(DEPOT)]
        with self._patch_mapbox(lambda service, coordinates: (None, "Mapbox could not be reached.")) as mapbox, \
                self.assertLogs('odoo.addons.planning_route_history.models.planning_route', 'WARNING'):
            self.env['planning.route']._build_routes({day}, self.resource)
        route = self._route(day)
        mapbox.assert_called_once_with('directions', waypoints)
        self.assertAlmostEqual(route.planned_distance, _length(waypoints), delta=0.05, msg="straight lines when Mapbox fails")
        self.assertFalse(route.planned_road)

        with self._patch_mapbox(fake_mapbox()) as mapbox:
            route.action_update()
            mapbox.assert_called_once_with('directions', waypoints)
            road = [waypoints[0]] + [point for a, b in zip(waypoints, waypoints[1:]) for point in _road(a, b)[1:]]
            self.assertAlmostEqual(route.planned_distance, _length(road), delta=0.05)
            self.assertAlmostEqual(route.planned_drive, (300 + 600 + 900) / 3600)
            self.assertEqual(route.stop_ids.mapped('planned_drive'), [300 / 3600, 600 / 3600])
            self.assertEqual(route.get_map_paths()[route.id]['planned'], road)

            route.action_update()
            self.assertEqual(mapbox.call_count, 1, "same stops: Mapbox is not called again")

            slot_b.write({'start_datetime': datetime(2026, 11, 30, 8), 'end_datetime': datetime(2026, 11, 30, 8, 30)})
            route.action_update()
            self.assertEqual(mapbox.call_args, call('directions', [list(DEPOT), list(CUSTOMER_B), list(CUSTOMER_A), list(DEPOT)]))
            self.assertEqual(mapbox.call_count, 2, "new order: Mapbox is called again")
        self.assertEqual(route.stop_ids.sorted('sequence').mapped('partner_id'), self.customer_b + self.customer_a)
        self.assertEqual(route.stop_ids.sorted('sequence').mapped('planned_drive'), [300 / 3600, 600 / 3600])

    @freeze_time('2026-12-01 12:00:00')
    def test_actual_route_matching(self):
        """Positions go to Map Matching in chunks of 100 that overlap by one position, only the new
        ones at each build; pairs it cannot match get the Directions road between them, unless they
        stand still (less than 200 m apart) or Directions goes far around (snapping artifact)."""
        day = date(2026, 11, 30)
        coordinates = [[DEPOT[0], round(DEPOT[1] - 0.003 * i, 7)] for i in range(103)]
        coordinates[6] = [round(DEPOT[0] + 0.0005, 7), coordinates[5][1]]  # 55 m from position 5: standing
        points = self._points(*[(datetime(2026, 11, 30) + timedelta(minutes=5 * i), c) for i, c in enumerate(coordinates[:101])])
        unmatched = {tuple(coordinates[i]) for i in (1, 2, 5, 6, 7)}
        with self._patch_mapbox(fake_mapbox(unmatched=unmatched, long={tuple(coordinates[7])})) as mapbox:
            self.env['planning.route']._build_routes({day}, self.resource)
            self.assertEqual(mapbox.call_args_list, [
                call('matching', coordinates[:100]),
                call('directions', coordinates[1:4]),
                call('directions', coordinates[6:9]),  # not the standing pair 5-6
                call('matching', coordinates[99:101]),
            ])
            route = self._route(day)
            self.assertEqual(route.actual_road['points'], points.ids)
            # Pairs 5-6 (standing) and 7-8 (Directions 22 km for 0.3 km) stay straight lines.
            path = coordinates[:1] + [
                point for i, (a, b) in enumerate(zip(coordinates[:101], coordinates[1:101]))
                for point in ([b] if i in (5, 7) else _road(a, b)[1:])
            ]
            self.assertAlmostEqual(route.actual_distance, _length(path), delta=0.05)
            self.assertEqual(route.get_map_paths()[route.id]['actual'], path)

            new_points = self._points(*[(datetime(2026, 11, 30) + timedelta(minutes=5 * i), coordinates[i]) for i in (101, 102)])
            mapbox.reset_mock()
            route.action_update()
            mapbox.assert_called_once_with('matching', coordinates[100:103])
            route.action_update()
            mapbox.assert_called_once()
        self.assertEqual(route.actual_road['points'], (points + new_points).ids)
        self.assertEqual(points.mapped('longitude'), [c[1] for c in coordinates[:101]], "logged positions are kept as they are")

    @freeze_time('2026-12-01 12:00:00')
    def test_no_token(self):
        """Without a Mapbox token nothing is sent to Mapbox and nothing is logged: the route keeps
        straight lines."""
        self.env['ir.config_parameter'].sudo().set_str('web_enterprise.token_map_box', '')
        day = date(2026, 11, 30)
        self._slot(self.customer_a, datetime(2026, 11, 30, 9), datetime(2026, 11, 30, 9, 30))
        self._points((datetime(2026, 11, 30, 8), DEPOT), (datetime(2026, 11, 30, 9), CUSTOMER_A))
        with patch('odoo.modules.module.current_test', None), \
                patch('odoo.addons.planning_route_history.models.planning_route.requests.get') as get, \
                self.assertNoLogs('odoo.addons.planning_route_history', 'DEBUG'):
            self.env['planning.route']._build_routes({day}, self.resource)
        get.assert_not_called()
        route = self._route(day)
        self.assertFalse(route.planned_road)
        planned = [list(DEPOT), list(CUSTOMER_A), list(DEPOT)]
        self.assertEqual(route.get_map_paths()[route.id]['planned'], planned)
        self.assertAlmostEqual(route.planned_distance, _length(planned), delta=0.05)
        self.assertAlmostEqual(route.actual_distance, _length([DEPOT, CUSTOMER_A]), delta=0.05)

    def test_mapbox_response(self):
        """Legs are read per pair of consecutive positions: a position Map Matching leaves out, or
        the change to another matching, leaves the pair unmatched."""
        self.env['ir.config_parameter'].sudo().set_str('web_enterprise.token_map_box', 'fake-token')
        leg = {'steps': [{'geometry': {'coordinates': [[-82.40, 27.95], [-82.41, 27.96]]}},
                         {'geometry': {'coordinates': [[-82.41, 27.96], [-82.42, 27.96]]}}], 'duration': 120.0}
        response = Mock(ok=True, status_code=200, json=lambda: {
            'code': 'Ok',
            'matchings': [{'legs': [leg]}, {'legs': [leg]}],
            'tracepoints': [
                {'matchings_index': 0, 'waypoint_index': 0}, {'matchings_index': 0, 'waypoint_index': 1},
                None,
                {'matchings_index': 1, 'waypoint_index': 0}, {'matchings_index': 1, 'waypoint_index': 1},
            ],
        })
        with patch('odoo.modules.module.current_test', None), \
                patch('odoo.addons.planning_route_history.models.planning_route.requests.get', return_value=response) as get:
            legs, error = self.env['planning.route']._fetch_mapbox_legs('matching', [DEPOT] * 5)
        self.assertIn('/matching/v5/mapbox/driving/', get.call_args.args[0])
        self.assertIsNone(error)
        expected = {'path': [[27.95, -82.40], [27.96, -82.41], [27.96, -82.42]], 'duration': 120.0}
        self.assertEqual(legs, [expected, None, None, expected])

    @freeze_time('2026-12-01 12:00:00')
    def test_deviation(self):
        """A deviation is consecutive positions more than 500 m from the planned road for more than
        10 minutes."""
        day = date(2026, 11, 30)
        west = (DEPOT[0], DEPOT[1] - 0.1)
        customer = self.env['res.partner'].create({'name': "West", 'partner_latitude': west[0], 'partner_longitude': west[1]})
        self._slot(customer, datetime(2026, 11, 30, 11), datetime(2026, 11, 30, 11, 30))
        north = DEPOT[0] + 0.02  # the planned road runs 2.2 km north of the straight line

        def road(service, coordinates):
            if service == 'matching':
                return None, None
            return [{'path': [list(a), [north, a[1]], [north, b[1]], list(b)], 'duration': 600}
                    for a, b in zip(coordinates, coordinates[1:])], None

        offsets = [0, 0.51, 0.51, 0.51, 0, 0.51, 0.51, 0.51, 0.51, 0, 0.49, 0.49, 0.49, 0.49, 0.49, 0]
        points = self._points(*[
            (datetime(2026, 11, 30, 8) + timedelta(minutes=5 * i), (north + offset / KM_LAT, DEPOT[1] - 0.05))
            for i, offset in enumerate(offsets)
        ])
        with self._patch_mapbox(road):
            self.env['planning.route']._build_routes({day}, self.resource)
        route = self._route(day)
        # 0.51 km for 10 minutes: no; 0.51 km for 15 minutes: yes; 0.49 km for 20 minutes: no.
        self.assertRecordValues(route, [{'deviation_count': 1, 'off_route_minutes': 15, 'max_deviation': 0.5}])
        self.assertEqual(route.off_route_paths, [[[p.latitude, p.longitude] for p in points[5:9]]])

{
    'name': "Route History: Planned vs Actual GPS Routes",
    'version': '20.0.1.0.0',
    'category': 'Human Resources/Planning',
    'summary': "Keep the positions of the Field Service Live Map and compare planned and driven routes per day",
    'description': """
Keeps the positions that the Field Service Live Map receives (at most one per user every
5 minutes) and builds one route per resource and day: planned stops from the shifts, the
driven path, distances, arrival and departure at each customer, and stop status.
With a Mapbox token, planned and driven routes follow the roads; without one they are
straight lines.
""",
    'depends': ['planning_field_service'],
    'data': [
        'security/ir.access.csv',
        'data/ir_cron.xml',
        'views/planning_route_views.xml',
        'views/res_config_settings_views.xml',
    ],
    'demo': ['demo/planning_route_history_demo.xml'],
    'assets': {
        'web.assets_backend': [
            'planning_route_history/static/src/time_field.js',
        ],
        'web.assets_backend_lazy': [
            'planning_route_history/static/src/route_map_view.js',
        ],
    },
    'images': [
        'static/description/banner.png',
        'static/description/screenshot_route_map.png',
        'static/description/screenshot_route_form.png',
        'static/description/screenshot_route_list.png',
        'static/description/screenshot_settings.png',
    ],
    'author': "Nicholas Kosinski",
    'website': "https://github.com/nko614/odoo_developments",
    'support': "nko@odoo.com",
    'license': 'OPL-1',
    'price': 1299.0,
    'currency': 'USD',
}

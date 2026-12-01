{
    'name': "Driver Deposit Report for Batch Transfers",
    'version': '20.0.1.0.0',
    'category': 'Supply Chain/Inventory',
    'summary': "Payments collected by drivers on batch transfers, deposit variance, deposit report and document register",
    'description': """
Links customer payments to the batch transfer (route) on which the driver collected them, with
a collection type (cash, check, money order) and a check or money order number. The batch
transfer gets a Deposit List tab with the deliveries, the payments collected, the cash counted
and the deposit variance, and two printed reports: Deposit Report and Document Register.
""",
    'depends': ['sale_stock', 'stock_fleet'],
    'data': [
        'report/deposit_reports.xml',
        'views/account_payment_views.xml',
        'views/stock_picking_batch_views.xml',
        'wizard/account_payment_register_views.xml',
    ],
    'demo': ['demo/stock_batch_deposit_demo.xml'],
    'images': [
        'static/description/banner.png',
        'static/description/screenshot_deposit_list.png',
        'static/description/screenshot_deposit_report.png',
        'static/description/screenshot_document_register.png',
        'static/description/screenshot_register_payment.png',
        'static/description/screenshot_payments.png',
    ],
    'author': "Nicholas Kosinski",
    'website': "https://github.com/nko614/odoo_developments",
    'support': "nko@odoo.com",
    'license': 'OPL-1',
    'price': 249.0,
    'currency': 'USD',
}

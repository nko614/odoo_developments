{
    'name': 'Bookkeeping Tools for MCP and Odoo AI - Sales',
    'version': '20.0.1.0.0',
    'category': 'Sales/Sales',
    'summary': 'MCP and AI agent tools to create, send and confirm quotations',
    'description': """
Adds tools to the Bookkeeping Tools module for databases with the Sales app. An MCP client such
as Claude, or the Bookkeeper agent in Odoo, can create quotations (estimates), send them by email
with the quotation template, and confirm them, optionally creating the draft invoice.
Installed automatically when Sales and Bookkeeping Tools for MCP and Odoo AI are both installed.
""",
    'depends': ['mcp_bookkeeping', 'sale'],
    'data': [
        'data/ir_actions_server_data.xml',
        'data/ai_skill_data.xml',
    ],
    'auto_install': True,
    'images': ['static/description/banner.png'],
    'author': 'Nicholas Kosinski',
    'maintainer': 'Nicholas Kosinski',
    'website': 'https://github.com/nko614/odoo_developments',
    'license': 'OPL-1',
}

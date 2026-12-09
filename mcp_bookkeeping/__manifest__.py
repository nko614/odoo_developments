{
    'name': 'Bookkeeping Tools for MCP and Odoo AI',
    'version': '20.0.1.0.0',
    'category': 'Accounting/Accounting',
    'summary': 'MCP and AI agent tools to review bank transactions, enter bills and invoices, '
               'register payments, send reminders and read financial reports',
    'description': """
Adds bookkeeping tools to the Odoo MCP server (module AI MCP Server) and to Odoo AI.
An MCP client such as Claude connected to the database can then:

* read the Profit and Loss, Balance Sheet, Cash Flow Statement and aged receivable and payable
  reports for a period;
* list bank transactions that are not reconciled, find the open invoices, bills and payments
  that match them, match them or book them on an account, as in the bank reconciliation screen;
* create reconciliation models (bank rules) and run them on open transactions;
* import bank transactions;
* create customer invoices, vendor bills and credit notes, post them, send them by email,
  register payments and attach receipts;
* get the online payment link of an invoice or quotation;
* send payment reminders with the follow-up levels set in Accounting.

Each tool is a server action marked Available in MCP. Write tools are marked as such, so the
MCP client asks the user before it runs them. Tools run with the access rights of the connected
user. The module also adds skills that describe each workflow step by step and a Bookkeeper
agent that uses them inside Odoo.
""",
    'depends': ['ai_mcp', 'account_followup', 'account_payment'],
    'data': [
        'data/ir_actions_server_data.xml',
        'data/ai_skill_data.xml',
        'data/ai_agent_data.xml',
    ],
    'images': ['static/description/banner.png'],
    'author': 'Nicholas Kosinski',
    'maintainer': 'Nicholas Kosinski',
    'website': 'https://github.com/nko614/odoo_developments',
    'license': 'OPL-1',
    'price': 199.0,
    'currency': 'USD',
}

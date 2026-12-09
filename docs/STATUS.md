# mcp_accountant: status

Branch `dev/mcp_accountant`, created from `dev/mcp_bookkeeping` (same commit as `20.0`, a13a0e0).
Status on 2026-12-08: research and design only. No module code, tests, test database, server,
tunnel or API key exists yet.

## What is built

Nothing in code. This file records what was read in the Odoo 20 source
(`~/Desktop/odoo/odoo20`, enterprise at d4bb05d6803) and the design that follows from it.

## What is tested

Nothing.

## Half done

Nothing. The `mcp_bookkeeping` fix (match candidates returns a list, so an empty result becomes
"The operation has been executed successfully." over MCP) is not done. Fix: return
`{'items': [...]}` from `_ai_tool_bookkeeping_bank_match_candidates`, update its test and tool
description, bump `mcp_bookkeeping` to 20.0.1.0.1. Do it on `dev/mcp_bookkeeping`, then rebase this
branch on it.

## Findings from the source

### AI framework (enterprise `ai`, `ai_mcp`, `ai_agentic`)

- Code tools get `ai` (the tools context). Over MCP it is `{'tool_request_confirmed': True}`
  (`ai_mcp/models/ai_mcp_request_dispatcher.py:78`). In an Odoo AI chat it has `session_id`,
  `auto_confirm` and `tool_request_confirmed`.
- Odoo AI does not ask confirmation for code tools. A tool can ask by setting
  `ai['user_input_request'] = make_confirmation_request_preview(env, body)`
  (`ai/utils/ai_utils.py:864`) and returning None when `ai['tool_request_confirmed']` is false;
  the session calls it again after the user clicks Yes (`_ai_tool_update_records` does this).
- Scheduled agent runs: `base.automation` with `ai_agent_id`, `model_id` =
  `ai.automation.trigger`, `trigger='on_time'`, `trg_date_id` = `ai.automation.trigger.prev_trigger_date`,
  `trg_date_range` + `trg_date_range_type` (minutes/hour/day/month; no week, use 7 days),
  `ai_next_trigger_date` (inverse creates the `ai.automation.trigger` row), `ai_action_prompt`
  (inverse creates the server action with `state='ai'`). Source:
  `ai_agentic/models/base_automation.py`, `ai_agentic/models/ir_actions_server.py`.
- Scheduled runs set `auto_confirm=True` and context `ai_automation_run=True`; the session runs as
  `request_user_id` = the cron user (`ai/models/ai_session.py:519,566`). The base_automation cron
  runs as `base.user_root`, which has no groups in v20 (`base/data/res_users_data.xml`).
  OPEN: accounting tools (group_ids = account groups) will probably fail with access errors in
  scheduled runs. Verify with a mocked-LLM test (`ai/tests/common.py` has helpers) before shipping
  the triggers. ir.cron has no `ai_agent_id`, so a per-user cron is not an option.
- Odoo AI has no Anthropic provider, so the Odoo AI agent cannot be run with a Claude key. Real
  runs are possible over MCP only (claude -p); in-Odoo agent runs need IAP credits or an
  OpenAI/Google key.
- `ai_account_reports` (auto-installs with `ai` + `account_reports`) ships the Auditor and Audit
  Reviewer agents and `accounting_report_*` / `accounting_audit_*` tools. They need an AI session
  (tool_context), so they do not work over MCP. Use the Auditor as an allowed subagent of the
  Accountant inside Odoo for audit prep.

### Accounting standard to reuse

- Tax returns and annual closing: `account.return` (`account_reports/models/account_return.py`).
  `refresh_checks()` runs Odoo's checks. `action_validate()` posts the closing entry AND sets
  `company.tax_lock_date`, so the agent must never call it. The closing entry can be previewed
  with `_generate_tax_closing_entries_create_values(options)` without creating it.
  `_check_suite_annual_closing` gives bank reconciliation, draft entries, AR/AP without partner,
  AR/AP over 60 days, deferred entries. Try calling it on `account.return.new({...})` for a month
  (it uses `self.id` only to build actions). Note `check_total_receivables` / `payables` are
  placeholders that always return reviewed: the subledger vs GL check has to be written.
- Accruals: `account.accrued.orders.wizard.create_entries(auto_post=False)` (account, with sale
  and purchase overrides) creates the accrual and its reversal with `auto_post='at_date'`.
  Odoo's own pattern lets the reversal post even if the accrual stays draft; do not copy that.
  Planned design: draft accrual + draft reversal with `auto_post='no'`; the routine tool posts the
  reversal only once the accrual is posted and the reversal date has come.
- FX revaluation: `account.multicurrency.revaluation.wizard` (account_reports). `create_entries`
  posts entry and reversal; use `_get_move_vals()` to build a draft instead.
- Depreciation and other `auto_post` entries are posted by Odoo's daily cron
  `_autopost_draft_entries` (`account/models/account_move.py:7280`).
- Payments: `account.payment.register._create_payments()` posts payments. Batch payments
  (`account_batch_payment`, not auto-installed) accept draft payments; `validate_batch` posts them
  and generates the bank file, so the agent must never call it.
- 1099: `l10n_us_1099.wizard._compute_lines_to_export` selects the payments to report
  (`partner_id.box_1099_id`). `l10n_us_1099` auto-installs with l10n_us + account_accountant.
- Module facts: `accountant` = Accounting app (depends account_reports). `account_asset`
  auto-installs with `accountant`. `accountant_hr_expense`, `hr_payroll_account`, `account_budget`,
  `account_batch_payment` are optional. Financial budgets live on the P&L report options.
- Docs read: `~/Projects/odoo-docs-20/applications/finance/accounting/reporting/year_end.rst`,
  `reporting/tax_returns.rst`, `reporting/budget.rst`.

## Design (not built)

Modules: `mcp_accountant` (depends mcp_bookkeeping, accountant, account_asset, ai_agentic,
ai_account_reports; probably account_batch_payment), bridges `mcp_accountant_hr_expense`,
`mcp_accountant_hr_payroll`, `mcp_accountant_stock`, `mcp_accountant_l10n_us_1099` (auto_install).

Approval mechanism: Boolean `ai_tool_requires_approval` on `ir.actions.server`, set in data on
approval tools and on the mcp_bookkeeping write tools. One override of
`ir.actions.server._ai_tool_run`: refuse when context `ai_automation_run`; in an Odoo AI chat ask
with `make_confirmation_request_preview` until confirmed; over MCP run (the client asks because
`is_readonly` is False). Limit: mcp_bookkeeping_sale tools are not marked.

Audit trail: a `mail.message.subtype` "Prepared by AI accountant" on every note the tools post,
so the reviewer can filter, and the routine tool can find the agent's own accruals. A
`mail.activity.type` "AI Accountant Review" for the review list, assigned to a reviewer field on
the company (falls back to the calling user).

Tools (prefix `accountant_`): guide; close_checks (checklist incl. lock date proposal, never
writes lock dates); anomalies; variance_review; payment_run_proposal; bill_inbox; review_list;
tax_return (figures, checks, closing preview); prepare_entry (draft JE, optional draft reversal);
prepare_fx_revaluation; prepare_assets; run_routine (the only autonomous posting: reconcile
models, due depreciation, reversals of own posted accruals); reconcile_items, write_off,
prepare_payment_run (approval required).

## Open decisions

1. Scheduled runs as OdooBot without groups (see above). May make the shipped triggers unusable
   without a framework change; confirm before building them.
2. `account_batch_payment` as a hard dependency or a bridge.
3. Whether to mark mcp_bookkeeping_sale write tools as approval-required (needs a glue module).
4. Added by Nick on 2026-12-08, not started:
   - Scored scenario set (~50 accounting cases with known outcomes) plus a runner script in the
     repo, used in the final report.
   - Learning from corrections: store a reviewer's correction as a reconciliation model or vendor
     default account, and include that in the scored set.
   - For each tool, note whether it could run through Odoo's external API only (Odoo Online
     clients cannot install modules). Keep tool logic in small methods calling public methods.
   - Report against: close by business day 5 with every balance-sheet account reconciled,
     correction rate, reviewer time per client per month, no wrong posted entry past review.

## Test database on machine60

None created. Planned name `t_accountant20`. Other sessions use test ports 8195-8197.

## Gotchas

- `appstore_addons` in the local v20 addons path holds symlinks to this repo, so local tests use
  the working tree of whatever branch is checked out here.
- Known from mcp_bookkeeping: ai needs pgvector; tests that send PDFs must patch
  `_run_pdf_engine_without_processing`; local wkhtmltopdf hangs; stop test servers with
  `pkill -f "[o]doo-bin.*http-port=NNNN"` in its own ssh call.

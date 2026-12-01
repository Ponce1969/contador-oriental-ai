# Round 2: mixed currencies + recurring incomes + snapshot hygiene (2026-11-30)

Follow-up to the 2026-11-30 audit (odd/tasks/fix-audit-high-bugs.md, closed and merged):
the MEDIUM backlog the user approved. Read this document until ## Log before starting any task.

## Specs

S1 — Monthly expense snapshots must never sum UYU + USD into one figure.
Evidence: `repositories/monthly_snapshot_repository.py:54-66` — `INSERT ... SELECT ... SUM(monto)
AS total_dinero ... GROUP BY categoria` with no currency column in the table (migration 005,
`migrations/005_add_monthly_snapshots.py:20-37`). USD expenses inflate the UYU figure for the AI's
monthly comparison (`obtener_comparativa_mensual`, read at `controllers/ai_controller.py:299`).
Decision (user, 2026-11-30): hybrid — figures stay per currency; never summed.
Required behavior: the snapshot table gains a currency dimension (migration, additive); `upsert_mes`
groups by (categoria, moneda); readers (obtener_comparativa_mensual and any other consumer) receive
per-currency figures. Pre-existing rows with no currency are handled on next re-upsert of their month
(snapshots are derived data and get overwritten). Migration is additive only — no destructive change,
no data loss: expenses are the source of truth.

S2 — Household balances per currency + informational UYU-equivalent at mid rate.
Evidence: `services/domain/household/balance_service.py:64-71` collapses `(familia_id, currency)`
across currencies and divides the mixed total by member count; `database/tables.py:547`
household_settlements.monto has no currency column.
Decision (user, 2026-11-30): hybrid — per-currency balances are the truth (never mixed);
the household dashboard adds ONE informational line "equivalente total en UYU" computed with
mid = (compra + venta) / 2 from the latest stored daily rate
(`services/infrastructure/exchange_rate_service.py` fetches mid and derives compra/venta ±2.5%;
`repositories/exchange_rate_repository.py` stores per-day). If no rate row exists, omit the
equivalent line entirely (graceful, no crash, no fake number).
Required behavior: compute_balance returns net balances split per currency per member; settlements
register/sum per currency; household dashboard shows per-member per-currency net plus the
informational equivalent line. The equal-share split also happens per currency (each currency's total
divided by member count within that currency).

S3 — Recurring incomes count only from their fecha onward; future months are projection.
Evidence: `services/domain/income_service.py:80-83` — `if inc.es_recurrente: resultado.append(inc)`
with no date bound; a recurring income created today mutates already-shown past months
(history, dashboard "Últimos 3 meses", balance) and one dated next year inflates current months.
Decision (user, 2026-11-30): "Desde fecha + proyección".
Required behavior: `list_for_month(year, month)` includes a recurring income ONLY when its fecha
falls on or before the end of that month (month(fecha) <= queried month). Past months before the
income's fecha never include it (history immutable); queried months after fecha still include it
(works as the projection). Non-recurring behavior unchanged.

S4 — Snapshot hygiene: old-month refresh + no silent failures.
Evidence: `controllers/expense_controller.py:126-134` — after update_expense only the NEW month is
upserted (`upsert_mes(gasto.fecha.year, gasto.fecha.month)`), leaving the origin month's snapshot
stale; snapshot sync failures are swallowed (`except Exception: pass` at :76-77 and :157-158,
`logger.debug` at installment_controller.py:328-330).
Required behavior: moving an expense across months re-upserts BOTH the old and the new month
(capture the original fecha before update, same pattern as the delete path at :140-156); snapshot
sync failures are logged at warning level with month context instead of silent pass/debug, without
crashing user-facing flows.

S5 — AI current-month context must query the correct month.
Evidence: `controllers/ai_controller.py:196` calls
`income_service.list_for_month(mes_actual, anio_actual)` but the signature is
`list_for_month(year, month, ...)` (`services/domain/income_service.py:67`) — arguments swapped.
Before S3 the unbounded recurring rule masked it (all recurring incomes were appended anyway);
with the S3 bound the swapped call returns ZERO incomes for the AI current-month branch.
Flagged by the T3 writer, verified by the parent (call site + signature read directly).
Required behavior: the call passes (anio_actual, mes_actual); the AI current-month income context
contains the same incomes the dashboard shows for that month.

## Tasks

- T1, S1: Snapshot currency dimension (migration + upsert + readers). Route: gentle-ai-worker. Commit: 584078a
- T2, S4: Old-month re-upsert + warning-level sync logging. Route: gentle-ai-worker. Commit: 09deed1
- T3, S3: Recurring income date bound in list_for_month. Route: gentle-ai-worker. Commit: 9efbf2d
- T3b, S5: Fix swapped (year, month) args in ai_controller current-month income query. Route: gentle-ai-worker. Commit: 2bc091a
- T4, S2: Household per-currency balances + mid-rate equivalent line. Route: gentle-ai-worker. Commit: 6d5220c
- T5, S1-followup: Fix migration 029 down() (truncated constraint name + per-currency row cleanup). Route: gentle-ai-worker. Commit: 2774f3b

## Log

L1 (user, verbatim, selecting the next batches): "si que es mas sano hacer segun el Arnes ? merge a
main fudionamos o con el camino del Pr ? yo driria fusionar y seguir con lo demas asi saneamos la
aplicacion de contador oriental ? que dices?"
L2 (user decisions, ask_user_question round): selected batches "Monedas mezcladas" AND "Recurrentes
+ snapshots"; recurring semantics "Desde fecha + proyección".
L3 (user decision, ask_user_choice): "Híbrido" — per-currency balances as truth + informational
UYU-equivalent line at mid rate; explicitly rejected "todo convertido al mid" (debt would fluctuate
with the daily rate).
L4 (context): exchange-rate infrastructure verified before speccing — ExchangeRateService fetches
interbank mid from exchangerate-api.com, derives compra/venta with ±2.5% spread, all Decimal, stored
per day (services/infrastructure/exchange_rate_service.py, repositories/exchange_rate_repository.py,
models/exchange_rate_model.py). income_service.get_total_by_month ALREADY groups per currency
(dict[str, Decimal]); the only income-side gap is list_for_month's unbounded recurring rule.
Round-1 fixes (cfc0af4/864177f/8f66c4b) are merged to main; do not regress them.
L6 (verifier finding + user decision, 2026-11-30): the independent verifier passed S1-S5 but found migration
029's down() broken (drops the 68-char unique-constraint name that PostgreSQL truncates to 63, so the
IF EXISTS no-ops and DROP COLUMN currency fails on the dependency; re-adding the 4-col unique would also
hit duplicate keys on per-currency rows). User decided: fix it now (T5), leave the stuck native-review
lineage review-a8502686c42e004a waiting for the upstream fix (gentle-ai#4663), and merge the round to
main locally after T5.
Writers run sequentially to protect RED/GREEN evidence.
Tests run against the project's real PostgreSQL (per-test transaction rollback, tests/conftest.py;
container auditor_familiar_db). L5 (discovered in round, verified): the T3 writer flagged `controllers/ai_controller.py:196` passing
(mes_actual, anio_actual) to list_for_month(year, month) — arguments swapped, masked before S3 by the
unbounded recurring rule. Added as S5/T3b in this round because S3 makes the swap user-visible (AI
current-month incomes would drop to zero).

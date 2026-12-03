# Round 7: installment payment declaration (2026-12-03)

Owner-reported: a cuota shows as paid the moment its due date passes. In a ledger app that is a
truth violation. Owner decisions (2026-12-03): never infer the past (offer bulk confirmation),
store the REAL payment date, implement now. Read this document until ## Log before starting.

## Specs

S1 — Declared payments are the only source of "pagada".
Source of truth: the `installment_payments` rows (one per declared cuota: `installment_purchase_id`,
`numero_cuota`, `monto_pagado`, `fecha_pago`, UNIQUE(purchase, numero_cuota) — database/tables.py:380-408).
The date must never imply a payment: `cuotas_pagadas_calculada` (models/installment_model.py:126-128,
docstring "pagadas automáticamente según fecha de vencimiento <= hoy"), the summary card flag
`"pagada": fecha_venc <= hoy` (controllers/installment_controller.py:217) and the plan progress
(views/pages/planes_view.py:95,277-281,333) must stop deriving payment from `fecha_venc`.
Required: per-cuota state computed from declarations — `PAGADA` (a payment row exists),
`VENCIDA_SIN_CONFIRMAR` (fecha_venc <= hoy and no row), `PENDIENTE` (fecha_venc > hoy and no row).
An invariant test must pin it: with no payment rows, no cuota is ever reported as paid, whatever
the date. The `cuotas_pagadas` counter on the purchase stays in sync (compat for existing readers)
but the rows are authoritative when they disagree.

S2 — Declare and undo a payment for a specific cuota, with the real date.
The legacy `pagar_cuota` (services/domain/installment_service.py:236-268) only pays the NEXT cuota
(`numero_cuota = purchase.cuotas_pagadas + 1`), so it cannot record "I paid cuota 4 while 2 and 3
are still open". Required: declare payment for an explicit `numero_cuota` with an explicit
`fecha_pago` (default today, never silently the due date), rejecting an out-of-range number;
undo a declaration (remove the row, keep the counter consistent) without corrupting history.
Idempotence: declaring the same cuota twice must be rejected cleanly (the unique constraint must
not surface as a raw IntegrityError to the user).

S3 — No invented history.
No backfill may mark past cuotas as paid. Every already-due cuota without a payment row starts as
`VENCIDA_SIN_CONFIRMAR`. Bulk confirmation must exist so the user can resolve months quickly
(e.g. "marcar como pagadas: enero, cuota 1..N"), each bulk action writing real payment rows with a
user-chosen date.

S4 — Totals are not affected by declarations.
Monthly expense totals, dashboard aggregates, snapshots and the migration-028 slot invariant must be
unchanged by declaring or undoing a payment: the cuota expense exists in `expenses` regardless of
declaration state. A test must prove declaring/undoing does not change a month's total.

S5 — The UI tells the truth.
Plan view and the cuota rows in the expenses view show one of the three states; a due-but-undeclared
cuota shows "Vencida — ¿la pagaste?" with a one-tap action (date defaults to today, editable);
`PAGADA` shows its real declaration date and can be undone. The installments summary card must not
claim a cuota is paid unless declared. Nothing in the UI may imply a real bank transaction: labels
describe the user's own record.

## Tasks

- T1, S1-S4: backend — declared-state derivation, per-cuota declare/undo, bulk, no-backfill, totals
  unaffected. Route: gentle-ai-worker. Commit: -
- T2, S5: views — badges, one-tap declare/undo, bulk affordance, summary card honesty.
  Route: gentle-ai-worker. Commit: -

## Log

L1 (user, verbatim): "hoy lo de la tarjeta es un pago ficticio no tenemos conecciones con bancos
para hacer tranferencias o medios de pagos reales desde la aplicaicon es para llevar un control
real de los gastos , pero si cuando debo pagar una couta de algun producto enseguida aparece paga
y no es real eso lo sabe el usario lo ve pago pero sabe que debe pagarla, esta aclaracion ayuda
algo ? deberiamos dejarla registrado en algun Spec ' para futuro"
L2 (user decisions, 2026-12-03): backfill = "No inventar el pasado (recomendado)" — no inference
from dates, offer bulk confirmation; fecha guardada = "Fecha real del pago (recomendado)";
"Ir al código ahora".
L3 (evidence, parent-verified): the explicit-payment machinery already exists — `installment_payments`
table (database/tables.py:380-408, migration 010), InstallmentPayment model, InstallmentPaymentRepository
(repositories/installment_repository.py:124-172), service path and InstallmentController.pagar_cuota
(controllers/installment_controller.py:171-179). Nothing in views references payments at all
(`grep pago views/pages/planes_view.py` → zero), and the only reader of payment state for display is the
date-derived value. Spec proposal committed at AGENTS/INSTALLMENT_EXPENSES_SPEC.md ("Ciclo de vida de
pago de una cuota (PROPUESTA)"); roadmap at AGENTS/ROADMAP_PAGOS_Y_BANCOS.md (commit 0f00ab9).
L4 (scope note): no new migration is expected — the payment table and the per-cuota declaration fields
already exist. If the backend writer concludes a migration is strictly needed, it must be additive and
reported before commit. T2 depends on T1's contract: T2 launches only after T1 lands.
Tests: real PostgreSQL per-test transaction rollback (tests/conftest.py). Writers: never commit,
timeout bash calls (120s).
L5 (closure, 2026-12-03): T1 (6a14385) and T2 (5ef413d) landed, plus a follow-up fixing two
independent-verifier observations: read paths no longer persist counter reconciliation (it happens
only on declare/undo/creation) and a failed state read now returns Err and shows the snackbar instead
of a fabricated "0/N" (commit recorded in the Log via the final merge). Verifier verdict: PASS on
S1-S5 with no regressions outside declarations; it confirmed the two edits to
tests/test_installments_option_b.py only corrected assertions that encoded the old date-derived
behavior (9 methods before and after). Noted for the future: concurrent double-declaration is
guarded by a pre-check plus a savepoint but is not exercised by a concurrency test; two defensive
branches remain untested. No migration was needed. Final suite: 806 passed.

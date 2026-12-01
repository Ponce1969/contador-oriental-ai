# Fix audit HIGH bugs (2026-11-30)

Three HIGH-severity bugs confirmed by the 2026-11-30 read-only audit that followed fix 519f104
(installments lost from monthly totals). Read this document until ## Log before starting any task.

## Specs

S1 — Expense edit must not detach cuotas from their installment plan.
Evidence: `views/pages/expenses_view.py` (~line 725) builds the update `Expense(...)` without
`installment_purchase_id` / `installment_number` / `pendiente` / `notas`; `repositories/expense_repository.py:41-43`
copies those entity fields over the stored row unconditionally. The edit button is not gated for cuotas
(`expenses_view.py:997-1004`). After one edit the row is orphaned: `delete_by_installment_purchase`
(`expense_repository.py:113-127`) no longer finds it, so deleting the plan leaves the cuota in monthly
totals forever; the row loses its "Pendiente" badge (`models/expense_model.py:115-119`) and `notas` is
wiped on every edit of any expense.
Required behavior: after editing any expense, the stored row keeps every field the edit form does not
expose — `installment_purchase_id`, `installment_number`, `pendiente`, `notas` — and deleting the plan
still deletes all its cuotas.

S2 — Household balance must honor the requested period.
Evidence: `services/domain/household/balance_service.py:33-40` — `compute_balance(..., start_date=None,
end_date=None)` never references `start_date`/`end_date` in the body (grep: only in the signature);
repo sums are unfiltered (`repositories/household/link_repository.py:70`,
`settlement_repository.py:44`); the controller passes the dates through (`controllers/household_controller.py:358-359`).
Spec contract: `.kiro/specs/shared-household-expenses/design.md:198-199` "Sum monto … (filtered by
period)" and Property 14 (`design.md:1090`): start > end ⇒ ValidationError before any query.
Required behavior: when start_date/end_date are provided, contributions and settlements are filtered by
period; start > end raises ValidationError before any query; when omitted, current all-time behavior is
kept unchanged. (Historical-member split semantics stay out of scope for this fix; separate follow-up.)

S3 — Aguinaldo must not silently drop computable/unknown income concepts.
Evidence: `services/labor/calculations/aguinaldo.py:20-27` `COMPUTABLE_CONCEPTS` = salary/overtime/commission
only; the only other branch is `concept is None or concept == "legacy_unclassified"` → flagged
(`aguinaldo.py:140`). `IncomeConcept.BONUS = "bonus"` exists (`services/labor/domain/enums.py:39`) and is
offered in the incomes form (`views/pages/incomes_view.py:114`). A recorded bonus is neither summed nor
flagged, while status stays CALCULATED "Cálculo exacto" (`aguinaldo.py:181-184`). Ley 12.840: aguinaldo
computes over all remuneration except vacacional and prior aguinaldo.
Required behavior: `bonus` (bonificaciones/gratificaciones) computes into the aguinaldo base; any concept
that is neither computable nor explicitly non-computable (e.g. `other`, `hononorarios`-like) sets the
REQUIRES_REVIEW / has_unclassified flag instead of being silently dropped.

## Tasks

- T1, S1: Fix expense-edit orphaning (preserve non-exposed fields). Route: gentle-ai-worker. Commit: cfc0af4
- T2, S2: Implement period filtering + validation in household balance. Route: gentle-ai-worker. Commit: 864177f
- T3, S3: Fix aguinaldo concept classification (bonus computable, unknown flagged). Route: gentle-ai-worker. Commit: 8f66c4b

## Log

L1 (user, verbatim): "hola podrias auditar este proyecto de contador oriental buscando algun bugs
encondido ? hoy tube una reparacion en el mismo que era que las cuotas no se veian reflejadas en el gasto
mensual ,o sea is compraba algo en coutas a la segunda couta ya se perdia esa sincronizacion de gastos y
no decia la verdad en gastos totales del mes , y bueno estoy buscando porblemas en la misma app de flet
con el microframework fleting y es una aplicaicon para llevarl os gasrtos familiares enfocados en mi pais
uruguay ."
L2 (user decision): "Arreglar los 3 graves" — authorized fixing the three HIGH findings only; MEDIUM/LOW
findings stay unfixed for now (recorded in Engram topic audit-2026-11-hidden-bugs).
L3 (evidence): all three findings were spot-checked by the parent before authorization (signature-only
params, edit payload without installment fields, COMPUTABLE_CONCEPTS without bonus). Tests run against the
project's real PostgreSQL with per-test transaction rollback (tests/conftest.py); writers run sequentially
to protect RED/GREEN evidence.

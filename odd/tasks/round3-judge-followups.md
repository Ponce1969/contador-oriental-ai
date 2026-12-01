# Round 3: judge follow-ups + deploy.sh repair (2026-12-01)

Follow-up to Judgment Day (round 2, verdict APPROVED with 7 informational rows) and the
deploy findings. Read this document until ## Log before starting any task.

## Specs

S1 — Household currency surfaces must carry the currency everywhere.
Judge rows JD-B-001 (WARNING) and JD-B-006 (SUGGESTION), both verified by judge B:
(a) `controllers/household_controller.py:~451-458` — the SETTLEMENT_CREADO event still
carries only `monto` with no currency, and its subscriber
`services/ai/household_memory_handler.py:100-110` persists the AI memory text
"La familia {payer} le pagó {monto} a la familia {recipient}" as a bare number, so a 50 USD
settlement becomes indistinguishable from 50 UYU in vector memory (the sibling shared-expense
handler at `household_memory_handler.py:44` already includes currency — same convention).
(b) `views/pages/household_dashboard_view.py:354,358` — the per-currency cards render every
currency with a `$` prefix ("USD — Balance: $ -50.00") while the rest of the app formats USD
as "USD 100.00" (`services/infrastructure/formatters.py:63`).
Required behavior: the settlement event data and the AI memory text include the currency
(aligned with the sibling handler's convention); the household dashboard cards format UYU
with `$` and other currencies with their ISO code (or the app's existing formatter), never
`$` for USD.

S2 — Migration 030 down() must not destroy settlement currency data.
Judge row JD-B-002 (WARNING): `migrations/030_add_currency_to_household_settlements.py:~35`
down() only drops the currency column; a rollback + re-migrate relabels every USD settlement
as UYU. UNLIKE monthly snapshots (migration 029, derived data), household_settlements rows
are REAL transactions — their currency is primary data and cannot be collapsed or faked.
Required behavior: down() refuses to drop the column when any row has a currency other
than 'UYU' (fail with a clear operator-facing message naming the safe path), and proceeds
only when no non-UYU rows exist. Mirrors the safety asymmetry: 029 preserves derived data,
030 guards primary data. up() must not change.

S3 — deploy.sh migration step is broken and error-swallowing.
Verified: deploy.sh runs `docker compose exec app python -m migrations.migrate`, but that
module was deleted in commit 7445446 when the fleting CLI replaced it (history confirmed);
inside the container the working command is `fleting db migrate` (entrypoint.sh already runs
it at startup). deploy.sh also soft-warns on migration failure ("puede ser normal si ya
existen"), masking a real failure mode.
Required behavior: deploy.sh uses `docker compose exec app fleting db migrate`, fails hard
on migration failure (no soft-warn), and documents that the container entrypoint also
migrates at startup so the explicit step is a verification, not the only safety net.

## Tasks

- T1, S1: Settlement event currency + household card formatting. Route: gentle-ai-worker. Commit: 6938a0a
- T2, S2: Migration 030 down() non-UYU guard. Route: gentle-ai-worker. Commit: 93792d8
- T3, S3: deploy.sh migration command + fail-hard. Route: gentle-ai-worker. Commit: a332484

## Log

L1 (user, verbatim): "si si hagamos esto, tres fixes chicos y tambien ese problema , que
muestras El deploy.sh del repo tiene el paso de migraciones roto (usa python -m
migrations.migrate, un módulo que se borró hace meses cuando llegó el CLI de fleting) y
encima se traga el error con 'puede ser normal'. Luego de todo esto , no ahora seria
diagramar una solucion de seguimiento de logs para ver esos errores que se reportan y nos
cen una alerta de alguna manera para solucionarlo ya que no podemos estar todo el dia
mirando logs de docker verdad que solucion se maneja para estos casos ?"
L2 (context): monitoring/log-alerting design is requested as a PROPOSAL ONLY after this
round — do not implement it here. Guardian service already exists (guardian/guardian_service.py
"Monitorea la salud de los contenedores y envía alertas a Discord") — the future design should
extend it, not add new infrastructure.
L3 (context): production deployed at 644bf1d on 2026-12-01 (see memory
deploy-orchestration-agente-oriental); migrations 029/030 applied there. Round-2 fixes merged
to main; do not regress. Tests: real PostgreSQL per-test transaction rollback
(tests/conftest.py; container auditor_familiar_db up). Writers run sequentially.

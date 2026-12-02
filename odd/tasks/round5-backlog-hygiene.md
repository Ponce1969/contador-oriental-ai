# Round 5: backlog close — docs, hygiene, historical members (2026-12-01)

Final cleanup round of the day: stale docs, ty/ruff hygiene, and the household
historical-members product decision. Read this document until ## Log before starting.

## Specs

S1 — Docs no longer teach the dead migration command.
The `python -m migrations.migrate` module was deleted in 7445446 (replaced by the fleting
CLI), but four docs still instruct operators to run it: docs/DOCKER_DEPLOYMENT.md:98,291,
docs/ESTRUCTURA.md:140, docs/POSTGRESQL_SETUP.md:108, and migrations/README.md (11,16,21,69,
108,139,142,145,155). Replace every dead reference with the correct command in context:
inside the app container `fleting db migrate` (entrypoint.sh already runs it at startup);
on the host per the repo's quick commands `uv run fleting db migrate`; rollback/status
subcommands likewise migrated to the CLI. Keep each doc's surrounding prose accurate —
if surrounding text is stale for other verifiable reasons (e.g. references to files that
do not exist), fix those lines too, minimally. No new documentation beyond corrections.

S2 — ty and ruff hygiene for the code the audit rounds shipped.
(a) `uv run ruff format` the files the rounds touched that drifted (the judge's JD-B-004
list: controllers/expense_controller.py, controllers/household_controller.py,
controllers/installment_controller.py, repositories/household/settlement_repository.py,
services/domain/household/balance_service.py, tests/test_household_balance_currency.py,
tests/test_monthly_snapshot_currency.py, tests/test_recurring_income_bound.py,
tests/test_snapshot_sync_hygiene.py) and fix the 7 pre-existing E501 baseline lines
(tests/test_aguinaldo_concepts.py x6, tests/test_household_balance_period.py x1).
(b) Fix the 52 ty errors introduced by the ranges' new test files (JD-B-003: e.g. the
`_por_familia(balances) -> dict[int, object]` helper at tests/
test_household_balance_currency.py:108 should annotate dict[int, MemberBalance] —
trivial annotations, no runtime behavior change). `uv run ruff check` and `uv run ruff
format --check` must pass on every file touched; `uv run ty check .` must not regress
below the pre-existing 55-diagnostic baseline (target: diagnostics <= 55, ideally the 52
new ones gone). Behavior must be identical: the full test suite must pass unchanged after
formatting and annotations.

S3 — Shared expenses divide among the members active at each expense's date.
Owner decision (2026-12-01, option "División por fecha de gasto"): a member who joined a
household must only owe shares of shared expenses dated from their join date onward.
Required behavior: each shared expense's equal share is computed among the members who
belonged to the household AT that expense's date; the per-member balance for any period
is (sum of that member's shares of expenses in the period, counting only expenses at/after
their join date) minus (their contributions), per currency (round-2 semantics preserved).
Settlement netting must use the same per-date shares. EXPLORE FIRST: read
.kiro/specs/shared-household-expenses/design.md (Properties 14-16) and the link/membership
model (repositories/household/link_repository.py, models/household_model.py) to find the
membership start date (likely link created_at or equivalent) — if no usable date exists,
STOP and report back instead of inventing one. Existing round-1/2 behavior must be
preserved: period bounds honored, per-currency figures, mid-rate equivalent line,
leave-guard semantics (a member with non-zero net in any currency still cannot leave).
Tests: a member joining mid-period owes no part of pre-join expenses (the exact audit
finding), owes equal share of post-join expenses, a member active the whole period owes
the full share, settlements net with per-date shares, and all existing
test_household_balance_* tests still pass.

## Tasks

- T1, S1: Dead-command doc corrections. Route: gentle-ai-worker. Commit: 71e2e84
- T2, S2: ruff format + ty annotations on the round-touched files. Route: gentle-ai-worker. Commit: 149f532
- T3, S3: Historical members by expense date. Route: gentle-ai-worker. Commit: 42dd075
- T4, S4: Block household leave when it would orphan shared-expense links (verifier R1). Route: gentle-ai-worker. Commit: d5501bc
- T5, S5: Track docs/ in git (owner reversed the "development only" ignore). Route: gentle-ai-worker. Commit: e1ef0dd

## Log

L1 (user, verbatim): "bueno que tanto trabajo nos llevaria limpiar esto ? en memoria
quedo el backlog: las docs viejas que documentan el comando muerto de migraciones, los
ty/ruff format pendientes de higiene, y la decision de producto de los miembros
historicos del hogar. seria una bunea forma de culminar el dia ."
L2 (user decision, 2026-12-01): chose "División por fecha de gasto" for the household
balance when a member joined after shared expenses existed (per .kiro design doc
Properties 14-16).
L3 (context): T2 touches services/domain/household/balance_service.py for FORMATTING
only; T3 changes its behavior — T3 launches only after T2 lands (sequential on that file).
Docs (T1) run in parallel with T2. Full suite is the guard for T2; verifier at round close
because S3 changes the shared balance contract. Writers: never commit, timeout bash calls
(120s).
L4 (T3 closure, 2026-12-01): membership date found as HouseholdMember.joined_at (already in the
model — no schema change; database/tables.py:481, models/household_model.py:21). Discrepancy
reported: .kiro design.md Properties 14-16 do NOT define per-membership semantics (14 = range
validation, 15 = zero-sum invariant, 16 = settlement adjustment) — the per-join-date contract
comes from the owner decision in L2. Property 15 shaped the pre-all-joins fallback (split among
all current members). Writer judgment call flagged for owner: expenses predating every member's
join date split among ALL current members (preserves zero-sum, avoids divide-by-zero). First T3
launch failed with no report and no edits (harness-level); retry completed.
## Specs (added by owner decisions 2026-12-01, post-verification)

S4 — Leaving a household must never destroy shared-expense history (verifier finding R1).
Verifier scenario F: A (joined 01-01) is the SOLE link-holder of a shared expense from 01-15;
under per-date shares A's net is 0 so A may leave; today `leave_household`
(household_service.py:82,85) deletes A's links, dropping the expense's link feed 1 -> 0 —
the household's shared-expense history is erased for everyone. Required behavior: the leave
is BLOCKED with a clear operator-facing error when the departing member is the sole remaining
link-holder of any shared expense (the message names the resolution: another member must
also link the expense, or settle/remove it first). Leaving proceeds normally in every other
case (no links, or every linked expense has another member linking it). No link deletion may
happen for a blocked leave.

S5 — docs/ is tracked. Owner decision 2026-12-01: remove the `docs/` line from .gitignore
(line 87, under "Documentation (development only)") so the project docs travel with the
repo. The parent (git owner) then stages and commits docs/. The worker only edits
.gitignore.

## Log (continued)

L5 (independent verifier, 2026-12-01): T1 PASS (zero dead refs; docs/ policy flag),
T2 PASS (ty 42 <= 55; format-only diffs confirmed), T3 PASS (per-date math, zero-sum 2-member
exact, no N+1 — 8 SELECTs over 20 expenses; leave guard airtight). Findings: R1 (RISK, see
S4), R2 (3+ member rounding drift -1E-26, pre-existing character), R3 (T3 added 7 ty
diagnostics, total 42 <= 55 holds).
L6 (owner decisions, 2026-12-01): R1 -> fix now (S4); docs/ -> track it (S5); push round 5
after both land.
L7 (T4 execution, 2026-12-01): worker stopped pre-edit with an honest blocker — test (ii)
("two members both link the same expense") is unconstructible: shared_expense_links enforces
UNIQUE(household_id, gasto_id) (uq_household_gasto_link, migration 017:47) and owner-only
linking (design.md:158), so an expense can never have two link-holders. Parent decision:
Option A — adapt (ii) to the constructible equivalent (leave succeeds when the member holds
no links even if another member links a different expense); no schema change. Consequence
recorded: the guard is exactly "holds >=1 link" — a member with any linked shared expense
must consciously un-share before leaving (message names count, ids, and the resolution).
SoleLinkHolderError(ValidationError) defined in household_service.py (models/errors.py
outside surfaces). First T4 launch also failed harness-level (no report, no edits); retry
delivered the blocker above; continuation completed the work.

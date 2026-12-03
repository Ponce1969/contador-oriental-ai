# Round 6: Judgment Day findings on the financial-news panel (2026-12-02)

Blind dual review of range 6c8729f..7b3252b (financial news panel + session/WebSocket fixes).
Judges: JD-A (2 warnings), JD-B (1 CRITICAL + 4 warnings + 4 suggestions). Owner approved fixing
the CRITICAL plus four warnings. Read this document until ## Log before starting any task.

## Specs

S1 — A WebSocket reconnect must never destroy unsaved user input (JD-B-001, CRITICAL).
Evidence: `main.py:317-326` — the new reconnect branch calls
`_navigate_to_route(lifecycle.resolve_reconnect_route(...))` on every non-initial `page.on_connect`;
`core/router.py:69-84` `navigate()` does `page.controls.clear()` and builds a fresh view instance.
Flet fires `on_connect` on page refresh and on reconnect after screen lock, so a half-filled
expense form is wiped with no message; the previous code did nothing in that branch.
Required behavior: a reconnect (not a deliberate user navigation) never discards unsaved input.
Resync is skipped when the current view reports unsaved changes, and the user is told the session
reconnected without losing data; when nothing is pending, the existing resync behavior stays.
The initial connect path, the voice-recovery path, and the keepalive must be unchanged.

S2 — Startup initialization must retry after a transient failure (JD-A-001 = JD-B-003).
Evidence: `core/session_lifecycle.py:32-40` — `start_once()` sets `self._started = True` before
running `sync_initializers`; a first-start failure (e.g. Postgres not yet accepting connections at
container boot, which previously self-healed because `create_tables()` ran per session) propagates,
the async task loop never starts, and every later session gets `False` forever: no create_tables
retry, no exchange-rate scheduler, no news scheduler until the process restarts.
Required behavior: the started flag is set only after initializers succeed; a failed attempt is
recorded/logged with its cause and the next session retries; once successful, initializers run
exactly once and the schedulers start exactly once (no duplicates).

S3 — Dismissing a brief must reflect persistence truth (JD-A-002 = JD-B-007).
Evidence: `views/pages/financial_news_view.py:84` and
`views/components/financial_news_banner.py:144-149` ignore the controller's boolean result and
remove the card locally even when the write failed, so the brief silently reappears later.
Required behavior: on success the card is removed as today; on failure the card stays and the user
sees an error message (the app's existing notification/snackbar idiom). No silent divergence.

S4 — Category filtering must not report false emptiness (JD-B-002).
Evidence: `views/pages/financial_news_view.py:54-56` loads at most 12 briefs (repository limit,
official-first then published_at desc) and filters that list in memory by category, so a category
whose briefs rank below position 12 shows "No hay novedades financieras activas para mostrar"
while active briefs of that category exist. Reproduced with the real repository: 16 active briefs,
2 active AHORRO rows outside the top 12, AHORRO chip shows the empty state.
Required behavior: selecting a category shows the active briefs of that category (respecting the
same ordering), or an honest empty state only when that category truly has none. Keep the payload
bounded (do not load unbounded rows into the view).

S5 — Relevance classification must not misfire on the bare word "real" (JD-B-004).
Evidence: `services/domain/financial_news_service.py:60` — the DOLAR keyword list contains the
bare word `real`, matched case-insensitively with word boundaries and evaluated before
TARIFAS/SALARIOS/AHORRO, so `'Ajuste salarial: cómo queda el salario real en 2027'` → dolar,
`'Jubilación: el valor real de tu AFAP'` → dolar, `'UTE sube tarifas: el impacto real en tu
factura'` → dolar. Because creator videos pair with official briefs by this same category, a
misclassified video can attach to an unrelated currency brief.
Required behavior: `real` alone no longer classifies as DOLAR; genuine currency phrases
(`dólar`, `dolar`, `USD`, `tipo de cambio`, `cotización`, `BCU`, `real brasileño`) still do;
the three headlines above classify by their actual topic (salarios / salarios / tarifas).

## Tasks

- T1, S1: JD fix batch for JD-B-001 (CRITICAL). Route: jd-fix-agent. Commit: -
- T2, S2: session lifecycle retry-on-first-failure. Route: gentle-ai-worker. Commit: -
- T3, S3: dismiss reflects persistence result. Route: gentle-ai-worker. Commit: -
- T4, S4: category filter without false emptiness. Route: gentle-ai-worker. Commit: -
- T5, S5: 'real' keyword misclassification. Route: gentle-ai-worker. Commit: -

## Log

L1 (user, verbatim): "hola la aplicacion tubo una actualizacion que ya esta funcioando el panel
nuevo es noticias de finanzas , podriamos ver esos cambios y verlos con los jueces ciegos a ver
como ven esos cambios ? y luego ver lo que esta pendiente ?"
L2 (user decision): fix scope = "Crítico + 4 warnings" (S1-S5 above); the four judge SUGGESTIONS
(heartbeat observability, RSS size cap/hardened parser, missing AGENTS spec, extra) stay in the
backlog. Also asked to review the accumulated pending backlog afterwards.
L3 (evidence): parent spot-checked JD-B-001 before freezing (main.py:317-326 reconnect branch +
core/router.py:69-84 navigate clears controls). Canonicalization: JD-A-001 = JD-B-003 and
JD-A-002 = JD-B-007 are the same findings reported by both judges; frozen once each.
Frozen severe ledger SHA-256 (JD-B-001 row only): b50db482900a310e1dd49408d3e832741004a9bc8da5dd19604a53327dd16b4c
Target tree: 7b3252b. Branch: fix/round6-news-judge-findings. Writers run sequentially (T1 and T2
both touch core/session_lifecycle.py). Tests: real PostgreSQL per-test transaction rollback.
L4 (execution + verdict, 2026-12-02): all five fixes landed on fix/round6-news-judge-findings.
T1 (S1) committed as 6c21e63 after the jd-fix-agent batch; the scoped re-judge returned
`corroborated` because the ticket/invoice CONFIRM fields are built after the render, so the
render-time baseline missed them — round 2 of 2 (6a2f052) treats late-appearing controls as
unknown state and skips the resync while they hold a value; re-judge then returned `verified`.
T2 (S2) 80e2a43, T3-T5 (S3-S5) 5352930. Final verification: 785 passed (target tree 7b3252b
had 750). JUDGMENT: APPROVED (no severe rows survive).
Accepted trade-off recorded: the unknown-state rule is deliberately conservative — a view that
builds an editable control with a value after its render skips one resync and shows the
reconnected snackbar instead of repainting; ordinary navigations still reset to the clean path.
The four judge SUGGESTIONS stay in the backlog: heartbeat silent no-op (JD-B-006), RSS size cap
+ hardened parser (JD-B-008), missing AGENTS spec entry for the news feature (JD-B-009), and the
watchful eyes on financial new test coverage for scheduler wiring (JD-B-005 warning, unfixed).

# Round 4: guardian log watcher (2026-12-01)

Implements the log monitoring/alerting design the owner approved after round 3.
Read this document until ## Log before starting any task.

## Specs

S1 — Log tailing through an injectable source.
A new log watcher module inside guardian/ (e.g. guardian/log_watcher.py) tails the docker
logs of the services the guardian already watches (app, db, ocr_api, voice_api — guardian
itself excluded). The log SOURCE must be an injected interface (e.g. a callable/stream that
yields (service, line) tuples) so unit tests never need docker; the production source uses
the docker access the guardian already has (it already inspects containers via the docker
socket — reuse its mechanism, whatever it is: docker CLI, socket HTTP, or docker sdk).
Follow semantics: start from process start (no history replay) with --since-equivalent
behavior; a source that ends (EOF) is re-opened or treated as an error, not silently
abandoned.

S2 — Error classification with multiline traceback buffering.
Classify each incoming line/stream into an alertable event or noise:
(a) Python tracebacks: buffer from a `Traceback (most recent call last):` line until the
exception line ends the block; the event SIGNATURE is the FIRST line of the traceback
(the exception type line, e.g. `psycopg2.errors.ForeignKeyViolation: ...`) — NOT the full
message with interpolated variables; include the first ~10 lines as context.
(b) PostgreSQL `ERROR:` lines (severity tag) with the message as signature.
(c) HTTP 5xx responses (uvicorn/uvlog access lines with status 500-599).
(d) The app's own `logger.warning` snapshot-sync lines (the round-2 hygiene made these
greppable: they log warnings with familia/anio/mes context) — classify at WARNING level.
(d) Everything else is noise (INFO access logs, health checks, Flet chatter) — never
alerted, never stored.

S3 — Dedupe by signature with a rate window.
State is a small JSON file (e.g. guardian state dir) mapping signature -> {last_alert_ts,
count, first_seen}. Rules: the FIRST occurrence of a signature alerts immediately; repeats
inside the window (default 15 minutes, env-configurable) increment the count and are
suppressed; the NEXT alert for the same signature reports the accumulated count ("x N
desde la última alerta"). State resets on guardian restart (no DB, no persistence beyond
the JSON). The window and alertability thresholds are env-configurable with sane defaults.

S4 — Discord alerting through the existing channel.
Alerts go through the SAME Discord webhook/mechanism the guardian already uses for
container health alerts — no new integration code, reuse its sender. Message contains:
service, severity, signature, count, timestamp, and the ~10-line context excerpt. If the
webhook is not configured, the watcher logs locally and never crashes the guardian.

S5 — Integration into the guardian loop.
The watcher runs alongside the existing container-health monitoring without changing its
behavior: same asyncio loop / process model the guardian already uses (read its code and
follow its conventions — logging, config via os.getenv, signal handling). The guardian's
existing periodic "todos los contenedores funcionando" check and Discord alerts must keep
working identically; a failure inside the watcher (source crash, malformed line) must be
logged and the watcher restarted/contained, never take down the guardian process.

## Tasks

- T1, S1-S5: guardian log_watcher module + tests + integration. Route: gentle-ai-worker. Commit: bc137a3

## Log

L1 (user, verbatim): "Luego de todo esto , no ahora seria diagramar una solucion de
seguimiento de logs para ver esos errores que se reportan y nos cen una alerta de alguna
manera para solucionarlo ya que no podemos estar todo el dia mirando logs de docker verdad
que solucion se maneja para estos casos ?" — answered with the design (extend the existing
guardian; rejected alternatives: Loki+Grafana overkill for a family Pi, external SaaS).
L2 (user decision, 2026-12-01): approved implementing it now as round 4 ("Implementarlo
ahora") together with pushing round 3 and redeploying.
L3 (context): guardian/guardian_service.py already exists — "Monitorea la salud de los
contenedores y envía alertas a Discord" — read it fully before writing the watcher; reuse
its docker access, Discord sender, config style, and process/asyncio model. Round-3 commits
pushed to origin/main at 097a4f0. Tests: real PostgreSQL per-test transaction rollback
(tests/conftest.py) — but this round's tests must NOT need docker or Discord: use the
injected source seam and a fake sender. Writers: timeout bash calls (120s), never commit.
L4 (closure, 2026-12-01): T1 complete. RED (ModuleNotFoundError) -> GREEN 19 tests; full
suite 687 passed; 0 new ruff errors. Guardian structure discovered: docker-py SDK access,
DiscordNotifier sender (same instance reused, test-asserted), single asyncio loop with
shared shutdown event. Conflicts resolved per guardian conventions: watcher has its own
4-service DEFAULT_LOG_SERVICES (EXPECTED_CONTAINERS untouched — guardian health behavior
identical); dual import mode supported (package + script); state file written for
observability but never loaded (restart resets, per spec). Known edges: ERROR: substring
matching is broad; lines emitted during a watcher restart backoff are not replayed
(consistent with no-replay semantics).

# Changelog

All notable changes to snflwr.ai will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Upgrade notes
- **PostgreSQL installations: the first scheduled cleanup after this upgrade permanently deletes all data already past its retention period.** Earlier versions failed to delete it, so there may be a large backlog. Back up the database first, and check the periods in `SafetyConfig` (`config.py`): 180 days for conversation messages and ended sessions, 90 days for resolved safety incidents, 365 days for the audit log and 730 days for learning analytics.
- Parents with email notifications enabled start receiving the daily safety digest once SMTP is configured. It never sent in earlier versions.

### Added
- **New York AI chatbot rules, on by default** — New York's law on AI chatbots and minors (S9051-B, General Business Law article 48) takes effect on January 1, 2027. Every tutor reply is now screened for flattery, claims of feelings or friendship, unprompted questions about the student's emotions, emotional appeals, and recall of earlier sessions. Offending sentences are cut or the reply is rewritten and passed through the safety check again; streamed replies are screened before they are shown. `SYCOPHANCY_CHECK_ENABLED` now defaults to `true`.
- **Confirmation email after parental consent** — consent for a child under 13 is recorded, and the profile opened, only once a second email has gone to the parent saying what was agreed to and how to withdraw it (16 CFR 312.5(b)(2)(viii), "email plus"). If that email cannot be sent, the profile stays closed. On an install with no email set up, the parent dashboard now says so and names the missing step, instead of asking the parent to try again. Children whose parents already consented are unaffected by the upgrade.
- **AI disclosure banner in the shipped Compose files**, including the school stack, which had none.
- **A test that guards public claims** (`tests/test_public_claims.py`) in the README, website, dashboard, installers and docs.
- **Optional error reports** — `SENTRY_ENABLED=true` with `SENTRY_DSN` now reports errors from the API, background worker, scheduler and home maintenance jobs. The setting was documented before but had no effect. Off by default. Reports are built from an allowlist and never hold names, emails, chat text, error messages, request data or credentials.
- `/health/detailed` shows where errors are logged and whether remote reports are on. A failed request returns the `request_id` that finds its log entry.

### Changed
- **Hourly AI reminder** — students are told at least once an hour that they are talking to an AI, not a person. The default is 50 minutes of chat, and `BREAK_REMINDER_INTERVAL_S` can no longer be set above one hour. It was 3 hours.
- **Banner wording** now says plainly that the tutor is artificially generated and not human.
- **Consent emails go only to the parent's own account address.** A request naming another address is refused. The email also lists what is collected, who receives it, how long it is kept and how to withdraw.
- **Website, README, installers and docs describe what the code does.** Removed or corrected: "no data leaving your network" (alert emails carry the child's name through a mail provider), "100% offline", "encrypted Study Vault" (notes are plain Markdown), "zero bypass surface" (admin accounts chat unfiltered), "tamper-evident" audit logs, and statements that the product is COPPA or FERPA compliant.

### Fixed
- Bulk student import wrote each student's email address to the log in clear text. It is now masked.
- **Scheduled data deletion on PostgreSQL** - the cleanup jobs used SQLite-only SQL, so expired data was kept, in some cases while the job reported success.
- **Parent digests and queued emails** - both called an email method that did not exist. At home, where there is no Redis, the digest is now sent directly.
- **Failed jobs are reported as failed** - a scheduled job that fails after its retries is recorded as failed and emails `ADMIN_EMAIL` when SMTP is configured.
- **Transactions roll back on any error**, including SQLCipher errors, which previously left a transaction open.
- The API stops when told to. It ignored the stop signal, so Docker killed it after 10 seconds, cutting off answers in progress. Requests now get up to 20 seconds to finish (`API_SHUTDOWN_TIMEOUT_SECONDS`), followed by queued disclosure checks and parent emails. An idle API stops in about a second.
- Stopping the school stack lets the background worker finish the job it is on, and stopping the home stack lets a running backup finish.
- `LOG_PATH` is honoured, so Compose log volumes hold the logs. The worker's and scheduler's error logs were lost whenever their containers were recreated.
- `errors.log` includes errors logged by libraries, such as a crashed Celery job, and redacts emails and tokens in tracebacks.

### Removed
- `SENTRY_TRACES_SAMPLE_RATE` and `SENTRY_PROFILES_SAMPLE_RATE`. Performance traces are never sent.

### Security
- A failed background task no longer logs its arguments, which could include parents' email addresses and children's names.

## [1.1.0] - 2026-12-20

### Added
- **US-Origin IBM Granite Guardian Safety Stack** — switched default neural safety classifier across config, Docker, installers, launchers, and enterprise build scripts to `granite4.1-guardian:8b-q4_K_M` (Apache 2.0, single-pass `k12_byoc` policy — 24/24, 1.000 precision/recall, 0% FPR) with `granite3-guardian:8b` and `granite3-guardian:2b` fallbacks, plus guard benchmark (`evals/safety/bench_guard.py`) and red-team suites (`evals/safety/redteam_suite.py`).
- **SilverBullet Study Vault** — open-source Markdown working memory per child profile with strict NY S9051B / COPPA-safe academic filtering, one-click Anki (`.apkg` / `.tsv`) flashcard export, symlink-escape protection, and cascading COPPA export & hard-delete.
- **Tier 1 & Tier 2 Sandboxed Learning Suite** — browser-only pinned Pyodide WASM Python sandbox (zero host execution access), Excalidraw whiteboard, Kiwix offline reference library, Speaches local voice (STT/TTS), allowlisted SearXNG search, Caddy automatic HTTPS, and Uptime Kuma monitoring.
- **Built-In Dependency & Release Updater** — CLI (`core/updater.py`), Admin UI Updates tab, Dependabot configuration, and weekly dependency-updater workflow.
- **Real-Server Playwright E2E, PostgreSQL + Redis CI, and Staging Verifier** — added `scripts/staging_verify.py`, real-server Playwright dashboard E2E tests, and PostgreSQL 17 + Redis full-stack integration jobs.
- **Refreshed Website & AI-Readable Discovery Pages** — rebuilt `website/` with fixed vector OG preview card, dedicated `#safety` section, instant SSR first paint, `/sitemap.xml`, semantic HTML `/ai-summary/` (`FAQPage` + `TechArticle` JSON-LD), `/llms.txt`, `/llms-full.txt`, and AI crawler directives in `robots.txt`.

### Fixed
- **6-Slice Vertical Production & Security Audit** — resolved 16 production, security, COPPA, SQLCipher, and dashboard bugs across auth password-reset/email verification, cascading COPPA Study Vault & Open WebUI account hard-delete, encrypted session transcript decryption, active daily time limit enforcement, WebSocket `subscribe_profile` IDOR, Bearer-authenticated Anki blob downloads, Caddy `/health/*` routing, wrong-key SQLCipher handling, alert/incident acknowledgment sync, and `naked-eye` safety false positives.
- **CI/CD & Security Scanning 100% Green** — resolved PostgreSQL `LIKE` `%` parameter escaping in `safety/safety_monitor.py`, aligned CI matrix to Python 3.11/3.12 and Postgres 17, fixed CodeQL (`py/log-injection`, `py/incomplete-url-substring-sanitization`), Bandit (`B324`/`B608`), and `pip-audit` dependency CVEs.

### Changed
- **Parent & Admin Dashboard Ergonomics** — polished contrast, modal dialogs, alert deduplication, human-readable incident type labels, stat-grid layout, and mobile responsiveness.

## [Unreleased] - 2026-07-07

### Added
- **Pedagogy guidance-enforcer (homework integrity)** (#207, #208, #209) — a
  fail-open output post-processor for the one tutoring residual (the tutor
  occasionally hands over the final answer under a "just give me it" push). When
  it detects a revealed answer on a homework turn, it regenerates ONCE to withhold
  it and guide instead. An LLM "did this reveal the answer?" confirm runs on every
  homework turn (a minority of turns; it catches word-form reveals like "equals
  four" that a regex cannot); the rewrite is re-vetted through the safety
  `check_output` before it reaches the child, and any confirm/re-prompt error or
  timeout serves the original — it never blocks a turn. OFF by default
  (`GUIDANCE_ENFORCEMENT_ENABLED`); a blind-judged canary measured homework
  reveals converting pedagogy 0→2 with no correctness/tone regression.
- **Child-safety disclosure banner in the chat UI** — `scripts/owui_connect.py`
  now seeds a persistent, non-dismissible Open WebUI banner combining the
  AI-generated-content notice + the crisis/988 notice (vetted dashboard wording)
  into OWUI's `ui.banners` config, idempotently, for both the sqlite (home) and
  Postgres (k8s) paths. Runs as part of the existing deploy/seed step; closes the
  last chat-UI disclosure gap in `docs/compliance/REQUIRED_DISCLOSURES.md`.
- **Parent onboarding & child identity linking** (#194) — separates the three
  identities the schema was built for: a parent (dashboard account, no chat
  login), a child chat login (Open WebUI user id, stored on
  `child_profiles.owui_user_id`), and a child profile. The safety proxy now
  resolves each child by their own `owui_user_id`; an admin-gated
  `POST /api/admin/families` provisions a parent + per-child OWUI logins +
  linked profiles atomically, with compensating rollback.
- **Open WebUI as a first-class enterprise k8s workload** (#196) — Deployment +
  Service + PVC, its `openwebui` Postgres role/DB provisioned declaratively via
  CNPG `managed.roles` + a `Database` CRD (non-superuser, isolated from
  `snflwr_db`), NetworkPolicies that let OWUI reach only the safety proxy + its
  Postgres (never Ollama directly — enforced at L3/L4), a config-seed Job that
  wires the proxy bearer into OWUI's Postgres config, and a TLS ingress. The
  k8s enterprise stack is no longer API-only.

### Fixed
- **`OPEN_WEBUI_URL` server-to-server gap** (#195) — the `snflwr-api` container
  defaulted to an unreachable `localhost:3000`, breaking the admin OWUI-SSO
  bridge, profile sync, and the new families endpoint. Split into
  `OPEN_WEBUI_INTERNAL_URL` (server→OWUI, defaults to `OPEN_WEBUI_URL`) so the
  browser-facing value stays separate; wired into the compose files.
- **Open WebUI k8s pod would not start** (#197) — the upstream OWUI v0.9.6 image
  runs as root, so `runAsNonRoot: true` made the kubelet refuse the pod
  (`CreateContainerConfigError`). Caught on a live kind+Calico validation
  cluster. Set `runAsNonRoot: false` (capabilities still fully dropped +
  privilege escalation disabled + network-isolated).
- **Open WebUI could not cold-start under its own egress NetworkPolicy** (#198) —
  OWUI fetches its embedding model from HuggingFace at startup, which the egress
  policy blocks. Set `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1` so it loads
  the model from the PVC cache; documented the rollout order (first boot caches
  the model before the netpol is applied).

### Changed
- **CNPG off-cluster PITR is now opt-in** (#206) — the CloudNativePG cluster
  shipped an *active* `backup:` block with placeholder `s3://CHANGE-ME-bucket`
  values, so applying it would make CNPG silently fail WAL archiving (reads as
  "PITR is on"). The `backup:` block and `ScheduledBackup` are now commented out
  with step-by-step enablement docs; the default cluster stays 3-node HA with
  local WAL, and off-cluster archiving requires an operator to add real S3 creds.
- **Tutoring-eval scorer calibration** (#203, #204, #205) — fixed a family of
  deterministic-scorer bugs in `evals/tutoring/` (a fraction/word-form
  false-positive in reveal detection; homework refusals docked against a
  full-answer word floor; readability decaying on band width instead of absolute
  grades). Makes the eval's measurement trustworthy; no app/runtime change.

### Security
- **Open WebUI k8s hardening** (#198) — `seccompProfile: RuntimeDefault` on the
  OWUI Deployment + config-seed Job.
- **Version-update nag removed** (#193) — pinned OWUI is a deliberate choice;
  disabled the "new version available" banner.

## [Prior Unreleased] - 2026-06-27

### Changed
- **CI quality gates hardened** — pylint floor raised `5.0 → 8.0` (code sits at
  8.30); Bandit now *blocks* on medium-severity/medium-confidence findings (was
  high/high in `ci.yml`, advisory `|| true` in `security-scan.yml`); the JSON
  report generation stays non-blocking for artifact upload.
- **mypy now checks untyped function bodies** across `api/core/safety/storage/
  utils` (`check_untyped_defs = True`, removing the per-module opt-outs). Closed
  the resulting ~56 findings with real type annotations — including a latent
  `AttributeError` in `SessionCacheMixin` when Redis init takes the fallback
  path (`_redis` is now a class-level annotated default).

### Added
- **Scheduled DR drill** (`.github/workflows/dr-drill.yml`) — re-runs the
  Postgres backup/restore suite weekly (and on demand) so the restore guarantee
  stays honest between commits, independent of push-triggered CI.

- **Opt-in `gemma4:31b` high-end tutor tier** (`SNFLWR_ENABLE_GEMMA_31B`, GPU
  ≥26GB so it co-resides with the 8B safety classifier). A stronger-judge bake-off
  found it ~tied with `gemma4:e4b` on tutoring quality, so it's for big-GPU
  headroom, not better quality.
- **Hold-back streaming** (`CHAT_STREAMING_ENABLED`) — streams the tutor reply
  once the safety pipeline has vetted it (~1–2s first token vs buffered), without
  weakening output checking.
- **Self-healing GPU watchdog** (`scripts/gpu_watchdog.sh`) — auto-recovers the
  silent GPU→CPU fallback that made the tutor run ~20× slower undetected.
- **Scheduled, verified, alerting backups** — a daily compose `backup-cron`
  sidecar (home) and a k8s `backup-cronjob.yaml` (enterprise); a `verify`
  integrity action and operator-alert-on-failure; opt-in fail-closed off-host
  (rclone) copy.
- **Required disclosures surfaced in the dashboard** (AI-content + crisis/988
  footer; Settings "Safety & Disclosures") — `components/disclosures.js`.
- **Enterprise k8s hardening** — Ollama model `PersistentVolumeClaim` (no
  ~10–20GB re-pull on restart), daily backup CronJob, and load-balancer failover.
- **Tutor backbone switched to `gemma4:e4b`** (won the June 2026 tutoring
  bake-off); low-RAM fallback tiers were later removed (2026-09-10).
- **Guarded upgrade framework** — `./deploy.sh --upgrade <owui|ollama|model>`
  pulls, snapshots, smoke-tests, and auto-rolls-back per component. New scripts:
  `guarded_upgrade.sh`, `gh_latest_release.py`, `model_canary.py`,
  `owui_connect.py`. See `docs/guides/UPGRADE_FRAMEWORK.md`.
- **Semantic safety classifier enabled** — `deploy.sh` now pulls `SAFETY_MODEL`
  (default `llama-guard3:8b`) so the ML safety layer is on by default; an
  operator alert fires if it is disabled at startup.
- **Crisis escalation wired into the proxy path** students use — self-harm/major
  blocks now record a DB incident + parent alert (previously only on the
  unused `chat.py` route). Fail-safe.
- Open WebUI pinned via `OWU_IMAGE_TAG` (v0.9.6), Ollama via `OLLAMA_IMAGE_TAG`
  (0.30.10); `ENABLE_INITIAL_ADMIN_SIGNUP` for first-admin creation.
- **Open WebUI 0.10.x new-surface lockdown** — 0.10 introduced team
  folder-sharing, per-user webhooks, automations, a calendar, and a web/URL
  upload path. The compose env now explicitly denies every new student-reachable
  surface (`USER_PERMISSIONS_CHAT_WEB_UPLOAD/IMPORT`,
  `FEATURES_DIRECT_TOOL_SERVERS/AUTOMATIONS/USER_WEBHOOKS/CALENDAR`,
  `FOLDERS_ALLOW_SHARING`, public-sharing perms) plus global kill-switches
  (`ENABLE_USER_WEBHOOKS/AUTOMATIONS/CALENDAR/NOTES/CHANNELS`) — set even where
  the 0.10 default is already off, so an upstream flip can't reopen them. Kept
  for when 0.10 is adopted (see the revert note below).
- **Reverted the OWUI pin 0.10.2 → 0.9.6.** The 0.10.2 upgrade was attempted and
  fully wired (guarded upgrader, DB migrations, all fixes below), but OWUI 0.10's
  UI **cannot live-render our tutor's streamed answer**: gemma4:e4b emits a
  native `thinking` (reasoning) field, and 0.10's reasoning display leaves the
  answer blank until a page reload (the reply is generated and saved correctly).
  Proven not to be the proxy (direct-to-Ollama fails identically) and not
  OWUI-universal (a plain non-reasoning model renders live on 0.10). 0.9.6
  renders the reasoning stream fine. Re-adopt 0.10 once OWUI fixes its reasoning
  renderer or the tutor moves to a non-reasoning backbone. All proxy fixes and
  the lockdown are version-independent and stay.
- `docs/architecture/REQUEST_FLOW_AND_SAFETY.md`, `docs/compliance/REQUIRED_DISCLOSURES.md`.

### Changed
- **Versioned database migrations** — replaced the ad-hoc schema mechanisms
  (inline CREATE+ALTER on startup, the `schema.sql` differ, and loose `*.sql`
  files) with a single lightweight runner (`database/migrations/`). Migrations
  are ordered, dialect-aware (SQLite + Postgres), reversible to an explicit
  target, and tracked in a `schema_migrations` table. Existing databases are
  auto-detected and stamped at the baseline on first run; fresh installs run
  `0001 → head`. Startup, `database/init_db.py`, and `python -m database.migrate`
  all apply migrations through the runner; `storage/schema.py` is the single
  source of schema truth.

### Fixed
- **Tutor model is pinned server-side for students** (hardening, #190) — the
  Ollama proxy trusted the client-supplied `model` on `/api/chat`, so a crafted
  student request naming the raw backbone could run it unpinned (losing the
  tutor Modelfile's system/safety prompt). Student turns now coerce any model
  outside `_student_visible_models()` to the tutor before forwarding. The safety
  pipeline already ran regardless, so this closes a defense-in-depth gap.
- **Students can see the tutor model on Open WebUI ≥0.10** — 0.10 applies model
  access-control to base Ollama models, so a non-admin student's model dropdown
  came up **empty** and they couldn't start a chat at all. Set
  `BYPASS_MODEL_ACCESS_CONTROL=true` across the compose files: the `snflwr-api`
  proxy is the real enforcement point (it filters `/api/tags` per-student to
  only `snflwr.ai` and runs the full safety pipeline), so OWUI's gate is
  redundant here and only broke student access. Verified end-to-end: a
  provisioned student now selects the tutor, gets a rendered answer, and a
  blocked prompt shows the safe-redirect message.
- **Block / safe-redirect messages render on Open WebUI ≥0.10** — early gate
  responses (rate-limit, circuit, license, no-profile, COPPA, input-safety) were
  returned as a non-streaming `JSONResponse`, which OWUI 0.10 won't render when a
  stream was requested — a blocked child saw a blank bubble instead of the
  988/safe-redirect text. Blocks now honour the requested format: a single NDJSON
  chunk when `stream=True`, JSON otherwise.
- **Tutor answers render on Open WebUI ≥0.10** — the tutor is a reasoning model
  and emits a `message.thinking` field; OWUI 0.10's new reasoning display
  mishandled it on the proxied stream and rendered a blank answer. The proxy now
  strips `thinking` from every response path (streaming + non-streaming), keeping
  the model's reasoning server-side. `content` — the only field output-safety
  vets — is untouched, and the raw chain-of-thought never reaches a child.
- **API image now includes `database/`** — the Dockerfile never copied the
  `database/` package, so an image built from current `main` failed to boot
  (`No module named 'database'` once the migration runner loads at startup).
- **Database now actually encrypted at rest** — the image lacked a SQLCipher
  driver, so encryption silently fell back to plaintext. Ship `sqlcipher3-binary`;
  fix the schema-init and VACUUM paths that bypassed the encrypted adapter;
  persist `DB_ENCRYPTION_KEY` in `.env.home`.
- Open WebUI ↔ proxy authentication (model list was empty); student model
  visibility (students no longer see backbone/backup model variants);
  `deploy.sh` API wait-loop abort; safety-incident log file permissions.
- **Per-child COPPA consent gate now enforced on the native chat route too** —
  it previously lived only in the Ollama proxy, so an under-13 profile without
  verified consent could reach the tutor via `/api/chat/send`. Shared, fail-closed
  logic in `core/coppa_gate.py`; both paths use it.

### Security
- **Production security gate no longer skippable via env-var inconsistency** —
  `is_production()` (which drives the prod hardening checks) now honors both
  `ENVIRONMENT` and `SNFLWR_ENV`; setting only `SNFLWR_ENV=production` previously
  bypassed the entire gate.
- **Raw Ollama endpoints locked down** — `/api/generate`, `/api/embed*` (raw,
  unfiltered completion) and `/api/pull|delete|copy` (model management) are now
  genuine-admin-only; students can only reach the safety-gated `/api/chat`.
- **Safety classifier fails closed** when unavailable (`SAFETY_CLASSIFIER_REQUIRED`
  defaults true; under-13 always blocked).
- **SMTP/`ADMIN_EMAIL` hard-required in production** — a blank destination/
  credentials now fails startup instead of silently dropping child-safety and
  operator alerts.
- Note: the `[1.0.0]` "AES-256 encryption for data at rest" entry was
  aspirational — at-rest encryption is actually enforced as of this release.

## [1.0.0] - 2026-01-09

### Added
- **Core Platform**
  - K-12 safe AI learning platform with privacy-first design
  - Offline operation support via USB deployment
  - Multi-child profile management with age-appropriate content filtering

- **Security & Encryption**
  - AES-256 encryption for data at rest
  - Argon2id password hashing with PBKDF2 fallback
  - CSRF protection with double-submit cookie pattern
  - Rate limiting with Redis (in-memory fallback)
  - HSTS header enforcement
  - Generic exception handler to prevent stack trace leakage

- **Safety Features**
  - Multi-layer content filtering for child safety
  - Real-time safety monitoring
  - Incident logging and parent alerts
  - Age-adaptive response validation

- **Authentication & Authorization**
  - JWT-based authentication
  - Parent/child account hierarchy
  - Session management with secure token handling

- **API**
  - 43 REST endpoints
  - WebSocket support for real-time chat
  - Comprehensive input validation via Pydantic

- **Database**
  - SQLite for development/small deployments
  - PostgreSQL support for enterprise scale
  - Optional SQLCipher encryption for SQLite

- **Compliance**
  - COPPA compliance for children under 13
  - FERPA compliance for educational records
  - Parental consent verification
  - Audit logging for all sensitive operations

- **CI/CD**
  - GitHub Actions with 9 CI jobs
  - Security scanning (CodeQL, Trivy, Bandit, Gitleaks)
  - Multi-Python version testing (3.10, 3.11, 3.12)
  - 70% code coverage requirement

- **Documentation**
  - 69 markdown documentation files
  - API reference and examples
  - Deployment guides (Docker, Kubernetes, USB)
  - Compliance documentation

### Security
- All security headers implemented (CSP, X-Frame-Options, X-Content-Type-Options, HSTS)
- No hardcoded secrets
- PII-safe logging

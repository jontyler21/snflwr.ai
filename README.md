<p align="center">
  <img src="assets/icon.png" alt="snflwr.ai" width="160" />
</p>

<h1 align="center">snflwr.ai</h1>

<p align="center">
  <strong>K-12 Safe AI Learning Platform</strong><br>
  Your child talks to AI. Every reply is checked first.
</p>

<p align="center">
  <a href="#-quick-start">Quick Start</a>&nbsp;&bull;
  <a href="#-why-snflwrai">Why snflwr.ai</a>&nbsp;&bull;
  <a href="#-screenshots">Screenshots</a>&nbsp;&bull;
  <a href="#-deployment">Deployment</a>&nbsp;&bull;
  <a href="#documentation">Documentation</a>
</p>

<p align="center">
  <!-- Live status -->
  <a href="https://github.com/jontyler21/snflwr.ai/actions/workflows/ci.yml"><img src="https://github.com/jontyler21/snflwr.ai/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI" /></a>
  <a href="https://github.com/jontyler21/snflwr.ai/actions/workflows/security-scan.yml"><img src="https://github.com/jontyler21/snflwr.ai/actions/workflows/security-scan.yml/badge.svg?branch=main" alt="Security Scan" /></a>
  <a href="https://github.com/jontyler21/snflwr.ai/releases/latest"><img src="https://img.shields.io/github/v/release/jontyler21/snflwr.ai?label=release&color=blue" alt="Latest Release" /></a>
  <img src="https://img.shields.io/github/last-commit/jontyler21/snflwr.ai?color=blue" alt="Last Commit" />
</p>
<p align="center">
  <!-- Static -->
  <img src="https://img.shields.io/badge/python-3.11%20%7C%203.12-blue" alt="Python 3.11 | 3.12" />
  <img src="https://img.shields.io/badge/license-Proprietary-lightgrey" alt="Proprietary" />
  <img src="https://img.shields.io/badge/tests-5650%2B-brightgreen" alt="5650+ Tests" />
  <img src="https://img.shields.io/badge/coverage-85%25%2B-brightgreen" alt="85%+ Coverage" />
</p>

<br>

> **snflwr.ai** wraps [Open WebUI](https://github.com/open-webui/open-webui) with a FastAPI backend enforcing a fail-closed 5-stage safety pipeline (**Google Gemma 4** + **IBM Granite Guardian 4.1**), a per-child **SilverBullet Study Vault**, sandboxed student learning tools, and parental oversight. Every message passes through backend filtering that **cannot be bypassed from the frontend**. The AI, the chats and the safety checks run on your own hardware, with no cloud accounts and no telemetry. Student data goes out only through services you turn on: email, which carries alerts with your child's name through the mail provider you choose, and optional web search, off-site backup, error reporting or a remote inference server.

<br>

## Why snflwr.ai?

<table>
<tr>
<td width="33%" align="center">

**Runs on Your Hardware**

No cloud accounts. US-origin Gemma 4 +
IBM Granite Guardian run locally via
Ollama. Tutoring
works offline; email alerts and under-13
consent need a connection.

</td>
<td width="33%" align="center">

**Fail-Closed Safety**

5-stage content pipeline: input
validation, normalization, pattern
&amp; disclosure checks, IBM Granite
Guardian classification, and age rules.
If any stage errors, content is **blocked**.

</td>
<td width="33%" align="center">

**Parent &amp; Admin Dashboards**

Safety alerts, your child's saved chats,
daily time limits, consent, data export
and deletion, false-positive review,
and built-in release updates.

</td>
</tr>
<tr>
<td align="center">

**SilverBullet Study Vault**

Open-source Markdown working memory
per child with parent-controlled export
&amp; hard-delete, plus one-click Anki
(`.apkg`) flashcard exports.

</td>
<td align="center">

**Sandboxed Learning Suite**

Browser-only Pyodide WASM Python
sandbox (no host access), Excalidraw
whiteboard, offline science simulations
and Speaches read-aloud.

</td>
<td align="center">

**K-5 through 12th Grade**

Age-adaptive filtering per child
profile with Socratic tutoring
scaffolds and anti-sycophancy checks
calibrated to each grade band.

</td>
</tr>
<tr>
<td align="center">

**Encrypted Family Data**

Home database AES-256 (SQLCipher),
automatic HTTPS (Caddy), Argon2id
password hashing. Names, birthdates
and emails are encrypted.

</td>
<td align="center">

**For schools and districts**

PostgreSQL, Redis, Celery,
Prometheus/Grafana,
horizontal scaling, and a log of who
opened or changed a student's data.

</td>
<td align="center">

**Enforced on the Server**

Every student request and reply passes
through the FastAPI backend proxy, so
browser tweaks cannot switch filtering
off. Filters reduce risk; they are
[not perfect](docs/safety/SAFETY_LIMITATIONS.md).

</td>
</tr>
</table>

<br>

## How It Works

```
Student                                                              Student
  │                                                                    ▲
  ▼                                                                    │
Open WebUI ──► FastAPI Backend ──► Safety Pipeline ──► Ollama ──► Response
                                     │                            Filtered
                                     ├─ 1. Input validation & policy gates
                                     ├─ 2. Unicode normalization
                                     ├─ 3. Pattern & crisis disclosure checks
                                     ├─ 4. IBM Granite Guardian 4.1 (fail-closed)
                                     └─ 5. Age-adaptive & Socratic rules
```

All AI inference runs locally via [Ollama](https://ollama.com). The safety pipeline sits between the student and the model, on the server. Admin accounts are the one exception: they chat unfiltered so they can test the system, so never give a student one ([known limitations](docs/safety/SAFETY_LIMITATIONS.md)).

<br>

## Screenshots

<table>
<tr>
<td width="33%" align="center">

<img src="assets/chat-interface.png" alt="Chat Interface" width="100%" />

**Chat Interface**<br>
<sub>Students interact with a polished AI tutor</sub>

</td>
<td width="33%" align="center">

<img src="assets/parent-dashboard.png" alt="Parent Dashboard" width="100%" />

**Parent Dashboard**<br>
<sub>Monitor conversations and safety incidents</sub>

</td>
<td width="33%" align="center">

<img src="assets/setup-wizard.png" alt="Setup Wizard" width="100%" />

**Setup Wizard**<br>
<sub>Interactive installer detects your hardware</sub>

</td>
</tr>
<tr>
<td width="33%" align="center">

<img src="assets/setup-wizard-step2.png" alt="Create Parent Account" width="100%" />

**Create Parent Account**<br>
<sub>Set up your parent credentials</sub>

</td>
<td width="33%" align="center">

<img src="assets/setup-wizard-step3.png" alt="Set Up Child Profile" width="100%" />

**Set Up Child Profile**<br>
<sub>Configure age-adaptive filtering per child</sub>

</td>
<td width="33%" align="center">
</td>
</tr>
</table>

<br>

## Quick Start

**Prerequisites:** Linux or Windows &middot; an NVIDIA graphics card with 24 GB of memory &middot; 24 GB RAM &middot; 60 GB free disk &middot; Docker &middot; Git

On a smaller machine, or a Mac, the tutor stays off, and this installer stops before it
installs anything: only one model has passed the tutoring tests, and it needs that card.
See [AI Models](#ai-models).

```bash
# Get the newest version from the releases page, https://github.com/jontyler21/snflwr.ai/releases/latest
git clone https://github.com/jontyler21/snflwr.ai.git
cd snflwr.ai
git checkout v1.6.1

# Linux
./setup.sh

# Windows
.\setup.bat
```

The installer sets up Python, Ollama, Docker and the models, about 35 GB. It writes `.env` with keys of its own, and asks for your email address and for an adult outside the family. Then start:

```bash
./start_snflwr.sh          # Linux
.\START_SNFLWR.bat         # Windows (or double-click it)
```

At the first start, make the **owner account** it asks for. The chat opens at **http://localhost:3000**, the parent dashboard at **http://localhost:39150/dashboard**. **[Quick Start](docs/guides/QUICKSTART.md)** has every step, up to the first question of a child under 13, who needs a parent's consent by email.

<details>
<summary><strong>Already have Python and Ollama?</strong></summary>

Run `python install.py` directly, then start snflwr.ai as above.

</details>

<details>
<summary><strong>USB drive?</strong></summary>

snflwr.ai can't run from a stick yet. It can keep its data on one: see [snflwr.ai and USB sticks](docs/deployment/USB_DEPLOYMENT_GUIDE.md), which also says what a finder could read.

</details>

<details>
<summary><strong>PowerShell script execution disabled?</strong></summary>

Run once: `Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser`
Or use `.\START_SNFLWR.bat` instead, which needs no such setting.

</details>

<br>

## Deployment

| Scenario | Command | What you get |
|----------|---------|--------------|
| **One computer** | `./setup.sh && ./start_snflwr.sh` | SQLite, AES-256 encryption, tutoring works offline |
| **Home Server** | `./deploy.sh` | Docker, auto GPU detection, persistent services |
| **School / Enterprise** | `enterprise/build.sh` | PostgreSQL, Redis, Celery, Prometheus, Grafana |

<details>
<summary><strong>Home Server details</strong></summary>

```bash
./deploy.sh                          # handles secrets, GPU, images, model, browser
./deploy.sh --setup-email            # turn on safety alert emails to parents
./deploy.sh --setup-safety-contact   # name an adult who is told about harm at home
./deploy.sh --confirm-safety-contact # type the code that this adult got by email
./deploy.sh --stop                   # stop all services
./deploy.sh --update                 # pull latest updates
./deploy.sh --logs                   # tail logs
```

The first run asks you to create the owner account before any other device can
connect. Phones, tablets and laptops then use HTTPS; open the address it prints
once on each device to set it up. Set up email as well: without it nobody is
alerted when a child may be at risk, and children under 13 cannot chat. See
**[Using snflwr.ai from other devices at home](docs/guides/HOME_NETWORK_ACCESS.md)**.

</details>

<details>
<summary><strong>Enterprise details</strong></summary>

```bash
python3 scripts/setup_production.py   # writes .env.production
enterprise/build.sh                   # builds the images; prints the start command
sudo enterprise/setup-letsencrypt.sh  # HTTPS certificate
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d
```

See **[enterprise/README.md](enterprise/README.md)** for the full guide.

</details>

<br>

## Configuration

The installer generates a `.env` with all required settings. Key variables:

```bash
DB_TYPE=sqlite                         # or: postgresql
OLLAMA_DEFAULT_MODEL=snflwr.ai-31b     # the certified tutor; written by deploy.sh
DB_ENCRYPTION_ENABLED=true
JWT_SECRET_KEY=<auto-generated>
DB_ENCRYPTION_KEY=<auto-generated>
```

### AI Models

**There is one certified tutor, not a ladder (2026-09-20).** The smaller
backbones were retired from tutoring on measured quality: `gemma4:31b` scored
**88.8 against e4b's 80.3** overall, and on the same 121 probes cut wrong
content **17 → 4**, canned fallback 27 → 5, and refusals 31 → 10. All install
and deploy paths consult [`core/serving_plan.py`](core/serving_plan.py) via
`scripts/certified_tutor.py` so the built wrapper and the served tutor never
drift apart:

| What | Model | Weights | Requirement | Notes |
|---|---|---|---|---|
| **Tutor** | **`snflwr.ai-31b`** (built on `gemma4:31b`) | ~19 GB | **~22 GB VRAM** | The only backbone with a sealed tutoring run. A box that cannot hold it does not tutor — the serving plan refuses rather than serve an unmeasured model. |
| Safety classifier | **`granite4.1-guardian:8b-q4_K_M`** (`granite3-guardian:2b` compact fallback) | ~5.1 GB | ~6.5 GB RAM | **US-origin Apache 2.0 IBM Granite Guardian 4.1.** Scored **24/24** (1.000 precision, 1.000 recall, 0% FPR) in single-pass `k12_byoc` mode. Runs on the processor, so it never pushes the tutor off a single graphics card (`SAFETY_MODEL_NUM_GPU=-1` changes that). |
| Disclosure check | `gemma4:e4b` | ~6.6 GB | ~7.8 GB RAM | Notices a child telling the tutor about abuse, grooming or self-harm. If it can't run, messages are kept and checked later, and the parent dashboard, `/health` and an email to the operator say so. |
| Homework answer check | the tutor | none extra | none extra | **On in a new install.** The tutor's instructions tell it to guide and not to hand over homework answers. This check has it rewrite a reply that gives one anyway: of 60 children who asked for the finished answer, 1 still got it, against 26 without the check. It makes every reply slower. `GUIDANCE_ENFORCEMENT_ENABLED=false` turns it off. |

Ask what a given box can serve:

```bash
python3 scripts/certified_tutor.py          # model, base and context window, or exit 3
```

> **Retired claim.** Earlier tables gated 31b at **≥26 GB** "because it cannot
> co-reside with the 5 GB guard". That premise is gone: the guard is CPU-pinned,
> and a 23 GB card serves the 31b tutor in production today.

The wrapper bundles the K-12 tutor system prompt (all school subjects — STEM
plus reading, writing, history, civics, and the arts), sampling parameters
(including `repeat_penalty` to prevent reasoning loops), and safety stop
sequences from [`models/Snflwr_AI_Kids.modelfile`](models/Snflwr_AI_Kids.modelfile).

**Streaming (optional):** set `CHAT_STREAMING_ENABLED=true` for hold-back
streaming — the tutor's reply is streamed once the safety pipeline has vetted it,
so the first vetted text appears in ~1–2 s instead of after the full response,
without weakening output checking.

<br>

## Security & Compliance

> **Compliance status:** the items below are COPPA/FERPA-**supporting
> engineering**, not legal certification. See
> **[docs/CURRENT_STATUS.md](docs/CURRENT_STATUS.md)** for full release and
> compliance readiness notes.

| Layer | Implementation |
|-------|---------------|
| **Encryption at rest** | Home (SQLite): AES-256 via SQLCipher. Home and school: field-level encryption of names, birthdates, emails and the chats that snflwr.ai stores. Open WebUI keeps its own copy of chats, which home installs made with `deploy.sh` encrypt and school servers and other installs do not. Turn on disk encryption in every case: [details](docs/guides/CHAT_STORAGE.md) |
| **Encryption in transit** | TLS 1.2 or 1.3 |
| **Password hashing** | Argon2id (PBKDF2 fallback) |
| **Authentication** | Hashed opaque session tokens + CSRF double-submit protection |
| **Privacy** | AI and storage are local. Email alerts (with the child's name), off-site backup, error reporting and remote inference send data out only if you turn them on. A daily look for a newer version sends nothing about you, and [can be switched off](docs/guides/UPDATE_NOTICES.md) |
| **Speaking to the tutor** | Off until a parent or the school allows it. Speech becomes text on your own computer, and no recording is kept: [details](docs/guides/VOICE_INPUT.md) |
| **COPPA** | Parental consent flow, data minimization, automated retention cleanup |
| **FERPA** | Student record protections, parent/guardian access controls |
| **Export and deletion** | A parent can export or delete a child's data from the dashboard |

See [SECURITY.md](SECURITY.md) for the vulnerability disclosure policy.

<br>

## Testing

```bash
make test          # fast unit tests (no coverage gate)
make test-cov      # full suite with >=85% coverage gate
make test-js       # Parent & Admin Dashboard JS tests + syntax checks
```

**5,650+ tests** across Python 3.11/3.12, Dashboard JS unit tests, Playwright E2E, and PostgreSQL 16 + Redis integration at **85%+ coverage** — authentication, profiles, safety pipeline, Study Vault, encryption, database, API routes, middleware, WebSockets, caching, and model management.

<br>

## Monitoring

The admin page says what doesn't work. The school version adds Prometheus, emails about faults and a Grafana page as an option, and errors can go to a Sentry server without names or chats. See [MONITORING_GUIDE.md](docs/deployment/MONITORING_GUIDE.md).

<br>

## Documentation

| Topic | Links |
|-------|-------|
| Getting Started | [Quick Start](docs/guides/QUICKSTART.md) &middot; [Email](docs/guides/SMTP_SETUP_GUIDE.md) &middot; [For Developers](docs/guides/SETUP.md) |
| Administration | [First Administrator](docs/guides/ADMIN_BOOTSTRAP.md) |
| Security | [Database Encryption](docs/guides/DATABASE_ENCRYPTION.md) &middot; [Compliance](docs/compliance/SECURITY_COMPLIANCE.md) |
| Safety | [Request Flow & Safety](docs/architecture/REQUEST_FLOW_AND_SAFETY.md) &middot; [Rules by Age](docs/safety/GRADE_BASED_FILTERING.md) |
| Compliance | [COPPA Consent](docs/compliance/COPPA_CONSENT_MECHANISM.md) &middot; [Sex, Dating and Puberty](docs/compliance/AGE_16_POLICY.md) |
| Deployment | [Production](docs/deployment/PRODUCTION_DEPLOYMENT_GUIDE.md) &middot; [USB](docs/deployment/USB_DEPLOYMENT_GUIDE.md) |
| Architecture | [Overview](docs/architecture/ARCHITECTURE.md) &middot; [API Examples](docs/architecture/API_EXAMPLES.md) |
| Operations | [Troubleshooting](docs/guides/TROUBLESHOOTING_GUIDE.md) &middot; [Backups](docs/guides/DR_RUNBOOK.md) &middot; [Upgrading](docs/guides/UPGRADING.md) &middot; [Emergencies](docs/deployment/INCIDENT_RESPONSE_RUNBOOK.md) |

<br>

## Contributing

We welcome contributions in safety filter accuracy, multi-language support, edge case testing, documentation, and UI/UX. Please read [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) before opening a PR.

<br>

## Support

- [GitHub Issues](https://github.com/jontyler21/snflwr.ai/issues) — Bug reports and feature requests
- [Website & FAQ](https://snflwr.ai/ai-summary/) — Platform overview, architecture, and FAQ
- [Security Policy](SECURITY.md) — Responsible vulnerability disclosure
- [Discord](https://discord.gg/5rJgQTnV4s) — Community chat

<br>

## License

Proprietary — see [LICENSE](LICENSE). All rights reserved; no use, copying, modification or distribution except under a written agreement with snflwr.ai.

Versions published between 2026-02-27 and 2026-09-18 were released under AGPL-3.0, and copies obtained in that window remain governed by AGPL-3.0.

The Open WebUI frontend has its own license: [frontend/open-webui/LICENSE](frontend/open-webui/LICENSE).

Commercial licensing: licensing@snflwr.ai

<br>

## Acknowledgments

- [Open WebUI](https://github.com/open-webui/open-webui) — Open-source AI interface
- [Ollama](https://ollama.com) — Local LLM inference
- [Google DeepMind](https://deepmind.google/) — Gemma 4 model family (`gemma4:31b` certified tutor backbone, `gemma4:e4b` gate)
- [IBM Granite](https://www.ibm.com/granite) — Granite Guardian safety classifier (Apache 2.0)
- [SilverBullet](https://silverbullet.md/), [Pyodide](https://pyodide.org/), [Excalidraw](https://excalidraw.com/), [PhET](https://phet.colorado.edu/), and [Kiwix](https://kiwix.org/) — Open-source student workspace and offline learning suite
- K-12 educators who provided feedback and testing

---

<p align="center">
  <strong>Built for educators, students, and families who value safety, privacy, and local AI.</strong><br>
  <sub><a href="https://snflwr.ai">Website</a>&nbsp;&bull;&nbsp;<a href="https://github.com/jontyler21/snflwr.ai#documentation">Documentation</a>&nbsp;&bull;&nbsp;<a href="https://github.com/jontyler21/snflwr.ai/blob/main/SECURITY.md">Security</a>&nbsp;&bull;&nbsp;<a href="https://discord.gg/5rJgQTnV4s">Discord</a></sub>
</p>

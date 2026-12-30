---
---

# Setup for Developers

This page is for people who change the code. To use snflwr.ai, follow the [Quick Start](QUICKSTART.md), the [home server guide](HOME_NETWORK_ACCESS.md) or, for a school, [enterprise/README.md](../../enterprise/README.md). [CONTRIBUTING.md](../../CONTRIBUTING.md) has the rules for code and pull requests.

## The tests, without a graphics card

```bash
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt

make test          # Python tests, without external services
make test-js       # tests of the dashboards, needs Node
make lint
make typecheck
```

Tests that name PostgreSQL or Redis are skipped where those don't run. The GitHub workflow in `.github/workflows/ci.yml` starts both, and is the last word on what has to pass.

## The whole app

`./start_snflwr.sh`, or `.\START_SNFLWR.bat` on Windows, does all of this:

1. writes the secrets that `.env` lacks (`scripts/start_settings.py`)
2. starts Ollama and gets the safety models
3. asks `scripts/certified_tutor.py` which tutor the graphics card can hold, and builds it from `models/Snflwr_AI_Kids.modelfile`
4. starts the API on port 39150
5. starts the chat page, Open WebUI, in Docker on port 3000, connected to the API

`python scripts/certified_tutor.py --check-free` says beforehand whether the card can hold the tutor. The app tutors only with a model that passed the tutoring tests, and knows it by name: see `core/serving_plan.py`. Without such a card the start script stops. To work on the rest, set `BASE_MODEL` in `.env` to a small model: the tutor stays off, and everything else runs.

To work on the API alone, stop the app and run:

```bash
API_RELOAD=true python -m api.server
```

It reads the same `.env`. The API's own description is then at http://localhost:39150/docs.

**The chat page must talk to the API and never to Ollama.** The API answers as an Ollama server would, and checks every message and every answer on the way. A connection straight to Ollama, on port 11434, skips the safety checks.

## Where things are

| Folder | What it holds |
|---|---|
| `api/` | The server, its routes, and the dashboards in `api/static/dashboard/` |
| `api/routes/ollama_proxy/` | What the chat page talks to |
| `safety/` | The checks of every message, the harm reports and the alerts |
| `core/` | Accounts, profiles, sessions, the tutor's rules |
| `database/migrations/` | Changes to the database, run at the start |
| `storage/`, `utils/` | Database access, encryption, email, shared state |
| `scripts/` | Setup, backup, checks |
| `frontend/open-webui/` | How the chat page starts without the home server. The page itself is the official Open WebUI image |
| `docker/`, `enterprise/` | The home server, the school version, Kubernetes |

[Architecture](../architecture/ARCHITECTURE.md) describes how they work together, [Request Flow and Safety](../architecture/REQUEST_FLOW_AND_SAFETY.md) what happens to a message, and [API Examples](../architecture/API_EXAMPLES.md) how to call the API.

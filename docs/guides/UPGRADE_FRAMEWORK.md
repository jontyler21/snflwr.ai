---
title: Guarded Upgrade Framework
last_updated: 2026-12-25
---

# Guarded Upgrade Framework

Externally-maintained components (Open WebUI, Ollama, and the tutor model
backbone) are upgraded through a **guarded** protocol: pull → snapshot →
swap → **smoke test** → keep if green, **auto-roll-back** if not. A component
upgrade can never leave the kids' app in a broken state.

```
./deploy.sh --upgrade <owui|ollama|model> [target] [--dry-run]
```

`--upgrade-owui [target]` is kept as a back-compat alias for `--upgrade owui`.

## Components

| Component | What "target" is | Default target | Smoke test |
|---|---|---|---|
| `owui` | Open WebUI image tag | latest stable release | container healthy, web UI 200, proxy auth returns models + rejects anonymous, snflwr.ai can sign in (without that it could not delete chats or close a login) |
| `ollama` | Ollama image tag | latest stable release | `ollama --version`, the `snflwr.ai` model loads + generates on GPU, proxy round-trip |
| `model` | base model tag (e.g. `gemma4:e4b`) | **required — no default** | rebuilds the `snflwr.ai` wrapper, then runs the tutoring + safety **canary** through the real proxy |

Pinned versions live in `.env.home` as `OWU_IMAGE_TAG`, `OLLAMA_IMAGE_TAG`, and
`BASE_MODEL`; the upgrader bumps them and rolls them back on failure.

A release of snflwr.ai can bring a newer Open WebUI. `./deploy.sh` then updates an older
one through this upgrade by itself. A newer version that you chose yourself stays.

## Examples

```bash
./deploy.sh --upgrade owui                 # Open WebUI → latest stable, guarded
./deploy.sh --upgrade ollama 0.30.10       # Ollama → a specific tag
./deploy.sh --upgrade model gemma4:e4b     # rebuild the tutor wrapper on a base
./deploy.sh --upgrade owui --dry-run       # show target, change nothing
```

## How rollback works

- **owui** — restores the previous image tag **and** the pre-upgrade `webui.db`
  snapshot (a newer Open WebUI runs Alembic migrations an older image can't
  read, so the DB must be rolled back too). The snapshot is encrypted like the
  database itself, stays beside it in the volume, and is deleted when the upgrade or the
  way back has worked. If the way back fails, the script keeps it and says where it is.
- **ollama** — restores the previous image tag; models persist in the volume.
- **model** — restores the previous `snflwr.ai` wrapper from a byte-exact
  snapshot tag (`snflwr.ai:preupgrade-bak`, made with `ollama cp`).

## Going back to an older Open WebUI

A newer Open WebUI changes its database when it first starts, and an older one can't
read the result. The newer version can change it back, and **all chats stay**, also
those written since the update. Do that from the release in use, **before** you check
out an older release of snflwr.ai. The version at the end is the one that the older
release uses. From 1.4.0 to 1.5.1 it is `v0.11.3`, and for another release this shows it:

```bash
git show v1.5.1:docker/compose/docker-compose.yml | grep open-webui:v
```

- **Home** (`deploy.sh`): `./deploy.sh --upgrade owui v0.11.3`. It tests the older
  version, and keeps the newer one if something is wrong.
- **School**: `scripts/chat_page_back.sh compose v0.11.3`
- **Kubernetes**: `scripts/chat_page_back.sh k8s v0.11.3`
- **Simple start** (`start_snflwr.sh`, `start_snflwr.ps1`, `START_SNFLWR.bat`): stop
  snflwr.ai, then run this line in its folder. `d4c1a8e37b62` is the name of the
  database's shape in v0.11.3.

  ```bash
  docker compose --env-file .env -f frontend/open-webui/docker-compose.yaml run --rm --no-deps -e ENABLE_DB_MIGRATIONS=false open-webui sh -c "cd /app/backend/open_webui && python -m alembic -c alembic.ini downgrade d4c1a8e37b62"
  ```

Then check out the older release and start it. Afterwards, administrators sign in to the
admin page once, because releases with Open WebUI v0.11.3 need that before they can add
children.

If the older release was started without this, its chat page doesn't come up or doesn't
work fully. No chat is lost: check out the newer release again and run the command.

## What the smoke tests do *not* cover

The smoke tests verify **function**, not the full safety evaluation. The proxy's
admin/student split is fail-closed (a lost user-role header degrades everyone to
student = more filtering, never less), so an upgrade can't silently weaken
safety. For a **major** version jump — especially a `model` backbone change —
also run the full quality + safety gate before production:

```bash
python -m evals.tutoring.run_eval --model snflwr.ai --base-url http://<ollama>:11434
```

## Scripts

| Script | Role |
|---|---|
| `scripts/guarded_upgrade.sh` | the framework — shared core + the three components |
| `scripts/owui_upgrade.sh` | thin back-compat shim → `guarded_upgrade.sh owui` |
| `scripts/chat_page_back.sh` | gets the chat database of a school or a cluster ready for an older Open WebUI |
| `scripts/check_chat_page_access.py` | part of the `owui` smoke test — can snflwr.ai sign in to the chat page? |
| `scripts/gh_latest_release.py` | resolves the latest stable GitHub release tag for a repo |
| `scripts/model_canary.py` | the `model` smoke test — tutoring + safety prompts through the proxy |
| `scripts/owui_connect.py` | seeds the proxy bearer credential into `webui.db` (run by deploy.sh + the owui upgrade) |

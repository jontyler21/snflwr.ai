# Live External-Service Staging Verification Runbook

Run this one-time sign-off checklist against a staging deployment before cutting over production traffic. It complements the automated CI suite (unit tests, headless Playwright UI E2E, and PostgreSQL + Redis integration tests) by validating live external services and GPU hardware under real load.

---

## 1. Automated Staging Verification CLI

Run [`scripts/staging_verify.py`](../../scripts/staging_verify.py) from a host that can reach your staging API, SMTP relay, Lemon Squeezy license server, and Ollama instance:

```bash
python scripts/staging_verify.py \
  --api-url https://staging.snflwr.example \
  --smtp-check --smtp-to ops@snflwr.example \
  --license-url https://license.snflwr.example \
  --webhook-secret "$LS_WEBHOOK_SECRET" \
  --ollama-url http://127.0.0.1:11434 \
  --model snflwr.ai-31b \
  --ollama-concurrency 4
```

Use `--json` for machine-readable output in CI/CD release gates (`exit 0` = all enabled checks passed; `exit 1` = one or more checks failed).

---

## 2. Manual & Operational Sign-Off Checklist

### A. API, Dashboards & Strict Offline CSP
- [ ] `scripts/staging_verify.py --api-url <URL>` reports `PASS` for `/`, `/health/live`, `/api/system/setup-status`, `csp:/dashboard`, and `csp:/admin`.
- [ ] Open `/dashboard` and `/admin` in a clean browser profile with DevTools Network tab open: confirm zero requests to external CDNs/fonts and zero CSP violations.
- [ ] Run `docker exec snflwr-api python scripts/postdeploy_smoke.py` inside the running API container to certify the live safety model, tutor prompt fingerprint, and reveal-confirm path.

### B. Real SMTP Delivery & Action Links
- [ ] Verify canonical `SMTP_ENABLED=true`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`, and `APP_BASE_URL` are set.
- [ ] Confirm the `--smtp-to` test alert arrived in the primary inbox (not spam), SPF/DKIM/DMARC pass, and links resolve to the staging `APP_BASE_URL`.
- [ ] Trigger a test COPPA consent request and password reset email; open each emailed link and confirm the styled strict-CSP HTML landing pages (`/api/parental-consent/verify`, `/reset-password`, `/verify-email`) complete cleanly.

### C. Billing & Lemon Squeezy Webhooks (if enabled)
- [ ] `license:webhook_rejects_invalid_sig` passes (HTTP 401/403 on forged `X-Signature`).
- [ ] `license:webhook_accepts_valid_sig` passes with the real `LS_WEBHOOK_SECRET`.
- [ ] Send a Lemon Squeezy test-mode webhook from the Lemon Squeezy dashboard to `https://<license-server>/webhooks/mor` and confirm `/api/billing/status` reflects the updated subscription state in the Admin SPA Billing tab.

### D. GPU Ollama & Concurrent Admission Load
- [ ] `ollama:certified_model_present` confirms `snflwr.ai-31b` (or your sealed certified tutor model) is installed.
- [ ] `ollama:concurrent_load` passes with zero HTTP 500s at `--ollama-concurrency 4` (or higher for school deployments).
- [ ] Run the latency & safety bar against the live proxy:
  ```bash
  python scripts/latency_bar.py --help
  ```
- [ ] Confirm under contention exceeding `INFERENCE_SLOTS` that excess turns return the graceful busy message rather than queueing into timeouts or 500s.

### E. PostgreSQL + Redis Backup & Failover Sanity
- [ ] Run a manual backup and restore drill (`scripts/backup_database.py`) against staging PostgreSQL.
- [ ] Restart Redis and confirm the API reconnects cleanly without dropping active parent/admin sessions or returning 500s.

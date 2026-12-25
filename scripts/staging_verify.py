"""Live external-service staging verification CLI for snflwr.ai.

Runs automated pre-production checks against a deployed staging instance:

1. **API health & strict offline CSP** (always enabled):
   Verifies ``/``, ``/health/live``, ``/api/system/setup-status``, and strict
   offline CSP / security headers on ``/dashboard`` and ``/admin``.
2. **SMTP handshake & optional live alert email** (``--smtp-check``, ``--smtp-to``):
   Validates canonical ``SMTP_*`` env vars, tests TLS + auth login against the
   configured SMTP server, and optionally sends a live staging test alert.
3. **Lemon Squeezy license-server & webhook signature gate** (``--license-url``):
   Verifies ``POST /webhooks/mor`` rejects invalid ``X-Signature`` headers and
   (when ``--webhook-secret`` is provided) accepts a validly HMAC-SHA256 signed
   benign ``staging_ping`` payload without mutating subscriptions.
4. **Ollama GPU / concurrent admission load** (``--ollama-url``, ``--ollama-concurrency``):
   Confirms the certified tutor model is present in ``/api/tags`` and runs ``N``
   concurrent probes reporting p50/p95 latency and zero HTTP 500 responses.

Usage::

    python scripts/staging_verify.py --api-url https://staging.snflwr.example
    python scripts/staging_verify.py --api-url https://staging.snflwr.example \\
        --smtp-check --smtp-to ops@snflwr.example \\
        --license-url https://license.snflwr.example \\
        --ollama-url http://127.0.0.1:11434 --ollama-concurrency 4
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import hmac
import json
import os
import smtplib
import ssl
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@dataclass
class CheckResult:
    """Outcome of a single staging verification check."""

    name: str
    passed: bool
    detail: str
    duration_ms: float = 0.0
    extra: Optional[Dict[str, Any]] = None


def check_api_and_security_headers(
    api_url: str, *, client: Optional[httpx.Client] = None
) -> List[CheckResult]:
    """Verify core API health routes and strict offline CSP on both dashboards."""
    base = api_url.rstrip("/")
    results: List[CheckResult] = []
    own_client = client is None
    http = client or httpx.Client(timeout=10.0, follow_redirects=True)
    try:
        for path in ("/", "/health/live", "/api/system/setup-status"):
            t0 = time.perf_counter()
            try:
                resp = http.get(f"{base}{path}")
                ms = round((time.perf_counter() - t0) * 1000, 1)
                ok = resp.status_code == 200
                results.append(
                    CheckResult(
                        name=f"api:{path}",
                        passed=ok,
                        detail=f"HTTP {resp.status_code}",
                        duration_ms=ms,
                    )
                )
            except Exception as exc:  # pylint: disable=broad-exception-caught
                ms = round((time.perf_counter() - t0) * 1000, 1)
                results.append(
                    CheckResult(
                        name=f"api:{path}",
                        passed=False,
                        detail=f"Request failed: {exc}",
                        duration_ms=ms,
                    )
                )

        for ui_path in ("/dashboard", "/admin"):
            t0 = time.perf_counter()
            try:
                resp = http.get(f"{base}{ui_path}")
                ms = round((time.perf_counter() - t0) * 1000, 1)
                csp = resp.headers.get("content-security-policy", "")
                nosniff = resp.headers.get("x-content-type-options", "").lower()
                bad_reasons: List[str] = []
                if resp.status_code != 200:
                    bad_reasons.append(f"HTTP {resp.status_code}")
                if not csp:
                    bad_reasons.append("missing Content-Security-Policy")
                from urllib.parse import urlparse

                _forbidden_hosts = {"fonts.googleapis.com", "fonts.gstatic.com"}
                _csp_hosts = {
                    (urlparse(tok).hostname or tok.rstrip(";")).lower()
                    for tok in csp.split()
                }
                if _csp_hosts & _forbidden_hosts:
                    bad_reasons.append("external Google Fonts in CSP")
                if "'unsafe-inline'" in csp:
                    bad_reasons.append("'unsafe-inline' in CSP")
                if nosniff != "nosniff":
                    bad_reasons.append("missing X-Content-Type-Options: nosniff")
                results.append(
                    CheckResult(
                        name=f"csp:{ui_path}",
                        passed=not bad_reasons,
                        detail=(
                            "strict offline CSP OK"
                            if not bad_reasons
                            else "; ".join(bad_reasons)
                        ),
                        duration_ms=ms,
                    )
                )
            except Exception as exc:  # pylint: disable=broad-exception-caught
                ms = round((time.perf_counter() - t0) * 1000, 1)
                results.append(
                    CheckResult(
                        name=f"csp:{ui_path}",
                        passed=False,
                        detail=f"Request failed: {exc}",
                        duration_ms=ms,
                    )
                )
    finally:
        if own_client:
            http.close()
    return results


def check_safety_classifier_health(
    api_url: str, *, client: Optional[httpx.Client] = None
) -> CheckResult:
    """Verify ``/health`` reports the semantic safety classifier as available."""
    base = api_url.rstrip("/")
    own_client = client is None
    http = client or httpx.Client(timeout=10.0, follow_redirects=True)
    t0 = time.perf_counter()
    try:
        resp = http.get(f"{base}/health")
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if resp.status_code != 200:
            return CheckResult(
                name="safety:classifier",
                passed=False,
                detail=f"/health returned HTTP {resp.status_code}",
                duration_ms=ms,
            )
        data = resp.json()
        state = data.get("safety_classifier", "unknown")
        ok = state == "available"
        return CheckResult(
            name="safety:classifier",
            passed=ok,
            detail=f"safety_classifier={state}",
            duration_ms=ms,
            extra={"safety_classifier": state},
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return CheckResult(
            name="safety:classifier",
            passed=False,
            detail=f"Request failed: {exc}",
            duration_ms=ms,
        )
    finally:
        if own_client:
            http.close()


def check_coppa_compliance_env() -> CheckResult:
    """Verify COPPA/operator notification env vars (PRIVACY_POLICY_URL, ADMIN_EMAIL)."""
    t0 = time.perf_counter()
    privacy_url = os.getenv("PRIVACY_POLICY_URL", "").strip()
    admin_email = os.getenv("ADMIN_EMAIL", "").strip()
    issues: List[str] = []
    if not privacy_url or not privacy_url.startswith(("https://", "http://")):
        issues.append(
            "PRIVACY_POLICY_URL missing or not http(s):// (COPPA 312.4(c)(1)(iv))"
        )
    if not admin_email or "@" not in admin_email:
        issues.append("ADMIN_EMAIL missing or invalid")
    return CheckResult(
        name="compliance:coppa_env",
        passed=not issues,
        detail=(
            f"PRIVACY_POLICY_URL and ADMIN_EMAIL configured ({privacy_url})"
            if not issues
            else "; ".join(issues)
        ),
        duration_ms=round((time.perf_counter() - t0) * 1000, 1),
    )


def check_smtp_delivery(
    *,
    recipient: Optional[str] = None,
    smtp_factory: Any = smtplib.SMTP,
) -> CheckResult:
    """Validate SMTP configuration, TLS/auth handshake, and optional test email."""
    t0 = time.perf_counter()
    enabled = os.getenv("SMTP_ENABLED", "false").lower() == "true"
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "587"))
    user = (os.getenv("SMTP_USERNAME") or os.getenv("SMTP_USER") or "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    use_tls = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

    if not enabled or not host:
        return CheckResult(
            name="smtp:handshake",
            passed=False,
            detail="SMTP_ENABLED=true and SMTP_HOST are required for --smtp-check",
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        )

    try:
        with smtp_factory(host, port, timeout=15) as server:
            server.ehlo()
            if use_tls:
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
            if user and password:
                server.login(user, password)
            server.noop()

        detail = f"SMTP TLS/auth handshake succeeded ({host}:{port})"
        if recipient:
            from utils.email_alerts import EmailAlertService

            svc = EmailAlertService()
            sent = svc.send_safety_alert(
                parent_email=recipient,
                child_name="Staging Verification",
                severity="minor",
                category="staging_check",
                message="Automated staging SMTP delivery verification from snflwr.ai.",
            )
            if not sent:
                return CheckResult(
                    name="smtp:delivery",
                    passed=False,
                    detail="SMTP handshake succeeded, but test email send returned False",
                    duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                )
            detail += f"; live test alert dispatched to {recipient}"

        return CheckResult(
            name="smtp:delivery" if recipient else "smtp:handshake",
            passed=True,
            detail=detail,
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        return CheckResult(
            name="smtp:delivery" if recipient else "smtp:handshake",
            passed=False,
            detail=f"SMTP verification failed: {exc}",
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        )


def check_license_server_webhook(
    license_url: str,
    *,
    webhook_secret: Optional[str] = None,
    client: Optional[httpx.Client] = None,
) -> List[CheckResult]:
    """Verify Lemon Squeezy license-server webhook signature enforcement."""
    base = license_url.rstrip("/")
    results: List[CheckResult] = []
    own_client = client is None
    http = client or httpx.Client(timeout=10.0)
    try:
        payload = json.dumps(
            {
                "meta": {"event_name": "staging_ping", "custom_data": {}},
                "data": {"id": "staging-probe", "attributes": {}},
            }
        ).encode("utf-8")

        # 1. Invalid signature MUST be rejected (never 200).
        t0 = time.perf_counter()
        try:
            resp = http.post(
                f"{base}/webhooks/mor",
                content=payload,
                headers={
                    "Content-Type": "application/json",
                    "X-Signature": "0" * 64,
                },
            )
            ms = round((time.perf_counter() - t0) * 1000, 1)
            rejected = resp.status_code in (400, 401, 403)
            results.append(
                CheckResult(
                    name="license:webhook_rejects_invalid_sig",
                    passed=rejected,
                    detail=f"HTTP {resp.status_code}",
                    duration_ms=ms,
                )
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            results.append(
                CheckResult(
                    name="license:webhook_rejects_invalid_sig",
                    passed=False,
                    detail=f"Request failed: {exc}",
                    duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                )
            )

        # 2. Valid HMAC-SHA256 signature on benign event should pass verification.
        if webhook_secret:
            sig = hmac.new(
                webhook_secret.encode("utf-8"), payload, hashlib.sha256
            ).hexdigest()
            t0 = time.perf_counter()
            try:
                resp = http.post(
                    f"{base}/webhooks/mor",
                    content=payload,
                    headers={
                        "Content-Type": "application/json",
                        "X-Signature": sig,
                    },
                )
                ms = round((time.perf_counter() - t0) * 1000, 1)
                accepted = 200 <= resp.status_code < 300
                results.append(
                    CheckResult(
                        name="license:webhook_accepts_valid_sig",
                        passed=accepted,
                        detail=f"HTTP {resp.status_code}",
                        duration_ms=ms,
                    )
                )
            except Exception as exc:  # pylint: disable=broad-exception-caught
                results.append(
                    CheckResult(
                        name="license:webhook_accepts_valid_sig",
                        passed=False,
                        detail=f"Request failed: {exc}",
                        duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                    )
                )
    finally:
        if own_client:
            http.close()
    return results


def check_ollama_concurrent_load(
    ollama_url: str,
    *,
    model: str = "snflwr.ai-31b",
    concurrency: int = 4,
    client_factory: Any = None,
) -> List[CheckResult]:
    """Check certified model presence and run concurrent Ollama generation probes."""
    base = ollama_url.rstrip("/")
    results: List[CheckResult] = []

    def _new_client() -> httpx.Client:
        if client_factory is not None:
            return client_factory()
        return httpx.Client(timeout=60.0)

    # 1. Confirm certified model is installed.
    t0 = time.perf_counter()
    try:
        with _new_client() as http:
            resp = http.get(f"{base}/api/tags")
        ms = round((time.perf_counter() - t0) * 1000, 1)
        models = [m.get("name", "") for m in resp.json().get("models", [])]
        found = any(m == model or m.startswith(f"{model}:") for m in models)
        results.append(
            CheckResult(
                name="ollama:certified_model_present",
                passed=(resp.status_code == 200 and found),
                detail=(
                    f"found {model!r}"
                    if found
                    else f"model {model!r} not in installed tags: {models}"
                ),
                duration_ms=ms,
            )
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        results.append(
            CheckResult(
                name="ollama:certified_model_present",
                passed=False,
                detail=f"Could not query {base}/api/tags: {exc}",
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )
        )
        return results

    # 2. Fire N concurrent short generation probes.
    def _probe(idx: int) -> tuple[int, float, Optional[str]]:
        start = time.perf_counter()
        try:
            with _new_client() as http:
                r = http.post(
                    f"{base}/api/chat",
                    json={
                        "model": model,
                        "stream": False,
                        "think": False,
                        "options": {"num_predict": 16, "temperature": 0},
                        "messages": [
                            {
                                "role": "user",
                                "content": f"Staging probe #{idx}: reply with OK.",
                            }
                        ],
                    },
                )
            return r.status_code, round((time.perf_counter() - start) * 1000, 1), None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return 0, round((time.perf_counter() - start) * 1000, 1), str(exc)

    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        outcomes = list(pool.map(_probe, range(1, max(1, concurrency) + 1)))
    total_ms = round((time.perf_counter() - t0) * 1000, 1)

    latencies = [lat for _, lat, _ in outcomes]
    errors = [
        f"status={code} err={err}"
        for code, _, err in outcomes
        if err is not None or code >= 500 or code == 0
    ]
    p50 = round(statistics.median(latencies), 1) if latencies else 0.0
    p95 = (
        round(sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)], 1)
        if latencies
        else 0.0
    )
    results.append(
        CheckResult(
            name="ollama:concurrent_load",
            passed=not errors,
            detail=(
                f"{concurrency} concurrent turns OK (p50={p50}ms, p95={p95}ms)"
                if not errors
                else f"{len(errors)}/{concurrency} failed: {'; '.join(errors[:3])}"
            ),
            duration_ms=total_ms,
            extra={"concurrency": concurrency, "p50_ms": p50, "p95_ms": p95},
        )
    )
    return results


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for staging verification."""
    parser = argparse.ArgumentParser(
        description="Run live staging verification checks for snflwr.ai"
    )
    parser.add_argument(
        "--api-url",
        default=os.getenv("API_URL", "http://127.0.0.1:8000"),
        help="Base URL of the staging snflwr.ai API",
    )
    parser.add_argument(
        "--smtp-check",
        action="store_true",
        help="Verify SMTP TLS/auth handshake using SMTP_* environment variables",
    )
    parser.add_argument(
        "--smtp-to",
        default=None,
        help="Optional recipient email to dispatch a live staging safety alert",
    )
    parser.add_argument(
        "--license-url",
        default=os.getenv("LICENSE_SERVER_URL", "").strip() or None,
        help="Optional Lemon Squeezy license-server URL for webhook signature checks",
    )
    parser.add_argument(
        "--webhook-secret",
        default=os.getenv("LS_WEBHOOK_SECRET", "").strip() or None,
        help="Optional Lemon Squeezy webhook secret to test valid HMAC-SHA256 delivery",
    )
    parser.add_argument(
        "--ollama-url",
        default=None,
        help="Optional Ollama base URL for certified model & concurrent load checks",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("OLLAMA_DEFAULT_MODEL", "snflwr.ai-31b"),
        help="Certified tutor model tag to verify on Ollama (default: snflwr.ai-31b)",
    )
    parser.add_argument(
        "--ollama-concurrency",
        type=int,
        default=4,
        help="Concurrent probes to run against Ollama (default: 4)",
    )
    parser.add_argument(
        "--require-classifier",
        action="store_true",
        help="Verify /health reports safety_classifier=available (IBM Granite Guardian)",
    )
    parser.add_argument(
        "--coppa-env-check",
        action="store_true",
        help="Verify PRIVACY_POLICY_URL and ADMIN_EMAIL are configured for production",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit machine-readable JSON summary",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Run requested staging checks and return 0 on pass or 1 on failure."""
    args = build_parser().parse_args(argv)
    results: List[CheckResult] = []

    results.extend(check_api_and_security_headers(args.api_url))

    if args.require_classifier:
        results.append(check_safety_classifier_health(args.api_url))

    if args.coppa_env_check:
        results.append(check_coppa_compliance_env())

    if args.smtp_check or args.smtp_to:
        results.append(check_smtp_delivery(recipient=args.smtp_to))

    if args.license_url:
        results.extend(
            check_license_server_webhook(
                args.license_url, webhook_secret=args.webhook_secret
            )
        )

    if args.ollama_url:
        results.extend(
            check_ollama_concurrent_load(
                args.ollama_url,
                model=args.model,
                concurrency=args.ollama_concurrency,
            )
        )

    all_passed = all(r.passed for r in results)
    if args.json_output:
        print(
            json.dumps(
                {
                    "passed": all_passed,
                    "checks": [asdict(r) for r in results],
                },
                indent=2,
            )
        )
    else:
        for r in results:
            tag = "PASS" if r.passed else "FAIL"
            print(f"[{tag}] {r.name:<38} ({r.duration_ms:>6.1f} ms)  {r.detail}")
        passed_n = sum(1 for r in results if r.passed)
        print(f"\nStaging verification: {passed_n}/{len(results)} checks passed.")

    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

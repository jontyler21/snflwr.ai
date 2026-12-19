"""Per-turn stage timing and metadata-only observability tracing.

Extracted from ``api/routes/ollama_proxy/chat.py`` so stage attribution can be
unit-tested independently and reused across chat routes without 130+ lines of
nested closures inside a route handler.
"""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from typing import Any, Callable, Dict, Optional


def usage_from(payload: Any) -> Optional[Dict[str, int]]:
    """Extract input/output token counts from an Ollama response payload."""
    if not isinstance(payload, dict):
        return None
    pin = payload.get("prompt_eval_count")
    out = payload.get("eval_count")
    if pin is None and out is None:
        return None
    return {"input": pin or 0, "output": out or 0}


class TurnTracer:
    """Tracks per-stage wall-clock timing and metadata-only trace fields.

    Never stores or logs message content (COPPA/FERPA hygiene). All timing
    writes are fail-safe so observability errors never break a child's turn.
    """

    def __init__(
        self,
        *,
        model: str,
        age_band: str,
        profile_hash: str,
    ) -> None:
        self._t0 = time.perf_counter()
        self.data: Dict[str, Any] = {
            "model": model,
            "age_band": age_band,
            "profile_hash": profile_hash,
            "blocked": True,
            "safety": {},
            "latency_ms": {},
            "tokens": None,
        }

    @contextmanager
    def stage(self, name: str):
        """Time one stage additively into ``latency_ms[name]`` and ``<name>_n``.

        Additive rather than last-writer-wins: stages like ``guard_out`` or
        ``regen`` can run multiple times in one turn, and summing preserves
        the real total latency cost.
        """
        start = time.perf_counter()
        try:
            yield
        finally:
            lat = self.data["latency_ms"]
            ms = (time.perf_counter() - start) * 1000
            lat[name] = round(lat.get(name, 0.0) + ms, 2)
            lat[f"{name}_n"] = lat.get(f"{name}_n", 0) + 1

    def add_ms(self, name: str, seconds: float) -> None:
        """Accumulate raw seconds into a latency key without incrementing ``_n``."""
        lat = self.data["latency_ms"]
        lat[name] = round(lat.get(name, 0.0) + seconds * 1000, 2)

    async def timed_stream(self, agen):
        """Time only awaits on an async stream generator, excluding loop-body work."""
        it = agen.__aiter__()
        first = True
        chunks = 0
        while True:
            start = time.perf_counter()
            try:
                chunk = await it.__anext__()
            except StopAsyncIteration:
                self.add_ms("tutor", time.perf_counter() - start)
                break
            elapsed = time.perf_counter() - start
            self.add_ms("tutor", elapsed)
            if first:
                self.data["latency_ms"]["tutor_ttfb"] = round(
                    (time.perf_counter() - self._t0) * 1000, 2
                )
                first = False
            chunks += 1
            self.data["latency_ms"]["tutor_chunks"] = chunks
            yield chunk

    def timed_call(self, name: str, fn: Optional[Callable]):
        """Wrap a 1-arg async closure so its wall time lands in ``name``.

        Returns ``None`` when ``fn`` is ``None`` so disabled stages stay disabled.
        """
        if fn is None:
            return None

        async def _wrapped(arg):
            with self.stage(name):
                return await fn(arg)

        return _wrapped

    def emit(
        self,
        log: logging.Logger,
        trace_fn: Callable[..., Any],
    ) -> None:
        """Finalize total latency, log structured stage timing, and emit trace."""
        self.data["latency_ms"]["total"] = round(
            (time.perf_counter() - self._t0) * 1000, 2
        )
        lat = self.data["latency_ms"]
        try:
            log.info(
                "turn timing total=%sms topic_gate=%s guid_gate=%s "
                "guard_in=%s guard_out=%s tutor=%s tutor_ttfb=%s "
                "enforce=%s confirm=%s regen=%s adjudicate=%s "
                "disclosure_wait=%s chunks=%s counts=%s",
                lat.get("total"),
                lat.get("topic_gate"),
                lat.get("guid_gate"),
                lat.get("guard_in"),
                lat.get("guard_out"),
                lat.get("tutor"),
                lat.get("tutor_ttfb"),
                lat.get("enforce"),
                lat.get("confirm"),
                lat.get("regen"),
                lat.get("adjudicate"),
                lat.get("disclosure_wait"),
                lat.get("tutor_chunks"),
                {k: v for k, v in lat.items() if k.endswith("_n")},
            )
        except Exception:  # timing must never break a child's turn
            pass
        try:
            trace_fn(**self.data)
        except Exception:  # belt-and-suspenders; wrapper is already fail-safe
            pass

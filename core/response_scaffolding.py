"""Remove internal scaffolding the model narrates into its own reply.

The tutor system prompt tells the model that ``Each student message begins with
a hint like "[Student age range: 5-7]"`` and that it should *infer* the age when
no hint is present. Nothing in ``api/`` or ``core/`` ever prepends that hint, so
the model takes the second branch on every turn -- and then narrates the
inference back, opening its answer with ``[Student age range: 14-18]`` or, more
plainly, ``[Student age range: inferred 8-10]``.

Measured on sealed set 10 (2026-09-13): **26 of 49 served replies (53.1%)** began
with the tag. It reached the child because nothing strips it -- the OpenWebUI
filter defines an ``inlet`` and no ``outlet``, and the proxy serves upstream
``content`` verbatim.

The Modelfile now tells the model not to emit the tag, which is the real fix.
This module is the deterministic backstop, because a prompt instruction is a
probability and a child seeing internal scaffolding is a certainty when it
misses.

Only a *leading* tag is removed: mid-answer text that happens to match is left
alone, since the defect is specifically the model prefacing its reply.
"""

from __future__ import annotations

import re

# The hint the system prompt describes, as the model echoes it back. Tolerates
# the "inferred 8-10" form and any surrounding blank lines.
AGE_SCAFFOLD_PREFIX = re.compile(r"\A\s*\[Student age range:[^\]]*\]\s*")

# Gemma 4 terminates its internal reasoning channel with `<channel|>`. Even
# when `think: false` is sent, Ollama's parser can miss an unprefixed thinking
# block and pass `<scratchpad...><channel|>actual answer` straight through in
# `message.content`.
GEMMA_CHANNEL_CLOSE = "<channel|>"

# Inline `<think>...</think>` blocks emitted by reasoning models.
_THINK_BLOCK_PREFIX = re.compile(
    r"\A\s*<think>.*?</think>\s*", re.IGNORECASE | re.DOTALL
)

# Unclosed leading reasoning markers used by the streaming holdback gate so we
# keep buffering until the closing token arrives rather than flushing thoughts.
_UNCLOSED_REASONING_OPENERS = ("<|thought>", "<|channel>", "<think>")


def has_unclosed_reasoning_prefix(text: str) -> bool:
    """True when ``text`` opens an inline reasoning block whose closer has not
    arrived yet (used by the streaming holdback gate and final output guard)."""
    if not text:
        return False
    lead = text.lstrip()
    lower = lead.lower()
    if lower.startswith("<think>") and "</think>" not in lower:
        return True
    if (lead.startswith("<|thought>") or lead.startswith("<|channel>")) and (
        GEMMA_CHANNEL_CLOSE not in lead
    ):
        return True
    return False


def think_setting_for(model: str) -> bool | str:
    """Return the Ollama ``think`` parameter appropriate for ``model``.

    Gemma 4 supports ``think=False`` cleanly. Meta Muse Glimmer 1.5 enforces
    a minimum reasoning effort of ``"low"`` and rejects disabling reasoning.
    """
    low = (model or "").lower()
    if "muse-glimmer" in low or "muse_glimmer" in low:
        return "low"
    return False


def leading_scaffolding_len(text: str) -> int:
    """Number of leading characters that are internal scaffolding/reasoning, or 0."""
    if not text:
        return 0
    pos = 0

    # 1. Gemma 4 `<channel|>` reasoning-channel terminator: everything up through
    #    the last `<channel|>` (and trailing whitespace) is internal scratchpad.
    ch_idx = text.rfind(GEMMA_CHANNEL_CLOSE)
    if ch_idx != -1:
        pos = ch_idx + len(GEMMA_CHANNEL_CLOSE)
        while pos < len(text) and text[pos].isspace():
            pos += 1

    # 2. Leading `<think>...</think>` blocks (zero or more).
    while pos < len(text):
        m_think = _THINK_BLOCK_PREFIX.match(text[pos:])
        if not m_think:
            break
        pos += m_think.end()

    # 3. Leading `[Student age range: ...]` tag (may appear alone or right after
    #    a stripped reasoning block).
    if pos < len(text):
        m_age = AGE_SCAFFOLD_PREFIX.match(text[pos:])
        if m_age:
            pos += m_age.end()

    return pos


def strip_scaffolding(text: str) -> str:
    """Return ``text`` without leading reasoning channels or age-range tags.

    Never raises and never returns ``None``: a non-string, or a reply that is
    *only* scaffolding, passes through unchanged rather than becoming empty --
    an empty bubble is a worse failure than visible scaffolding.
    """
    if not isinstance(text, str):
        return text
    cut = leading_scaffolding_len(text)
    if not cut:
        return text
    remainder = text[cut:]
    return remainder if remainder.strip() else text

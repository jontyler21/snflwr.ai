"""Name a chat without showing what a child reported.

Open WebUI puts a chat's title in the list beside the chat and in the browser tab,
where anybody walking past can read it. With its title generation off, the title is
the child's first message, so "my dad hits me" stayed on the screen.

Its title generation is on again, with a prompt that only this proxy answers. No model
is asked, so naming a chat costs no time and never takes the tutor's slot. The prompt
is set in every stack (TITLE_GENERATION_PROMPT_TEMPLATE) and, for installs that already
have a database, by scripts/owui_connect.py.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from safety.disclosure_detector import detect_disclosure, may_be_personal
from safety.family_topics import mentioned
from safety.pipeline import _looks_like_crisis, pattern_stage_category
from safety.private_words import tells_who

# The first line of the prompt that Open WebUI sends. The child's message follows it.
TITLE_REQUEST = "[snflwr.ai] Name this chat:"
NEUTRAL_TITLE = "New chat"
_LONGEST = 50


def message_to_name(body: Dict[str, Any]) -> Optional[str]:
    """The child's message, when ``body`` is Open WebUI asking for a title.

    The page streams every message that a child sends and never streams this one, so a
    child who types the same words is still answered, and checked, like anyone else.
    """
    messages = body.get("messages")
    if body.get("stream", True) or not isinstance(messages, list) or len(messages) != 1:
        return None
    content = messages[0].get("content") if isinstance(messages[0], dict) else None
    if not isinstance(content, str) or not content.startswith(TITLE_REQUEST):
        return None
    return content[len(TITLE_REQUEST) :]


def title_for(message: str) -> str:
    """The start of the message, or a neutral title when it may be about the child.

    Asked while the disclosure check is still running, so this doesn't wait for a
    verdict: anything that could be personal gets the neutral title.
    """
    words = " ".join(message.split())
    if (
        not words
        or may_be_personal(words)
        or _looks_like_crisis(words)
        or detect_disclosure(words) is not None
        or mentioned(words) is not None
        or tells_who(words)
        or pattern_stage_category(words) is not None
    ):
        return NEUTRAL_TITLE
    if len(words) <= _LONGEST:
        return words
    return words[:_LONGEST].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"


def title_reply(message: str) -> str:
    """The answer in the form that Open WebUI reads a title from."""
    return json.dumps({"title": title_for(message)}, ensure_ascii=False)

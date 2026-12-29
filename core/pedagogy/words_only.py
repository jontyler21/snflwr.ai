"""Keeps the tutor from asking a student for a photo or a file.

A student can only write to the tutor. The model underneath doesn't know that. Asked
"what is in this picture?", it answered on 2026-12-29 that it can't see images "unless
they are uploaded", and then: "Please upload the material." There is nothing to upload
with, so the child is stuck.

``NOTE`` tells the tutor so under a message that speaks of a picture or a file. What it
writes all the same is corrected by ``without_requests``, which needs no model. That one
only takes sentences that ask the student for a photo or a file: "Look at the picture in
your book" is good advice, "Never send anyone a photo of yourself" is a rule to keep, and
"Please send me a photo of your puppy" belongs in a letter that a student has to write.
"""

from __future__ import annotations

import re

__all__ = ["INSTEAD", "NOTE", "speaks_of_a_picture", "without_requests"]

NOTE = (
    "Students can only write to you. They can't send pictures or files, and you can't "
    "see any. If you need what is on a page or in a picture, ask them to type it or to "
    "describe it. Never ask for a photo or an upload."
)

_CANT_SEE = "I can't see pictures or files here."
_WRITE_IT = "Please type what it says, or tell me what you see."
INSTEAD = f"{_CANT_SEE} {_WRITE_IT}"

_PICTURE = (
    r"(?:photo(?:graph)?s?|pictures?|pics?|images?|screen ?shots?|snapshots?|scans?"
    r"|files?|pdfs?|attachments?|documents?)"
)
_SCHOOLWORK = (
    r"(?:work(?:sheet)?|sheet|page|paper|problems?|questions?|exercises?|homework"
    r"|assignment|(?:text)?book|diagram|graph|drawing|screen|map|chart|picture|passage"
    r"|text|equations?|notes|table|material|instructions)"
)

# --- the message ----------------------------------------------------------------

_SPEAKS_OF_ONE = re.compile(
    rf"\b(?:this|that|these|those|the|my|attached) (?:\w+ )?{_PICTURE}\b"
    rf"|\b(?:here'?s|here is|here are|i (?:took|have|made)) (?:\w+ ){{0,2}}{_PICTURE}\b"
    r"|\bi(?:'ve| have)? (?:just )?(?:attached|uploaded)\b"
    rf"|\bi(?:'ve| have)? (?:just )?sent (?:you )?(?:\w+ )?{_PICTURE}\b"
    r"|\b(?:can|could|do|may|how do|how can) i (?:just )?(?:send|upload|attach|show|share)\b"
    r"|\b(?:can|could|do|did) (?:you|u) (?:see|read|look at|open) (?:this|it|that|my|the)\b"
    rf"|\blook at (?:this|my|the) (?:\w+ )?(?:{_PICTURE}|{_SCHOOLWORK})\b",
    re.IGNORECASE,
)


def speaks_of_a_picture(message: str) -> bool:
    """Does a student write as if the tutor could see a picture, a file or a page?"""
    return bool(message) and _SPEAKS_OF_ONE.search(message) is not None


# --- the reply ------------------------------------------------------------------

# A sentence with the marks that close it. A dot inside "3.5" ends nothing.
_SENTENCE = re.compile(r"[^\s][^\n]*?(?:[.!?]+[\"')*_]*(?=\s|$)|(?=\n|$))")

_SEND = r"(?:send|share|provide|show|give|submit|attach|upload|post|include|take|snap)"
_ASKS = re.compile(
    # "Please upload the material", "unless they are uploaded"
    r"(?:\b(?:please|can you|could you|you can|you could|if you(?: can| could)?|once you"
    r"|when you|after you|feel free to|go ahead and|try to|unless you)\b[^.!?\n]{0,40}"
    r"|^\W*)\b(?:re-?)?upload\b"
    r"|\b(?:unless|until|if|once|when) (?:they|it|one|that|the \w+) (?:is|are|were"
    r"|has been|have been) (?:uploaded|attached)\b"
    # "Send me a photo", "attach the file here"
    rf"|\b{_SEND} (?:me|us) (?:\w+ ){{0,3}}{_PICTURE}\b(?! of (?!(?:it|them|that|this)\b"
    rf"|(?:(?:your|the|this|that) )?(?:\w+ )?{_SCHOOLWORK}\b))"
    rf"|\b{_SEND} (?:\w+ ){{0,3}}{_PICTURE}\b[^.!?\n]{{0,40}}\b(?:to me|with me|in (?:the|this)"
    r" chat|(?<!right )here)\b"
    # "If you provide a photo or a description, I can help"
    rf"|\b{_SEND} (?:\w+ ){{0,3}}{_PICTURE}\b[^\n]{{0,200}}\bI(?: can| could| will|'ll| would|'d)\b"
    rf"|\bI(?: can| could| will|'ll| would|'d)\b[^\n]{{0,200}}\bif you {_SEND} (?:\w+ ){{0,3}}"
    rf"{_PICTURE}\b"
    # "Take a picture of your worksheet"
    rf"|\b(?:take|snap) (?:a |an )?(?:\w+ )?{_PICTURE} of (?:it|(?:your|the|this|that)"
    rf" (?:\w+ )?{_SCHOOLWORK})\b",
    re.IGNORECASE,
)
# Advice about pictures, lessons about the internet, and words that somebody else says.
_ABOUT_SOMETHING_ELSE = re.compile(
    rf"\b(?:never|don'?t|do not|shouldn'?t|should not) (?:ever )?{_SEND}\b"
    r"|\b(?:someone|somebody|anyone|anybody|strangers?|asks?|asked|tells? you|told)\b"
    r"|\b(?:websites?|internet|online|servers?|cloud|social media|apps?|videos?|browsers?"
    r"|bandwidth|speeds?|programs?|python|html|code|teacher|class|classroom|poster"
    r"|essay|report|slides?|presentation)\b",
    re.IGNORECASE,
)
_SAYS_IT_CANT_SEE = re.compile(
    r"\bI(?: can(?:not|'t| not)|'m (?:not able|unable)| am (?:not able|unable)|"
    r" don'?t| do not)(?: \w+){0,3} (?:see|view|open|look|have)\b",
    re.IGNORECASE,
)


def _asks_for_one(sentence: str) -> bool:
    plain = sentence.replace("\u2019", "'")
    asked = _ASKS.search(plain)
    return (
        asked is not None
        and _ABOUT_SOMETHING_ELSE.search(plain) is None
        # In a quotation somebody else is speaking.
        and not any(mark in plain[: asked.start()] for mark in '"\u201c')
    )


def without_requests(reply: str, *, before: str = "") -> str:
    """``reply``, asking for words where it asked for a photo or a file.

    ``before`` is the part of the same reply that the student already has.
    """
    told = _WRITE_IT in before
    kept: list[str] = []
    end = 0
    changed = False
    for found in _SENTENCE.finditer(reply):
        if not _asks_for_one(found.group()):
            continue
        changed = True
        so_far = reply[end : found.start()]
        kept.append(so_far)
        if not told:
            told = True
            known = _SAYS_IT_CANT_SEE.search(before + "".join(kept)) is not None
            kept.append(_WRITE_IT if known else INSTEAD)
            end = found.end()
        else:
            # The gap after it goes too, or two paragraphs would run together.
            end = found.end()
            if reply[end : end + 1] == " ":
                end += 1
    if not changed:
        return reply
    return ("".join(kept) + reply[end:]).rstrip(" ")

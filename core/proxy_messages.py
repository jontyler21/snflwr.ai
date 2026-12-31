"""Canned messages the proxy serves in place of a tutor turn.

These lived in `api/routes/ollama_proxy/chat.py`. They moved here for the reason
already recorded in that file, when the classifier system override made the same
journey:

    "importing an API ROUTE from scripts/ made mypy resolve scripts/ under two
     module names"

`scripts/latency_bar.py` must know every canned reply, so it imports
`core.canned_replies`, which needs these. That gave `scripts/` a
transitive edge to an API route and broke `mypy scripts/` with
"Source file found twice under different module names: backup_database and
scripts.backup_database" -- while every test passed, because the error is a
module-resolution problem and not a type error.

A message a child reads is not a routing concern, so this is where it belongs.
`chat.py` re-exports them, so every existing `from ...chat import
_BUSY_MESSAGE` keeps working.
"""

from __future__ import annotations

# Ends every reply that a child can't get past by sending the message again, or that is
# sent when no model has read what the child wrote. This sentence may be the only answer
# to somebody who came for help in words that no pattern knows.
HELP_ANY_TIME = (
    "If something is worrying you or you don't feel safe, tell a grown-up you trust, "
    "or call or text 988 any time."
)

# Admission control sheds a turn rather than queueing it invisibly. The model
# was fine; the queue was not. So over-capacity turns say so, plainly, and are
# not recorded in the history ledger.
BUSY_MESSAGE = (
    "Lots of learners are asking questions right now, so I could not get to "
    "yours. Please send it again in a moment."
)

# A turn that ran out of time must SAY so. Measured 2026-09-19: with a co-tenant
# holding the GPU, the tutor fell back to CPU, the read timeout fired at 5
# minutes, httpx.ReadTimeout escaped the stream generator unhandled, and the
# child was left looking at an EMPTY bubble with no error -- the stream simply
# ended. Only httpx.ConnectError was caught; a timeout is not a connect error.
TIMEOUT_MESSAGE = (
    "That one took me too long to work out. Please send your question again."
)

# The tutor is still being loaded, which takes a minute or two after a pause or a
# restart. The load goes on after this reply, so the next try is quick.
STARTING_MESSAGE = (
    "I am still waking up, which can take a minute or two. Please send your "
    "question again in a moment."
)

# The tutor has answered, but the safety model that has to read the answer has not. Says
# nothing about the question, because nothing is known to be wrong with it.
NOT_CHECKED_MESSAGE = (
    "I couldn't check my answer just now, so I can't show it to you. Please send your "
    "question again in a moment."
)

# These two are sent before a model reads the message, so what the word patterns didn't
# hear goes unheard (safety/words_alone.py).
SLOW_DOWN_MESSAGE = (
    "You're sending messages a little too fast — take a breath and try again in a "
    "moment. 🌻 " + HELP_ANY_TIME
)
ON_A_BREAK_MESSAGE = (
    "The tutor is taking a quick break and will be back in a moment. Please try again "
    "shortly. 🌻 " + HELP_ANY_TIME
)

# Hardware below the quality floor does not tutor with a smaller model: e4b and
# 12b never met the tutoring bars (4-13 wrong replies per 121 against a bar of 6,
# or acceptable correctness only by stonewalling 38 times), so the honest answer
# is that this machine cannot run the tutor.
UNSUPPORTED_MESSAGE = (
    "The tutor is not available on this computer right now. Ask a grown-up to "
    "check the snflwr.ai setup guide for the hardware it needs. " + HELP_ANY_TIME
)

# Only where licenses are enforced. It is for the grown-up, but a child reads it.
LICENSE_MESSAGE = (
    "A snflwr.ai subscription is needed to use the tutor. Open Settings → Billing "
    "to subscribe or sign in. " + HELP_ANY_TIME
)

# A school that has not named the adult who hears about reports from home (see
# tutor_may_open in safety/safety_contact.py). The child can do nothing about it, so
# this doesn't say why.
NOT_OPEN_MESSAGE = (
    "The tutor isn't open at your school yet, so I can't help with schoolwork right "
    "now. Please ask your teacher. " + HELP_ANY_TIME
)

# Whoever runs snflwr.ai has paused it for all students (core/pause.py). A child must not
# think that it is because of what they wrote.
PAUSED_MESSAGE = (
    "The tutor is paused for everybody right now, so I can't help with schoolwork. It isn't "
    "because of anything you did. Please try again later. " + HELP_ANY_TIME
)

# The child has used the minutes a parent allows for the day. It is a stop, not a
# telling-off.
DAILY_LIMIT_MESSAGE = (
    "That's all your tutoring time for today. Nice work! The tutor opens again "
    "tomorrow. If you need more time for schoolwork, ask your parent or another "
    "grown-up. " + HELP_ANY_TIME
)

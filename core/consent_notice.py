"""Which text a parent consented to, and what is new since the text before it.

A parent of a child under 13 consents to what the consent email says (core/email_service.py):
what is collected, what it is used for and who receives it. When one of these changes in a
way that matters, the consent doesn't cover it, and the parent has to be asked again
(16 CFR 312.5(a)(1), "any material change"). To do that:

1. Change the email.
2. Raise ``NOTICE_VERSION`` and write into ``WHAT_IS_NEW`` what a parent should know.
3. Add a migration that calls ``ask_again``, like 0015. It runs once in each installation.

``ask_again`` closes the chat for these children until a parent answers. Nothing is deleted:
``parental_consent_given`` stays, and only children without it are cleaned up
(core/child_deletion.py, WAITS_FOR_CONSENT). Consent links that were sent with the older email
stop working.

A correction of the wording is no reason to ask again.
"""

from typing import Any, Tuple

# Each record of a consent has this number. Records without one are from before version 2.
NOTICE_VERSION = 2

# Since version 1, for the email to a parent who consented earlier. Plain text. It has to
# read as a rule for everybody: a parent must not take a line for news about their child.
WHAT_IS_NEW: Tuple[str, ...] = (
    "If a child writes about harm at home, the parent account doesn't show it, because that "
    "could put a child at risk. This is a rule for every family.",
    "If a safety contact was named for this installation, that adult gets an email about such "
    "a report.",
    "You may get a note when your child asks about sex, dating or puberty. It names the topic "
    "and not the words.",
    "The email lists the services that an administrator can turn on and that then receive "
    "data.",
)


def ask_again(cursor: Any) -> None:
    """Every consent so far is for an older notice. For use in a migration."""
    cursor.execute("UPDATE child_profiles SET coppa_verified = FALSE")
    # These are also the links that confirm the address of an account. Both are sent again
    # when somebody asks for them.
    cursor.execute(
        "DELETE FROM auth_tokens "
        "WHERE token_type = 'email_verification' AND is_valid = TRUE"
    )

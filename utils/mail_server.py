"""One way to reach the mail server, for every email that snflwr.ai sends."""

import smtplib
import ssl
from contextlib import contextmanager
from typing import Any, Iterator


@contextmanager
def signed_in(settings: Any, timeout: float) -> Iterator[smtplib.SMTP]:
    """A connection to the mail server, whose certificate is checked.

    ``settings`` is anything with the ``SMTP_`` names of config.py. Raises
    ``smtplib.SMTPException`` or ``OSError`` when the server can't be used.
    """
    server: smtplib.SMTP
    if settings.SMTP_USE_SSL:
        server = smtplib.SMTP_SSL(
            settings.SMTP_HOST,
            settings.SMTP_PORT,
            context=ssl.create_default_context(),
            timeout=timeout,
        )
    else:
        server = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=timeout)
    with server as connection:
        if settings.SMTP_USE_TLS and not settings.SMTP_USE_SSL:
            connection.starttls(context=ssl.create_default_context())
        if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
            connection.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        yield connection

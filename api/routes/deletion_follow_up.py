"""What is left to do after a parent deleted a child's data, or the whole account.

The database part is one transaction (core/child_deletion.py). The chat page's copy and
the study notes are outside it. A scheduled job keeps trying what fails here, and
whoever runs snflwr.ai is told: a silent leftover is the one result that is never
acceptable.
"""

import asyncio
from typing import Any, Callable, List

from api.routes.admin._common import _delete_chat_accounts
from core.email_service import email_service
from utils.logger import get_logger

logger = get_logger(__name__)

_OPERATOR_SECONDS = 5.0


async def email_within(
    seconds: float, send: Callable[..., Any], *args, **kwargs
) -> bool:
    """Send an email, and stop waiting for it after a while. True if it was sent by then.

    The data is already deleted. A slow mail server must not make the request run into
    its time limit, which would tell the parent that the deletion failed. The email
    still goes out if the mail server answers later.
    """
    work = asyncio.create_task(asyncio.to_thread(send, *args, **kwargs))
    try:
        return bool(await asyncio.wait_for(asyncio.shield(work), timeout=seconds))
    except asyncio.TimeoutError:
        logger.warning("The mail server is slow, so nobody waits for an email any more")
        work.add_done_callback(_log_late_failure)
    except Exception as exc:
        logger.error(f"Could not send an email about a deletion: {type(exc).__name__}")
    return False


def _log_late_failure(work: "asyncio.Task") -> None:
    if not work.cancelled() and work.exception():
        logger.error(f"An email about a deletion failed: {work.exception()}")


async def finish_chat_deletion(db: Any, chat_accounts: List[str]) -> bool:
    """Delete the chat page's copy of the chats now, if it can be reached."""
    if await _delete_chat_accounts(db, chat_accounts):
        return True
    await _tell_operator(
        "A child's chats are not deleted yet",
        "A parent deleted a child's data. It is gone from snflwr.ai, but the chat page "
        f"(Open WebUI) still has the child's account ({', '.join(chat_accounts)}) and "
        "its chats. snflwr.ai keeps trying. Check that the chat page is running. The "
        "admin page shows when this is finished, and can try again at once.",
    )
    return False


async def tell_operator_about_notes() -> None:
    """Whoever runs the computer can look why the files cannot be deleted."""
    await _tell_operator(
        "A child's study notes are not deleted yet",
        "A parent deleted a child's data. It is gone from the database, but some study "
        "notes could not be removed from the disk. snflwr.ai tries again every day. The "
        "log says which folder it is.",
    )


async def _tell_operator(subject: str, description: str) -> None:
    await email_within(
        _OPERATOR_SECONDS,
        email_service.send_operator_alert,
        subject=subject,
        description=description,
    )

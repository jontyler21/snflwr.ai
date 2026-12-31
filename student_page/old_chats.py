"""Deletes what is kept no longer: old chats, and sign-ins that have ended.

It runs inside the server and not as a job of its own, so that no install can forget to
set it up.
"""

import asyncio
import logging

from student_page.answers import InOrder
from student_page.store import Store

logger = logging.getLogger(__name__)

# Seconds from one look to the next. The first is at the start, because a computer at
# home may never be on for long.
EVERY = 3600.0


async def delete_again_and_again(store: Store, database: InOrder) -> None:
    """Runs until it is cancelled."""
    while True:
        try:
            await _delete(store, database)
        except Exception:  # pylint: disable=broad-exception-caught
            # Whatever it was, the next try must come: a chat may not stay for ever.
            logger.exception(
                "old chats could not be deleted. The next try is in %d minutes",
                EVERY // 60,
            )
        await asyncio.sleep(EVERY)


async def _delete(store: Store, database: InOrder) -> None:
    deleted = 0
    # A few at a time, so that students who are writing don't have to wait.
    while some := await database(store.delete_old_chats):
        deleted += some
    await database(store.delete_old_sign_ins)
    if deleted:
        logger.info("deleted %d old chats", deleted)
    # Each time, because it may have failed the last time.
    if not await database(store.clear_log):
        logger.warning(
            "another program is using the saved chats, so what was deleted may still be "
            "in the log beside the file. The next try is in %d minutes",
            EVERY // 60,
        )

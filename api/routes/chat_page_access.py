"""What the chat page (Open WebUI) asks snflwr.ai.

Whom a grant of core/chat_page_access.py is for. Open WebUI asks that as it would ask any
OpenID provider. Only the two answers that its token exchange needs exist: there is no page
to sign in on and no way to get a grant.

Whether a child may speak instead of typing (core/voice_input.py). Our own lines in the
chat page ask that (docker/open-webui/voice_input.py), with the key that they share with us.
"""

from typing import Dict

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from api.middleware.auth import INTERNAL_SERVICE_USER_ID, get_current_session
from core import voice_input
from core.authentication import AuthSession, auth_manager
from core.chat_page_access import read_grant
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger

logger = get_logger(__name__)

# Not for browsers: the gateways don't pass these on, so the API's own pages leave them out.
router = APIRouter(include_in_schema=False)


@router.get("/.well-known/openid-configuration")
def openid_configuration(request: Request) -> Dict[str, str]:
    here = str(request.url_for("openid_configuration")).split("/.well-known/")[0]
    return {"issuer": here, "userinfo_endpoint": f"{here}/userinfo"}


@router.get("/userinfo")
def userinfo(request: Request, response: Response) -> Dict[str, str]:
    """Whom the grant is for. Everybody else gets 401."""
    response.headers["Cache-Control"] = "no-store"
    scheme, _, grant = request.headers.get("Authorization", "").partition(" ")
    whom = read_grant(grant) if scheme.lower() == "bearer" else None
    if whom is None:
        raise HTTPException(status_code=401, detail="Not a valid grant.")
    return whom


async def _only_the_chat_page(
    session: AuthSession = Depends(get_current_session),
) -> None:
    if session.user_id != INTERNAL_SERVICE_USER_ID:
        raise HTTPException(status_code=403, detail="Only for the chat page.")


class SpeechProgram(BaseModel):
    model: str = Field(..., max_length=300)


@router.post("/voice", dependencies=[Depends(_only_the_chat_page)])
def speech_program(program: SpeechProgram) -> Dict[str, bool]:
    """How the program that hears is doing. Answers whether a child needs it."""
    try:
        voice_input.model_said(auth_manager.db, program.model)
        return {"wanted": voice_input.is_wanted(auth_manager.db)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except DB_ERRORS as exc:
        logger.error("Database error about the speech program: %s", exc)
        raise HTTPException(status_code=503, detail="Try again later.") from exc


@router.get("/voice/{chat_account}", dependencies=[Depends(_only_the_chat_page)])
def may_speak(chat_account: str) -> Dict[str, bool]:
    try:
        return {"allowed": voice_input.may_speak(auth_manager.db, chat_account)}
    except DB_ERRORS as exc:
        logger.error("Could not look up who may speak: %s", exc)
        raise HTTPException(status_code=503, detail="Try again later.") from exc

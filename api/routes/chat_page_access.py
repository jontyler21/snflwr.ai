"""Tells the chat page (Open WebUI) whom a grant of core/chat_page_access.py is for.

Open WebUI asks here as it would ask any OpenID provider. Only the two answers that its
token exchange needs exist: there is no page to sign in on and no way to get a grant.
"""

from typing import Dict

from fastapi import APIRouter, HTTPException, Request, Response

from core.chat_page_access import read_grant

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

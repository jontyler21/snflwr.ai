"""The administrator of the chat page (Open WebUI).

Open WebUI makes the first account that signs up its administrator, whoever that
is. An adult has to take that place before any child gets a login.
"""

import requests  # type: ignore[import-untyped]

_TIMEOUT_SECONDS = 20
# Open WebUI hashes passwords with bcrypt, which stops there.
MAX_PASSWORD_BYTES = 72


class ChatAdminError(Exception):
    """The message says what to do, for the person who runs snflwr.ai."""


def has_no_accounts(chat_url: str) -> bool:
    """Whether the next account to sign up becomes the administrator.

    Raises ``requests.RequestException`` when the chat page does not answer.
    """
    response = requests.get(
        f"{chat_url.rstrip('/')}/api/config", timeout=_TIMEOUT_SECONDS
    )
    response.raise_for_status()
    return bool(response.json().get("onboarding"))


def ensure_chat_administrator(
    chat_url: str, name: str, email: str, password: str
) -> str:
    """Make this adult the chat page's administrator, or confirm that they are.

    Returns the id of their account there. Safe to call again.
    """
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        raise ChatAdminError(
            f"The chat page does not take passwords over {MAX_PASSWORD_BYTES} bytes."
        )
    auths = f"{chat_url.rstrip('/')}/api/v1/auths"
    try:
        if has_no_accounts(chat_url):
            path, body = "signup", {"name": name, "email": email, "password": password}
        else:
            path, body = "signin", {"email": email, "password": password}
        response = requests.post(f"{auths}/{path}", json=body, timeout=_TIMEOUT_SECONDS)
        if response.status_code >= 500:
            response.raise_for_status()
        account = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise ChatAdminError(
            f"The chat page does not answer at {chat_url}. Check that it is "
            "running, then run this again."
        ) from exc

    if response.status_code == 200 and account.get("role") == "admin":
        return str(account["id"])
    if path == "signup" and response.status_code != 200:
        raise ChatAdminError(
            f"The chat page did not create its administrator: {account.get('detail')}"
        )
    raise ChatAdminError(
        "The chat page already has accounts, and this email and password are not "
        "those of its administrator. Use the administrator's. If a student is the "
        'administrator, see "If a student became an administrator" in '
        "docs/guides/ADMIN_BOOTSTRAP.md."
    )

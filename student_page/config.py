"""Settings, all from the environment, as for the rest of snflwr.ai."""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit


class ConfigError(Exception):
    """A setting is missing or can't be used. The message says what to do."""


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    # Where snflwr-api is, without a slash at the end.
    api_url: str
    # The same INTERNAL_API_KEY as snflwr-api has.
    api_key: str
    # False only where students open the page over plain HTTP on this computer.
    secure_cookies: bool
    # Where Open WebUI is, while children come over from there with their passwords.
    open_webui_url: Optional[str] = None

    @classmethod
    def from_environment(cls) -> "Config":
        host, port = _address(_optional("STUDENT_PAGE_LISTEN", "127.0.0.1:3100"))
        return cls(
            host=host,
            port=port,
            api_url=_optional("SNFLWR_API_URL", "http://127.0.0.1:39150").rstrip("/"),
            api_key=_required("INTERNAL_API_KEY"),
            secure_cookies=_optional("STUDENT_PAGE_PLAIN_HTTP", "").lower() != "true",
            open_webui_url=_optional("STUDENT_PAGE_OPEN_WEBUI_URL", "").rstrip("/")
            or None,
        )


def data_file() -> Path:
    return Path(_required("STUDENT_PAGE_DATA")) / "student-page.db"


def key() -> bytes:
    """The key of the saved chats: 32 bytes as 64 hexadecimal digits."""
    text = _required("STUDENT_PAGE_KEY")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", text):
        raise ConfigError(
            "STUDENT_PAGE_KEY is not valid: it has to be 64 hexadecimal digits, "
            "as `openssl rand -hex 32` makes them"
        )
    return bytes.fromhex(text)


def _address(text: str) -> tuple[str, int]:
    try:
        parts = urlsplit(f"//{text}")
        if parts.hostname and parts.port and parts.netloc == text and "@" not in text:
            return parts.hostname, parts.port
    except ValueError:
        pass
    raise ConfigError(
        "STUDENT_PAGE_LISTEN is not valid: write an address and a port, "
        "such as 127.0.0.1:3100"
    )


def _optional(name: str, otherwise: str) -> str:
    return os.environ.get(name, "").strip() or otherwise


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set")
    return value

"""Core application package.

The managers are resolved on first use (PEP 562), not when the package is
imported. Importing any submodule runs this file first, and the managers pull in
configuration, the database adapter and the HTTP and cryptography libraries. The
install scripts ask ``core.serving_plan`` which tutor to build before any of
those are installed on the host, so an eager import here made a fresh machine
look as if it could not run a tutor.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .authentication import AuthenticationManager
    from .profile_manager import ProfileManager
    from .session_manager import SessionManager

__all__ = [
    "AuthenticationManager",
    "ProfileManager",
    "SessionManager",
]

_EXPORTS = {
    "AuthenticationManager": "authentication",
    "ProfileManager": "profile_manager",
    "SessionManager": "session_manager",
}


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f"{__name__}.{module}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})

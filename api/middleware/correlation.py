"""CorrelationIDMiddleware — assign/propagate X-Request-ID."""

from __future__ import annotations

import re
import uuid

from starlette.middleware.base import BaseHTTPMiddleware

from utils.logger import correlation_id_var, set_correlation_id

# A client-supplied X-Request-ID is echoed into every log line and the response
# header, so it MUST be tightly constrained — otherwise a newline in the header
# forges fake log entries (e.g. a bogus "[CRITICAL]" safety event). Accept only a
# short opaque token; anything else is replaced with a server-generated UUID.
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


# Request Correlation ID Middleware
class CorrelationIDMiddleware(BaseHTTPMiddleware):
    """
    Middleware to add correlation IDs to all requests for distributed tracing.

    - Generates or propagates X-Request-ID header
    - Stores in context variable for access in handlers and logs
    - Integrates with utils.logger for automatic log correlation
    - Returns correlation ID in response headers
    """

    async def dispatch(self, request, call_next):
        # Get or generate correlation ID. Reject any client value that isn't a
        # short opaque token (prevents log-forging / header-injection via newlines).
        request_id = request.headers.get("X-Request-ID")
        if not request_id or not _VALID_REQUEST_ID.match(request_id):
            request_id = str(uuid.uuid4())

        # Store in context variable (integrates with logger)
        token = set_correlation_id(request_id)
        # Survives this middleware, for the handler of unhandled errors, which
        # runs after the context variable has been reset.
        request.state.correlation_id = request_id

        try:
            # Process request
            response = await call_next(request)

            # Add correlation ID to response
            response.headers["X-Request-ID"] = request_id

            return response
        finally:
            # Reset context
            correlation_id_var.reset(token)

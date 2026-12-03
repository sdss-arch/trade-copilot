"""Constant-time HMAC-SHA256 webhook verification and admin API key authentication."""

import hashlib
import hmac


def compute_hmac_sha256(payload_bytes: bytes, secret: str) -> str:
    """Compute hex-encoded HMAC-SHA256 digest."""
    return hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()


def verify_hmac_signature(
    payload_bytes: bytes,
    signature_header: str | None,
    secret: str | None,
) -> bool:
    """Verify webhook signature header (supports 'sha256=<hex>' or raw '<hex>')."""
    if not secret:
        return True
    if not signature_header:
        return False
    provided = signature_header.strip()
    if provided.lower().startswith("sha256="):
        provided = provided.split("=", 1)[1].strip()
    expected = compute_hmac_sha256(payload_bytes, secret)
    return hmac.compare_digest(provided.lower(), expected.lower())


def verify_admin_token(
    api_key_header: str | None,
    authorization_header: str | None,
    expected_key: str | None,
) -> bool:
    """Check X-API-Key or Bearer token against configured ADMIN_API_KEY."""
    if not expected_key:
        return True
    candidate = (api_key_header or "").strip()
    if not candidate and authorization_header:
        auth = authorization_header.strip()
        if auth.lower().startswith("bearer "):
            candidate = auth[7:].strip()
    if not candidate:
        return False
    return hmac.compare_digest(candidate, expected_key)

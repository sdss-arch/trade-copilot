"""Pluggable SMTP/deliverability verification providers."""

from abc import ABC, abstractmethod
import httpx

from app.core.config import Settings
from app.services.email_classifier import is_valid_email_syntax, normalize_email


class EmailVerifier(ABC):
    """Abstract base class for email deliverability verification providers."""

    @abstractmethod
    async def verify(self, email: str) -> str:
        """Return VALID, CATCH_ALL, INVALID, or UNVERIFIED."""


class NoopEmailVerifier(EmailVerifier):
    """Local fallback verifier performing syntax checks only (no external paid calls)."""

    async def verify(self, email: str) -> str:
        if not is_valid_email_syntax(email):
            return "INVALID"
        return "UNVERIFIED"


class MillionVerifierClient(EmailVerifier):
    """MillionVerifier single-email API adapter."""

    def __init__(self, api_key: str, timeout: float = 10.0) -> None:
        self.api_key = api_key
        self.timeout = timeout

    async def verify(self, email: str) -> str:
        normalized = normalize_email(email)
        if not is_valid_email_syntax(normalized):
            return "INVALID"
        url = "https://api.millionverifier.com/api/v3/"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(url, params={"api": self.api_key, "email": normalized})
            resp.raise_for_status()
            data = resp.json()
        result = str(data.get("result", "")).lower()
        if result == "ok":
            return "VALID"
        if result == "catch_all":
            return "CATCH_ALL"
        if result in {"invalid", "disposable"}:
            return "INVALID"
        return "UNVERIFIED"


def build_email_verifier(settings: Settings) -> EmailVerifier:
    """Instantiate configured email verifier provider."""
    provider = settings.email_verifier_provider.lower()
    if provider == "millionverifier" and settings.email_verifier_api_key:
        return MillionVerifierClient(settings.email_verifier_api_key)
    return NoopEmailVerifier()

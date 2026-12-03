"""Four-tier email classification, SHA-256 hashing, and jurisdiction outreach gate."""

import hashlib
import re

EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$")

FREE_WEBMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "ymail.com",
        "hotmail.com",
        "outlook.com",
        "live.com",
        "icloud.com",
        "me.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
    }
)

ROLE_BASED_PREFIXES = frozenset(
    {
        "info",
        "contact",
        "support",
        "help",
        "admin",
        "sales",
        "hello",
        "noreply",
        "no-reply",
        "office",
        "press",
        "team",
    }
)


def normalize_email(email: str) -> str:
    """Trim whitespace and lowercase email for consistent deduplication and hashing."""
    return email.strip().lower()


def hash_email(email: str) -> str:
    """Compute irreversible SHA-256 hex digest of a normalized email."""
    return hashlib.sha256(normalize_email(email).encode("utf-8")).hexdigest()


def is_valid_email_syntax(email: str) -> bool:
    """Validate basic RFC-like email syntax."""
    return bool(EMAIL_REGEX.match(normalize_email(email)))


def classify_email(email: str, is_public_website: bool = True) -> str:
    """Classify email into corporate_biz, public_webmail, role_based, or private_unsolicited."""
    normalized = normalize_email(email)
    local_part, _, domain = normalized.partition("@")
    if local_part in ROLE_BASED_PREFIXES:
        return "role_based"
    if domain in FREE_WEBMAIL_DOMAINS:
        return "public_webmail" if is_public_website else "private_unsolicited"
    return "corporate_biz"


def evaluate_outreach_policy(
    email_category: str,
    jurisdiction: str,
    jurisdiction_conf: float,
    smtp_status: str,
) -> tuple[bool, str]:
    """Determine if automated outreach queue entry is permitted without manual compliance override."""
    if smtp_status == "INVALID":
        return False, "Blocked: SMTP verification returned INVALID"
    if email_category == "private_unsolicited":
        return False, "Blocked: unsolicited personal webmail"
    if email_category == "role_based":
        return False, "Manual override required: role-based inbox (info@/contact@)"
    if jurisdiction == "CA_CASL":
        return False, "Manual review required: Canada CASL requires explicit/implied consent"
    if jurisdiction == "UNKNOWN" or jurisdiction_conf < 0.6:
        return False, "Manual review required: uncertain recipient jurisdiction"
    if jurisdiction == "EU_UK_GDPR" and email_category == "public_webmail":
        return True, "Allowed with GDPR Art.14 notice + LIA record (public website webmail)"
    return True, f"Allowed under {jurisdiction} policy"

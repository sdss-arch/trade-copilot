"""Shared compliance and contact-extraction schemas."""

from typing import Literal
from pydantic import BaseModel, Field

JurisdictionType = Literal["US_CANSPAM", "EU_UK_GDPR", "CA_CASL", "ROW", "UNKNOWN"]


class ExtractedEmail(BaseModel):
    """Email candidate with provenance for GDPR Article 14 & auditability."""

    email: str
    source_platform: str
    source_url: str
    extraction_method: Literal["regex", "ssr_json", "mailto", "llm_agent", "manual_import"]


class JurisdictionAssessment(BaseModel):
    """Jurisdiction determination with confidence score and supporting evidence."""

    inferred_country: str = "UNKNOWN"
    jurisdiction: JurisdictionType = "UNKNOWN"
    confidence: float = 0.0
    evidence: list[str] = Field(default_factory=list)

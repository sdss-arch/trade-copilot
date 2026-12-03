"""Rule-first jurisdiction assessment from website/text signals and TLD hints."""

import re

from app.schemas.common import JurisdictionAssessment

COUNTRY_PATTERNS: list[tuple[str, str, re.Pattern[str], float]] = [
    (
        "US",
        "US_CANSPAM",
        re.compile(r"\b(?:usa|u\.s\.a?\.?|united states|nyc|los angeles|houston|chicago|texas|miami|california)\b", re.I),
        0.85,
    ),
    (
        "UK",
        "EU_UK_GDPR",
        re.compile(r"\b(?:uk|u\.k\.|united kingdom|london|manchester|england|scotland)\b", re.I),
        0.85,
    ),
    (
        "EU",
        "EU_UK_GDPR",
        re.compile(r"\b(?:germany|berlin|france|paris|spain|italy|netherlands|europe)\b", re.I),
        0.80,
    ),
    (
        "CA",
        "CA_CASL",
        re.compile(r"\b(?:canada|toronto|vancouver|montreal|ontario)\b", re.I),
        0.85,
    ),
]


def assess_jurisdiction(
    company_text: str | None,
    emails: list[str],
    external_links: list[str],
) -> JurisdictionAssessment:
    """Infer B2B buyer jurisdiction and confidence from website text signals and domain TLDs."""
    text = company_text or ""
    evidence: list[str] = []

    for country, jurisdiction, pattern, conf in COUNTRY_PATTERNS:
        match = pattern.search(text)
        if match:
            evidence.append(f"text_keyword:{match.group(0)}")
            return JurisdictionAssessment(
                inferred_country=country,
                jurisdiction=jurisdiction,  # type: ignore[arg-type]
                confidence=conf,
                evidence=evidence,
            )

    # Secondary check on country-code TLDs in email or external links
    combined_urls = " ".join([*emails, *external_links]).lower()
    if ".co.uk" in combined_urls or ".uk" in combined_urls:
        return JurisdictionAssessment(
            inferred_country="UK",
            jurisdiction="EU_UK_GDPR",
            confidence=0.75,
            evidence=["tld:.uk"],
        )
    if ".ca" in combined_urls:
        return JurisdictionAssessment(
            inferred_country="CA",
            jurisdiction="CA_CASL",
            confidence=0.75,
            evidence=["tld:.ca"],
        )
    if any(tld in combined_urls for tld in (".de", ".fr", ".es", ".it", ".nl", ".eu")):
        return JurisdictionAssessment(
            inferred_country="EU",
            jurisdiction="EU_UK_GDPR",
            confidence=0.70,
            evidence=["tld:eu"],
        )
    if "$" in text and "£" not in text and "€" not in text:
        return JurisdictionAssessment(
            inferred_country="US",
            jurisdiction="US_CANSPAM",
            confidence=0.55,
            evidence=["currency:$"],
        )

    return JurisdictionAssessment(
        inferred_country="UNKNOWN",
        jurisdiction="UNKNOWN",
        confidence=0.0,
        evidence=[],
    )

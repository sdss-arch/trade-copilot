"""Pydantic v2 schemas for Track A (B2B Industrial Foreign Trade AI SDR & RFQ Assistant)."""

from typing import Literal
from pydantic import BaseModel, Field


class FactoryCaseStudy(BaseModel):
    """Verified historical manufacturing case study used for grounded outreach."""

    region: str
    industry: str
    improvement_summary: str


class FactoryKnowledgeBase(BaseModel):
    """Structured factory DNA preventing LLM hallucinations on industrial specs."""

    factory_name: str
    sender_name: str = "Alex"
    sender_title: str = "Export Engineering Lead"
    product_lines: list[str] = Field(default_factory=list)
    materials: list[str] = Field(default_factory=list)
    standards: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    moq: str = "500 pcs"
    standard_lead_time_days: int = 30
    case_studies: list[FactoryCaseStudy] = Field(default_factory=list)
    sample_offer: str = "tolerance comparison sheet & 2 free functional samples"
    physical_address: str = "No. 88 Beilun Industrial Park, Ningbo, Zhejiang, China"
    privacy_policy_url: str = "https://example-factory.com/privacy"


class BuyerContactCandidate(BaseModel):
    """Extracted B2B contact with KP vs role-based classification and compliance status."""

    email: str
    email_category: str
    smtp_status: str
    source_url: str
    outreach_allowed: bool
    outreach_reason: str


class BuyerCompanyProfile(BaseModel):
    """Structured intelligence scraped from a target B2B buyer's public website."""

    company_domain: str
    company_name: str | None = None
    website_url: str
    business_summary: str = ""
    product_signals: list[str] = Field(default_factory=list)
    hiring_signals: list[str] = Field(default_factory=list)
    contacts: list[BuyerContactCandidate] = Field(default_factory=list)
    role_emails_filtered: list[str] = Field(default_factory=list)
    whatsapp_numbers: list[str] = Field(default_factory=list)
    inferred_country: str = "UNKNOWN"
    jurisdiction: str = "UNKNOWN"
    jurisdiction_conf: float = 0.0
    pages_scanned: list[str] = Field(default_factory=list)
    manual_review_reasons: list[str] = Field(default_factory=list)


class OutreachDraft(BaseModel):
    """Grounded, cliché-free B2B cold outreach draft awaiting human Copilot approval."""

    target_email: str | None = None
    subject: str
    body: str
    word_count: int
    personalization_evidence: list[str] = Field(default_factory=list)
    cited_factory_facts: list[str] = Field(default_factory=list)
    ai_cliche_check_passed: bool
    outreach_allowed: bool
    outreach_reason: str
    requires_human_approval: Literal[True] = True


class RfqBreakdown(BaseModel):
    """Structured Chinese workshop checklist + risk warnings + English clarification reply."""

    product_name: str
    materials: list[str] = Field(default_factory=list)
    dimensions_and_tolerances: list[str] = Field(default_factory=list)
    inch_to_mm_hints: list[str] = Field(default_factory=list)
    surface_treatments: list[str] = Field(default_factory=list)
    standards: list[str] = Field(default_factory=list)
    quantities: list[str] = Field(default_factory=list)
    incoterms: list[str] = Field(default_factory=list)
    requested_lead_time_days: int | None = None
    missing_info_warnings: list[str] = Field(default_factory=list)
    workshop_checklist_zh: str
    clarification_reply_en: str
    pricing_guardrail_note: str = (
        "HUMAN GATE: Final unit price, tooling cost, raw-material buffer, and payment terms "
        "must be confirmed by senior merchandiser/factory owner before sending quotation."
    )

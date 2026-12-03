"""Grounded, anti-cliché B2B industrial cold outreach generator."""

import json
import httpx

from app.core.config import Settings
from app.schemas.b2b import BuyerCompanyProfile, FactoryKnowledgeBase, OutreachDraft
from app.services.compliance_footer import render_compliance_footer

BANNED_AI_CLICHES = (
    "hope this email finds you well",
    "esteemed company",
    "best price and high quality",
    "dear sir/madam",
    "dear sir or madam",
    "delve",
    "game-changer",
    "synergy",
    "please send us your inquiry",
)


def contains_ai_cliches(text: str) -> list[str]:
    """Return any banned generic template clichés detected in email text."""
    lowered = text.lower()
    return [phrase for phrase in BANNED_AI_CLICHES if phrase in lowered]


def _pick_case_study(factory: FactoryKnowledgeBase, buyer: BuyerCompanyProfile) -> str:
    if factory.case_studies:
        case = factory.case_studies[0]
        return f"For a {case.region} {case.industry} buyer, we recently delivered {case.improvement_summary}."
    materials_str = ", ".join(factory.materials[:2]) or "precision industrial components"
    standards_str = ", ".join(factory.standards[:2]) or "ISO/DIN tolerances"
    return (
        f"We manufacture {materials_str} parts to {standards_str} "
        f"with a standard {factory.standard_lead_time_days}-day lead time (MOQ {factory.moq})."
    )


def _build_deterministic_draft(
    factory: FactoryKnowledgeBase,
    buyer: BuyerCompanyProfile,
) -> tuple[str, str, list[str], list[str]]:
    company_label = buyer.company_name or buyer.company_domain
    signals = buyer.product_signals[:3]
    signal_phrase = ", ".join(signals) if signals else "industrial components"

    personalization_evidence = [f"buyer_domain:{buyer.company_domain}"]
    if signals:
        personalization_evidence.append(f"product_signals:{','.join(signals)}")
    if buyer.hiring_signals:
        personalization_evidence.append("hiring_expansion_detected")

    case_line = _pick_case_study(factory, buyer)
    certs_line = (
        f" ({', '.join(factory.certifications[:2])} certified)"
        if factory.certifications
        else ""
    )

    cited_facts = [
        f"factory:{factory.factory_name}",
        *[f"std:{s}" for s in factory.standards[:2]],
        *[f"cert:{c}" for c in factory.certifications[:2]],
        f"lead_time:{factory.standard_lead_time_days}d",
    ]

    expansion_note = (
        " Noticed your team is also expanding sourcing/procurement capacity."
        if buyer.hiring_signals
        else ""
    )

    subject = f"{signals[0] if signals else 'Supply'} backup spec sheet — {company_label}"
    body = (
        f"Hi {company_label} team,\n\n"
        f"Looking through your catalog around {signal_phrase}, these parts typically face tight "
        f"corrosion or dimensional consistency requirements in field use.{expansion_note}\n\n"
        f"{case_line} At {factory.factory_name}{certs_line}, we hold repeatable tolerances "
        f"with {factory.standard_lead_time_days}-day production lead times.\n\n"
        f"Open to reviewing a {factory.sample_offer} as a benchmark backup supplier?\n\n"
        f"Best,\n{factory.sender_name}\n{factory.sender_title}, {factory.factory_name}"
    )
    return subject, body, personalization_evidence, cited_facts


async def generate_b2b_outreach_draft(
    factory: FactoryKnowledgeBase,
    buyer: BuyerCompanyProfile,
    settings: Settings | None = None,
) -> OutreachDraft:
    """Generate a grounded, cliché-checked B2B cold outreach draft for Copilot review."""
    primary_contact = next(
        (c for c in buyer.contacts if c.outreach_allowed),
        buyer.contacts[0] if buyer.contacts else None,
    )

    subject, body, evidence, cited_facts = _build_deterministic_draft(factory, buyer)

    if settings and settings.llm_api_key:
        prompt = (
            "Write a concise (75-115 words) B2B industrial cold email in plain engineer-to-buyer tone. "
            f"Never use clichés like {', '.join(BANNED_AI_CLICHES)}. "
            f"Only cite verified factory facts: {factory.model_dump_json()}. "
            f"Buyer website intel: company={buyer.company_name or buyer.company_domain}, "
            f"signals={buyer.product_signals[:5]}, summary={buyer.business_summary[:300]}. "
            "Return strict JSON with keys 'subject' and 'body'."
        )
        try:
            async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
                resp = await client.post(
                    f"{settings.llm_base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                    json={
                        "model": settings.llm_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.3,
                        "response_format": {"type": "json_object"},
                    },
                )
                resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
                parsed = json.loads(content)
                cand_subj = str(parsed.get("subject", "")).strip()
                cand_body = str(parsed.get("body", "")).strip()
                if cand_subj and cand_body and not contains_ai_cliches(f"{cand_subj}\n{cand_body}"):
                    subject, body = cand_subj, cand_body
        except Exception:  # noqa: BLE001
            pass

    cliches = contains_ai_cliches(f"{subject}\n{body}")
    footer = render_compliance_footer(
        jurisdiction=buyer.jurisdiction,
        factory_name=factory.factory_name,
        physical_address=factory.physical_address,
        source_url=primary_contact.source_url if primary_contact else buyer.website_url,
        privacy_policy_url=factory.privacy_policy_url,
    )
    full_body = f"{body.rstrip()}{footer}"
    outreach_allowed = bool(primary_contact and primary_contact.outreach_allowed and not cliches)
    if primary_contact is None:
        outreach_reason = "No non-role KP email extracted yet (check WhatsApp or manual enrichment)"
    elif cliches:
        outreach_reason = f"Blocked by anti-cliché guard: {', '.join(cliches)}"
    else:
        outreach_reason = primary_contact.outreach_reason

    return OutreachDraft(
        target_email=primary_contact.email if primary_contact else None,
        subject=subject,
        body=full_body,
        word_count=len(body.split()),
        personalization_evidence=evidence,
        cited_factory_facts=cited_facts,
        ai_cliche_check_passed=not cliches,
        outreach_allowed=outreach_allowed,
        outreach_reason=outreach_reason,
    )

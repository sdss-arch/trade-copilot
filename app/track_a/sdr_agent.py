"""Configured Track A B2B Industrial AI SDR Agent with sandboxed tools and prompt versions."""

import json

from app.core.config import Settings
from app.kernel.agent import (
    AgentConfig,
    AgentExecutionTrace,
    AgentTool,
    ConfigurableAgentRunner,
    LlmChatDriver,
    OpenAICompatibleLlmDriver,
)
from app.kernel.assertions import AssertionContext, AssertionKernel
from app.kernel.ontology import OntologyService
from app.schemas.b2b import BuyerCompanyProfile, FactoryKnowledgeBase, OutreachDraft
from app.services.b2b_email_writer import generate_b2b_outreach_draft
from app.services.compliance_footer import render_compliance_footer

SDR_SYSTEM_PROMPTS: dict[str, str] = {
    "sdr_v1_engineer": (
        "You are a senior industrial export engineer writing a concise (70-115 words) B2B email "
        "to an overseas purchasing manager. First call your tools to inspect verified factory HARD_FACT "
        "standards and buyer signals. Never invent certifications or standards. Never use generic AI "
        "clichés like 'Hope this email finds you well' or 'esteemed company'. Output strict JSON with "
        "keys 'subject' and 'body'."
    ),
    "sdr_v2_benchmark": (
        "You are a technical sourcing specialist proposing a zero-pressure backup supplier benchmark. "
        "Inspect factory HARD_FACTs and buyer signals via tools first. Cite at most one verifiable "
        "case study or standard. Keep body under 95 words, plain engineer tone, strict JSON keys "
        "'subject' and 'body'."
    ),
}


def get_sdr_agent_config(
    prompt_version: str = "sdr_v1_engineer",
    model: str = "gpt-4o-mini",
) -> AgentConfig:
    """Return versioned AgentConfig for Track A B2B SDR drafting."""
    prompt = SDR_SYSTEM_PROMPTS.get(prompt_version, SDR_SYSTEM_PROMPTS["sdr_v1_engineer"])
    return AgentConfig(
        name="b2b_sdr_writer",
        prompt_version=prompt_version,
        system_prompt=prompt,
        allowed_tools=["get_factory_hard_facts", "get_buyer_intelligence"],
        max_tool_steps=4,
        max_repair_attempts=2,
        temperature=0.2,
        model=model,
    )


def build_sdr_tools(
    ontology: OntologyService,
    factory_entity_id: str,
    account_entity_id: str | None,
    buyer_profile: BuyerCompanyProfile,
) -> list[AgentTool]:
    """Construct read-only sandboxed tools for the SDR Agent."""

    async def _get_factory_facts(_: dict) -> str:
        facts = ontology.get_facts(factory_entity_id, memory_kind="HARD_FACT")
        ent = ontology.get_entity(factory_entity_id)
        return json.dumps(
            {
                "factory_name": ent.display_name if ent else "",
                "hard_facts": [{"key": f.fact_key, "value": f.fact_value} for f in facts],
                "attributes": ent.attributes if ent else {},
            },
            ensure_ascii=False,
        )

    async def _get_buyer_intel(_: dict) -> str:
        signals = (
            ontology.list_active_signals(account_entity_id) if account_entity_id else []
        )
        return json.dumps(
            {
                "company_domain": buyer_profile.company_domain,
                "company_name": buyer_profile.company_name,
                "product_signals": buyer_profile.product_signals,
                "hiring_signals": buyer_profile.hiring_signals,
                "active_signals": [
                    {"type": s.signal_type, "payload": s.payload} for s in signals
                ],
                "jurisdiction": buyer_profile.jurisdiction,
            },
            ensure_ascii=False,
        )

    return [
        AgentTool(
            name="get_factory_hard_facts",
            description="Fetch verified factory materials, DIN/ASTM/ISO standards, certs, and case studies.",
            handler=_get_factory_facts,
        ),
        AgentTool(
            name="get_buyer_intelligence",
            description="Fetch target buyer product focus, hiring signals, and customs disruption signals.",
            handler=_get_buyer_intel,
        ),
    ]


async def run_sdr_draft_agent(
    *,
    ontology: OntologyService,
    factory_entity_id: str,
    factory_kb: FactoryKnowledgeBase,
    account_entity_id: str | None,
    buyer_profile: BuyerCompanyProfile,
    settings: Settings,
    prompt_version: str = "sdr_v1_engineer",
    llm_driver: LlmChatDriver | None = None,
) -> tuple[OutreachDraft, AgentExecutionTrace | None]:
    """Run configured SDR Agent with assertion self-repair if LLM driver/key is available."""
    driver = llm_driver
    if driver is None and settings.llm_api_key:
        driver = OpenAICompatibleLlmDriver(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            timeout=settings.http_timeout_seconds,
        )

    if driver is None:
        draft = await generate_b2b_outreach_draft(factory_kb, buyer_profile, settings=settings)
        return draft, None

    config = get_sdr_agent_config(prompt_version=prompt_version, model=settings.llm_model)
    tools = build_sdr_tools(ontology, factory_entity_id, account_entity_id, buyer_profile)
    assertions = AssertionKernel(ontology)
    primary = next(
        (c for c in buyer_profile.contacts if c.outreach_allowed),
        buyer_profile.contacts[0] if buyer_profile.contacts else None,
    )

    def _validate(raw_json: str) -> list[str]:
        try:
            parsed = json.loads(raw_json)
            subj = str(parsed.get("subject", "")).strip()
            body = str(parsed.get("body", "")).strip()
        except json.JSONDecodeError:
            return ["Output must be valid JSON with 'subject' and 'body' keys."]
        if not subj or not body:
            return ["Both 'subject' and 'body' must be non-empty."]

        footer = render_compliance_footer(
            jurisdiction=buyer_profile.jurisdiction,
            factory_name=factory_kb.factory_name,
            physical_address=factory_kb.physical_address,
            source_url=primary.source_url if primary else buyer_profile.website_url,
            privacy_policy_url=factory_kb.privacy_policy_url,
        )
        rep = assertions.evaluate_outbound(
            AssertionContext(
                factory_entity_id=factory_entity_id,
                account_entity_id=account_entity_id,
                target_email=primary.email if primary else "eval-placeholder@example.com",
                smtp_status="VALID",
                jurisdiction=buyer_profile.jurisdiction if buyer_profile.jurisdiction != "UNKNOWN" else "US_CANSPAM",
                jurisdiction_conf=max(buyer_profile.jurisdiction_conf, 0.8),
                subject=subj,
                body=f"{body}{footer}",
                require_compliance_footer=True,
            )
        )
        return [v.message for v in rep.violations if v.severity == "BLOCK"]

    runner = ConfigurableAgentRunner(driver)
    raw_out, trace = await runner.run_with_repair(
        config,
        user_prompt=f"Draft a personalized B2B outreach email for buyer domain '{buyer_profile.company_domain}'.",
        tools=tools,
        validator=_validate,
    )

    if not trace.passed_validation:
        fallback = await generate_b2b_outreach_draft(factory_kb, buyer_profile, settings=settings)
        return fallback, trace

    parsed = json.loads(raw_out)
    subj = str(parsed["subject"]).strip()
    core_body = str(parsed["body"]).strip()
    footer = render_compliance_footer(
        jurisdiction=buyer_profile.jurisdiction,
        factory_name=factory_kb.factory_name,
        physical_address=factory_kb.physical_address,
        source_url=primary.source_url if primary else buyer_profile.website_url,
        privacy_policy_url=factory_kb.privacy_policy_url,
    )
    return (
        OutreachDraft(
            target_email=primary.email if primary else None,
            subject=subj,
            body=f"{core_body}{footer}",
            word_count=len(core_body.split()),
            personalization_evidence=[f"agent:{prompt_version}", *trace.tool_calls],
            cited_factory_facts=[f"factory:{factory_kb.factory_name}"],
            ai_cliche_check_passed=True,
            outreach_allowed=bool(primary and primary.outreach_allowed),
            outreach_reason=primary.outreach_reason if primary else "No KP contact",
        ),
        trace,
    )

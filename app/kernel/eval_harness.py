"""Offline Agent Evaluation & Prompt Calibration Harness."""

import json
from pathlib import Path
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.kernel.agent import LlmChatDriver
from app.kernel.assertions import AssertionContext, AssertionKernel
from app.kernel.ontology import OntologyService
from app.kernel.storage import KernelStore
from app.schemas.b2b import BuyerCompanyProfile, BuyerContactCandidate, FactoryKnowledgeBase
from app.services.b2b_email_writer import contains_ai_cliches
from app.track_a.factory_registry import register_factory_dna
from app.track_a.sdr_agent import run_sdr_draft_agent


class EvalCaseResult(BaseModel):
    case_id: str
    passed: bool
    score: float
    repair_attempts: int = 0
    tool_calls: list[str] = Field(default_factory=list)
    violations: list[str] = Field(default_factory=list)


class EvalReport(BaseModel):
    prompt_version: str
    total_cases: int
    passed_cases: int
    pass_rate: float
    avg_score: float
    results: list[EvalCaseResult] = Field(default_factory=list)


async def run_agent_eval(
    dataset_path: str | Path | None = None,
    *,
    prompt_version: str = "sdr_v1_engineer",
    llm_driver: LlmChatDriver | None = None,
) -> EvalReport:
    """Evaluate SDR Agent across golden industrial cases and score grounding & compliance."""
    target = Path(dataset_path) if dataset_path else (
        Path(__file__).resolve().parents[2] / "examples" / "agent_eval_dataset.json"
    )
    cases = json.loads(target.read_text(encoding="utf-8"))

    results: list[EvalCaseResult] = []
    for case in cases:
        store = KernelStore(":memory:")
        ontology = OntologyService(store)
        try:
            kb = FactoryKnowledgeBase(**case["factory"])
            factory_ent = register_factory_dna(ontology, kb)
            b_data = case["buyer"]
            acc = ontology.upsert_entity("account", b_data["company_domain"])
            for sig in b_data.get("signals", []):
                ontology.record_signal(acc.id, sig, {"eval": True}, signal_strength=0.9)

            buyer = BuyerCompanyProfile(
                company_domain=b_data["company_domain"],
                company_name=b_data.get("company_name"),
                website_url=f"https://{b_data['company_domain']}",
                product_signals=b_data.get("product_signals", []),
                hiring_signals=b_data.get("hiring_signals", []),
                contacts=[
                    BuyerContactCandidate(
                        email=b_data["kp_email"],
                        email_category="corporate_biz",
                        smtp_status="VALID",
                        source_url=f"https://{b_data['company_domain']}/contact",
                        outreach_allowed=True,
                        outreach_reason="Allowed",
                    )
                ],
                inferred_country=b_data.get("inferred_country", "US"),
                jurisdiction=b_data.get("jurisdiction", "US_CANSPAM"),
                jurisdiction_conf=float(b_data.get("jurisdiction_conf", 0.9)),
            )

            draft, trace = await run_sdr_draft_agent(
                ontology=ontology,
                factory_entity_id=factory_ent.id,
                factory_kb=kb,
                account_entity_id=acc.id,
                buyer_profile=buyer,
                settings=Settings(),
                prompt_version=prompt_version,
                llm_driver=llm_driver,
            )

            rep = AssertionKernel(ontology).evaluate_outbound(
                AssertionContext(
                    factory_entity_id=factory_ent.id,
                    account_entity_id=acc.id,
                    target_email=draft.target_email,
                    smtp_status="VALID",
                    jurisdiction=buyer.jurisdiction,
                    jurisdiction_conf=buyer.jurisdiction_conf,
                    mail_gateway=b_data.get("mail_gateway", "unknown"),
                    subject=draft.subject,
                    body=draft.body,
                    require_compliance_footer=True,
                )
            )
            cliche_free = not contains_ai_cliches(f"{draft.subject}\n{draft.body}")
            score = 0.0
            score += 0.5 if rep.passed else 0.0
            score += 0.25 if cliche_free else 0.0
            score += 0.25 if draft.word_count <= 140 else 0.0

            results.append(
                EvalCaseResult(
                    case_id=case["case_id"],
                    passed=rep.passed and cliche_free,
                    score=round(score, 2),
                    repair_attempts=trace.repair_attempts if trace else 0,
                    tool_calls=trace.tool_calls if trace else [],
                    violations=[v.message for v in rep.violations],
                )
            )
        finally:
            store.close()

    total = len(results)
    passed = sum(1 for r in results if r.passed)
    return EvalReport(
        prompt_version=prompt_version,
        total_cases=total,
        passed_cases=passed,
        pass_rate=round(passed / total, 4) if total else 0.0,
        avg_score=round(sum(r.score for r in results) / total, 4) if total else 0.0,
        results=results,
    )

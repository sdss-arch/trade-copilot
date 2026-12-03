"""Tests for ConfigurableAgentRunner, Tool Sandbox, Self-Repair, Eval Harness & Prompt Tuning."""

import json
import unittest

from app.core.config import Settings
from app.kernel.agent import (
    LlmChatDriver,
    LlmMessageResponse,
    compute_human_edit_ratio,
    record_prompt_calibration,
)
from app.kernel.eval_harness import run_agent_eval
from app.kernel.ontology import OntologyService
from app.kernel.storage import KernelStore
from app.schemas.b2b import BuyerCompanyProfile, BuyerContactCandidate, FactoryKnowledgeBase
from app.track_a.factory_registry import register_factory_dna
from app.track_a.sdr_agent import run_sdr_draft_agent


class _ScriptedAgentDriver(LlmChatDriver):
    """Simulates tool calls -> hallucinated/cliché first draft -> self-repaired compliant draft."""

    def __init__(self) -> None:
        self.turn = 0

    async def complete(self, *, model, temperature, messages, tools=None) -> LlmMessageResponse:
        self.turn += 1
        if self.turn == 1:
            return LlmMessageResponse(
                tool_calls=[
                    {"id": "c1", "name": "get_factory_hard_facts", "arguments": {}},
                    {"id": "c2", "name": "get_buyer_intelligence", "arguments": {}},
                    {"id": "c3", "name": "unauthorized_shell", "arguments": {}},
                ]
            )
        if self.turn == 2:
            # First draft violates FactoryFactAssertion (CE) + AntiClicheAssertion
            return LlmMessageResponse(
                content=json.dumps(
                    {
                        "subject": "Hope this email finds you well",
                        "body": "We have CE certification and supply DIN 933 bolts.",
                    }
                )
            )
        # Turn 3: Agent fixes violations using facts learned from tools
        return LlmMessageResponse(
            content=json.dumps(
                {
                    "subject": "DIN 933 backup spec sheet — Acme Hydraulics",
                    "body": (
                        "Hi Acme Hydraulics team,\n\n"
                        "Noticed your focus on hydraulic valves. With single-supplier exposure rising, "
                        "we hold DIN 933 tolerances in SUS304 with ISO 9001 quality control.\n\n"
                        "Open to reviewing a tolerance comparison sheet?"
                    ),
                }
            )
        )


class TestAgentRuntimeAndEval(unittest.IsolatedAsyncioTestCase):
    async def test_agent_tool_sandbox_and_assertion_self_repair(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        kb = FactoryKnowledgeBase(
            factory_name="Ningbo Precision Fasteners Co.",
            materials=["SUS304"],
            standards=["DIN 933"],
            certifications=["ISO 9001"],
        )
        factory_ent = register_factory_dna(ont, kb)
        acc = ont.upsert_entity("account", "acme-hydraulics.example")
        ont.record_signal(acc.id, "SINGLE_SUPPLIER_RISK", {"share": 0.9}, signal_strength=0.9)

        buyer = BuyerCompanyProfile(
            company_domain="acme-hydraulics.example",
            company_name="Acme Hydraulics",
            website_url="https://acme-hydraulics.example",
            product_signals=["hydraulic", "valve"],
            contacts=[
                BuyerContactCandidate(
                    email="j.miller@acme-hydraulics.example",
                    email_category="corporate_biz",
                    smtp_status="VALID",
                    source_url="https://acme-hydraulics.example/contact",
                    outreach_allowed=True,
                    outreach_reason="Allowed",
                )
            ],
            inferred_country="US",
            jurisdiction="US_CANSPAM",
            jurisdiction_conf=0.9,
        )

        driver = _ScriptedAgentDriver()
        draft, trace = await run_sdr_draft_agent(
            ontology=ont,
            factory_entity_id=factory_ent.id,
            factory_kb=kb,
            account_entity_id=acc.id,
            buyer_profile=buyer,
            settings=Settings(),
            prompt_version="sdr_v1_engineer",
            llm_driver=driver,
        )

        self.assertIsNotNone(trace)
        assert trace is not None
        self.assertTrue(trace.passed_validation)
        self.assertEqual(trace.repair_attempts, 1)
        self.assertIn("get_factory_hard_facts", trace.tool_calls)
        self.assertIn("get_buyer_intelligence", trace.tool_calls)
        self.assertTrue(any("CE" in v for v in trace.violations_encountered))
        self.assertTrue(any("Banned AI clichés" in v for v in trace.violations_encountered))
        self.assertIn("DIN 933", draft.body)
        self.assertIn("unsubscribe", draft.body.lower())

        # Prompt calibration telemetry
        self.assertEqual(compute_human_edit_ratio(draft.body, None), 0.0)
        edit_ratio = compute_human_edit_ratio(draft.body, draft.body.replace("Open to", "Would you like"))
        self.assertGreater(edit_ratio, 0.0)
        record_prompt_calibration(ont, factory_ent.id, "sdr_v1_engineer", approved=True, edit_ratio=edit_ratio)
        proc = ont.get_facts(factory_ent.id, memory_kind="PROCEDURAL")
        self.assertEqual(len(proc), 1)
        self.assertEqual(json.loads(proc[0].fact_value)["approved"], 1)
        store.close()

    async def test_offline_golden_agent_eval_harness(self) -> None:
        report = await run_agent_eval(prompt_version="sdr_v1_engineer")
        self.assertEqual(report.total_cases, 3)
        self.assertEqual(report.passed_cases, 3)
        self.assertEqual(report.pass_rate, 1.0)
        self.assertEqual(report.avg_score, 1.0)


if __name__ == "__main__":
    unittest.main()

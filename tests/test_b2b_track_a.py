"""End-to-end Track A workflow tests (B2B Acquisition + RFQ Triage) and RFQ parser checks."""

from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

import httpx

from app.core.config import Settings
from app.kernel.ontology import OntologyService
from app.kernel.storage import KernelStore
from app.kernel.workflow import DurableWorkflowEngine
from app.schemas.b2b import FactoryCaseStudy, FactoryKnowledgeBase
from app.services.email_verifier import NoopEmailVerifier
from app.services.rfq_parser import parse_rfq_text
from app.track_a.dns_probe import DnsMxProbe
from app.track_a.factory_registry import register_factory_dna
from app.track_a.trade_signals import ShipmentRecord, TradeSignalAnalyzer
from app.track_a.workflows import register_track_a_workflows


class _GoogleMxProbe(DnsMxProbe):
    async def lookup_mx(self, domain: str) -> list[str]:
        return ["aspmx.l.google.com"]


class TestB2BTrackAWorkflows(unittest.IsolatedAsyncioTestCase):
    async def test_e2e_a_tier_acquisition_workflow_interrupt_resume_and_timer(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        eng = DurableWorkflowEngine(store)
        settings = Settings()

        factory_kb = FactoryKnowledgeBase(
            factory_name="Ningbo Precision Fasteners Co.",
            sender_name="Leo",
            product_lines=["SUS304/316L hex bolts"],
            materials=["SUS304", "316L"],
            standards=["DIN 933", "ASTM A193"],
            certifications=["ISO 9001", "IATF 16949"],
            standard_lead_time_days=30,
            case_studies=[
                FactoryCaseStudy(
                    region="North American",
                    industry="heavy hydraulic equipment",
                    improvement_summary="720h salt-spray corrosion resistance at 12% lower landed cost",
                )
            ],
        )
        factory_ent = register_factory_dna(ont, factory_kb)

        # Pre-seed customs shipment risk so account enters as A-tier
        ref = datetime.now(timezone.utc)
        TradeSignalAnalyzer(ont).ingest_shipments(
            [
                ShipmentRecord(
                    importer_domain="acme-hydraulics.example",
                    importer_name="Acme Hydraulics",
                    supplier_name="Single Factory",
                    hs_code="731815",
                    shipment_date=ref - timedelta(days=120),
                    quantity=10,
                ),
                ShipmentRecord(
                    importer_domain="acme-hydraulics.example",
                    importer_name="Acme Hydraulics",
                    supplier_name="Single Factory",
                    hs_code="731815",
                    shipment_date=ref - timedelta(days=110),
                    quantity=10,
                ),
                ShipmentRecord(
                    importer_domain="acme-hydraulics.example",
                    importer_name="Acme Hydraulics",
                    supplier_name="Single Factory",
                    hs_code="731815",
                    shipment_date=ref - timedelta(days=10),
                    quantity=2,
                ),
            ],
            reference_date=ref,
        )

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if url == "https://acme-hydraulics.example":
                return httpx.Response(
                    200,
                    text="""
                    <html>
                      <head><title>Acme Hydraulics | Industrial Valves</title></head>
                      <body>
                        <p>Houston, Texas distributor of hydraulic valve & CNC fasteners.</p>
                        <a href="/contact">Contact</a>
                      </body>
                    </html>
                    """,
                )
            if url == "https://acme-hydraulics.example/contact":
                return httpx.Response(
                    200,
                    text='<html><body><a href="mailto:j.miller@acme-hydraulics.example">Purchasing</a></body></html>',
                )
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)
        orig_client = httpx.AsyncClient

        def patched_client(*args, **kwargs):
            kwargs["transport"] = transport
            kwargs.pop("proxy", None)
            return orig_client(*args, **kwargs)

        register_track_a_workflows(
            eng, ont, settings, NoopEmailVerifier(), dns_probe=_GoogleMxProbe()
        )

        with patch("httpx.AsyncClient", side_effect=patched_client):
            run = await eng.start(
                "b2b_account_acquisition",
                subject_entity_id=None,
                initial_state={
                    "company_domain": "acme-hydraulics.example",
                    "website_url": "https://acme-hydraulics.example",
                    "factory_entity_id": factory_ent.id,
                    "followup_days": 7,
                },
            )

        self.assertEqual(run.status, "WAITING_HUMAN")
        self.assertEqual(run.required_action, "APPROVE_OUTREACH")
        self.assertTrue(run.state["draft"]["physical_sample_box_recommended"])
        self.assertTrue(run.state["assertion_report"]["passed"])
        self.assertIn("SINGLE_SUPPLIER_RISK", run.state["active_signals"])

        # Human approves outreach -> dispatches and enters SleepUntil
        run2 = await eng.send_signal(run.run_id, "HUMAN_APPROVED", {})
        self.assertEqual(run2.status, "WAITING_TIMER")
        self.assertIsNotNone(run2.state.get("dispatched_at"))

        # Timer ticks 8 days later -> followup ready & COMPLETED
        woken = await eng.tick_due_timers(now=datetime.now(timezone.utc) + timedelta(days=8))
        self.assertEqual(len(woken), 1)
        self.assertEqual(woken[0].status, "COMPLETED")
        self.assertTrue(woken[0].state["followup_ready"])
        store.close()

    async def test_e2e_rfq_triage_workflow_and_spec_parser(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        eng = DurableWorkflowEngine(store)
        factory_kb = FactoryKnowledgeBase(
            factory_name="Ningbo Precision Fasteners Co.",
            standard_lead_time_days=30,
        )
        factory_ent = register_factory_dna(ont, factory_kb)
        register_track_a_workflows(eng, ont, Settings(), NoopEmailVerifier())

        raw_rfq = """
        Subject: RFQ - Custom Stainless Steel Hex Flange Bolt
        Please quote 10,000 pcs per DIN 933 and ASTM A193.
        Dimensions: M12x50, flange thickness 0.5 inch, tolerance ±0.02mm.
        Terms: DDP within 15 days.
        """
        breakdown = parse_rfq_text(raw_rfq, factory=factory_kb)
        self.assertIn('0.5" ≈ 12.7 mm', breakdown.inch_to_mm_hints)
        self.assertIn("DIN 933", breakdown.standards)

        run = await eng.start(
            "rfq_triage",
            subject_entity_id=None,
            initial_state={"raw_text": raw_rfq, "factory_entity_id": factory_ent.id},
        )
        self.assertEqual(run.status, "WAITING_HUMAN")
        self.assertEqual(run.required_action, "CONFIRM_QUOTATION_TERMS")

        done = await eng.send_signal(
            run.run_id,
            "CONFIRM_QUOTATION_TERMS",
            {"unit_price_usd": 0.42, "payment_terms": "30% T/T deposit", "confirmed_lead_time_days": 25},
        )
        self.assertEqual(done.status, "COMPLETED")
        self.assertIn("USD 0.42/pc", done.state["final_quotation_reply"])
        store.close()


if __name__ == "__main__":
    unittest.main()

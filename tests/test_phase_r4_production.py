"""Phase R4 tests: ESP dispatch, domain circuit breaker, webhooks, VLM RFQ drawings & vector memory."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from app.core.config import Settings
from app.kernel.ontology import OntologyService
from app.kernel.postgres_store import VectorMemoryService
from app.kernel.storage import KernelStore
from app.kernel.workflow import DurableWorkflowEngine, SleepUntil
from app.schemas.b2b import FactoryKnowledgeBase
from app.services.email_classifier import hash_email
from app.services.email_verifier import NoopEmailVerifier
from app.track_a.dns_probe import DnsMxProbe
from app.track_a.esp_adapter import (
    DomainHealthManager,
    EspClient,
    EspDispatchResult,
    EspWebhookEvent,
    EspWebhookProcessor,
)
from app.track_a.factory_registry import register_factory_dna
from app.track_a.vlm_rfq import VlmDrawingExtraction, VlmDrawingExtractor
from app.track_a.worker import run_scheduler_tick
from app.track_a.workflows import register_track_a_workflows


class _SpyEspClient(EspClient):
    def __init__(self) -> None:
        self.dispatched: list[dict] = []
        self.paused_campaigns: list[str] = []

    async def dispatch_lead(self, *, campaign_id, from_domain, to_email, subject, body):
        self.dispatched.append(
            {"campaign_id": campaign_id, "from_domain": from_domain, "to_email": to_email}
        )
        return EspDispatchResult(accepted=True, provider="spy", external_id="spy-1")

    async def pause_campaign(self, campaign_id: str) -> bool:
        self.paused_campaigns.append(campaign_id)
        return True


class _StubVlmExtractor(VlmDrawingExtractor):
    async def extract_from_images(self, images: list[bytes]) -> VlmDrawingExtraction:
        return VlmDrawingExtraction(
            product_name="Precision Hydraulic Shaft",
            materials=["316L"],
            dimensions_and_tolerances=["OD 12.5 ±0.01mm"],
            surface_treatments=["passivation"],
            standards=["DIN 933"],
            gd_and_t_notes=["Concentricity 0.02mm", "Ra 0.8"],
        )


class _StubMx(DnsMxProbe):
    async def lookup_mx(self, domain: str) -> list[str]:
        return ["aspmx.l.google.com"]


class TestPhaseR4Production(unittest.IsolatedAsyncioTestCase):
    async def test_domain_pool_isolation_circuit_breaker_and_webhook_cancellation(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        eng = DurableWorkflowEngine(store)
        dh = DomainHealthManager(store, ont)
        esp = _SpyEspClient()

        # Register warmup domain (cap clamped to <=40) and mature domain
        warmup = dh.register_domain("warmup-outreach.com", pool_tier="new_warmup", daily_limit=99)
        self.assertEqual(warmup["daily_limit"], 40)
        dh.register_domain("aged-outreach.com", pool_tier="mature_aged", daily_limit=50)

        # Catch-all inferred emails MUST route only to mature_aged pool
        picked_mature = dh.select_domain_for_send(requires_mature_pool=True)
        self.assertEqual(picked_mature["domain"], "aged-outreach.com")

        # Simulate 10 sends on warmup-outreach.com
        for _ in range(10):
            dh.record_send("warmup-outreach.com")

        # Seed buyer account with an active sleeping workflow
        acc = ont.upsert_entity("account", "acme-valve.example", display_name="Acme Valve")
        from app.kernel.workflow import Complete, WorkflowDefinition

        async def sleep_node(state: dict):
            return SleepUntil(
                wake_at=datetime.now(timezone.utc) + timedelta(days=5),
                resume_node="done_node",
                state=state,
            )

        async def done_node(state: dict):
            return Complete(state=state)

        eng.register(WorkflowDefinition("nurture", "sleep_node", {"sleep_node": sleep_node, "done_node": done_node}))
        run = await eng.start("nurture", acc.id, {})
        self.assertEqual(run.status, "WAITING_TIMER")

        # Deliver SPAM_COMPLAINT webhook -> suppresses hash, cancels workflow, trips breaker & pauses ESP
        processor = EspWebhookProcessor(ont, eng, dh, esp)
        res = await processor.handle_event(
            EspWebhookEvent(
                provider="instantly",
                event_id="evt-999",
                event_type="SPAM_COMPLAINT",
                recipient_email="buyer@acme-valve.example",
                sending_domain="warmup-outreach.com",
                campaign_id="camp-123",
            )
        )
        self.assertEqual(res["status"], "processed")
        self.assertEqual(res["cancelled_workflows"], 1)
        self.assertTrue(res["circuit_tripped"])
        self.assertEqual(esp.paused_campaigns, ["camp-123"])
        self.assertEqual(dh.get_domain("warmup-outreach.com")["status"], "TRIPPED")
        self.assertTrue(ont.is_suppressed(hash_email("buyer@acme-valve.example")))
        self.assertEqual(eng.get_run(run.run_id).status, "CANCELLED")  # type: ignore[union-attr]

        # Duplicate webhook event_id must be idempotently ignored
        dup = await processor.handle_event(
            EspWebhookEvent(
                provider="instantly",
                event_id="evt-999",
                event_type="SPAM_COMPLAINT",
                recipient_email="buyer@acme-valve.example",
                sending_domain="warmup-outreach.com",
                campaign_id="camp-123",
            )
        )
        self.assertEqual(dup["status"], "duplicate_ignored")
        store.close()

    async def test_vlm_scanned_drawing_rfq_workflow(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        eng = DurableWorkflowEngine(store)
        factory = register_factory_dna(
            ont, FactoryKnowledgeBase(factory_name="Precision Bolt Works", standard_lead_time_days=30)
        )
        register_track_a_workflows(
            eng,
            ont,
            Settings(),
            NoopEmailVerifier(),
            vlm_extractor=_StubVlmExtractor(),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = Path(tmpdir) / "shaft_drawing.png"
            Image.new("RGB", (64, 64), color=(255, 255, 255)).save(img_path)

            run = await eng.start(
                "rfq_triage",
                None,
                {"file_path": str(img_path), "factory_entity_id": factory.id},
            )
            self.assertEqual(run.status, "WAITING_HUMAN")
            bd = run.state["rfq_breakdown"]
            self.assertEqual(bd["product_name"], "Precision Hydraulic Shaft")
            self.assertIn("316L", bd["materials"])
            self.assertIn("OD 12.5 ±0.01mm", bd["dimensions_and_tolerances"])
            self.assertTrue(
                any("Concentricity 0.02mm" in w for w in bd["missing_info_warnings"])
            )

            done = await eng.send_signal(
                run.run_id,
                "CONFIRM_QUOTATION_TERMS",
                {"unit_price_usd": 4.85, "confirmed_lead_time_days": 20},
            )
            self.assertEqual(done.status, "COMPLETED")
            self.assertIn("USD 4.85/pc", done.state["final_quotation_reply"])
        store.close()

    async def test_vector_memory_and_workflow_esp_dispatch_and_scheduler_tick(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        eng = DurableWorkflowEngine(store)
        dh = DomainHealthManager(store, ont)
        esp = _SpyEspClient()
        dh.register_domain("send1.brand.com", pool_tier="new_warmup", daily_limit=30)

        factory = register_factory_dna(
            ont,
            FactoryKnowledgeBase(
                factory_name="Hydraulic Seals Factory",
                product_lines=["CNC hydraulic valve fittings"],
                materials=["SUS304", "316L"],
                standards=["DIN 933"],
                certifications=["ISO 9001"],
            ),
        )
        other = ont.upsert_entity("factory_line", "textile_mill", display_name="Textile Mill")
        vec_mem = VectorMemoryService(store)
        vec_mem.upsert_chunk(factory.id, "cap", "CNC hydraulic valve fittings stainless steel DIN 933")
        vec_mem.upsert_chunk(other.id, "cap", "cotton yarn knitting apparel fabric")

        hits = vec_mem.search_similar("hydraulic valve CNC stainless", entity_type="factory_line", top_k=2)
        self.assertEqual(hits[0]["entity_id"], factory.id)
        self.assertGreater(hits[0]["similarity"], hits[1]["similarity"])

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == "https://buyer-ind.com":
                return httpx.Response(
                    200,
                    text="<html><head><title>Buyer Ind</title></head><body>Texas hydraulic CNC distributor. <a href='/contact'>Contact</a></body></html>",
                )
            if str(request.url) == "https://buyer-ind.com/contact":
                return httpx.Response(
                    200,
                    text="<html><body><a href='mailto:p.lee@buyer-ind.com'>Procurement</a></body></html>",
                )
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)
        orig_client = httpx.AsyncClient

        def patched_client(*args, **kwargs):
            kwargs["transport"] = transport
            kwargs.pop("proxy", None)
            return orig_client(*args, **kwargs)

        register_track_a_workflows(
            eng,
            ont,
            Settings(esp_campaign_id="camp-prod"),
            NoopEmailVerifier(),
            dns_probe=_StubMx(),
            domain_health=dh,
            esp_client=esp,
        )

        with patch("httpx.AsyncClient", side_effect=patched_client):
            run = await eng.start(
                "b2b_account_acquisition",
                None,
                {
                    "company_domain": "buyer-ind.com",
                    "website_url": "https://buyer-ind.com",
                    "factory_entity_id": factory.id,
                    "followup_days": 5,
                },
            )

        self.assertEqual(run.status, "WAITING_HUMAN")
        run2 = await eng.send_signal(run.run_id, "HUMAN_APPROVED", {})
        self.assertEqual(run2.status, "WAITING_TIMER")
        self.assertEqual(run2.state["dispatched_from_domain"], "send1.brand.com")
        self.assertEqual(len(esp.dispatched), 1)
        self.assertEqual(dh.get_domain("send1.brand.com")["sent_today"], 1)

        tick_res = await run_scheduler_tick(eng, now=datetime.now(timezone.utc) + timedelta(days=6))
        self.assertEqual(tick_res["woken_count"], 1)
        self.assertEqual(tick_res["completed_count"], 1)
        store.close()


if __name__ == "__main__":
    unittest.main()

"""Tests for vector PDF rendering, dynamic compliance footers, HMAC/API auth, and FACTORY_EVENT loop."""

from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import tempfile
import unittest

from PIL import Image
from pypdf import PdfWriter

from app.core.config import Settings
from app.core.security import compute_hmac_sha256, verify_admin_token, verify_hmac_signature
from app.kernel.assertions import AssertionContext, AssertionKernel
from app.kernel.ontology import OntologyService
from app.kernel.storage import KernelStore
from app.kernel.workflow import DurableWorkflowEngine
from app.schemas.b2b import FactoryKnowledgeBase
from app.services.compliance_footer import render_compliance_footer
from app.services.document_reader import PdfPageRenderer, inspect_pdf_bytes
from app.services.email_verifier import NoopEmailVerifier
from app.track_a.esp_adapter import (
    DomainHealthManager,
    EspClient,
    EspDispatchResult,
    EspWebhookEvent,
    EspWebhookProcessor,
)
from app.track_a.factory_registry import register_factory_dna
from app.track_a.nurture_and_eval import (
    FactoryEventReactor,
    FactoryEventRequest,
    ProceduralEvalTracker,
)
from app.track_a.vlm_rfq import VlmDrawingExtraction, VlmDrawingExtractor, parse_rfq_artifact
from app.track_a.workflows import register_track_a_workflows


class _StubPdfRenderer(PdfPageRenderer):
    def render_pages_to_png(
        self, pdf_bytes: bytes, max_pages: int = 3, scale: float = 2.0
    ) -> list[bytes]:
        buf = BytesIO()
        Image.new("RGB", (32, 32), color=(240, 240, 240)).save(buf, format="PNG")
        return [buf.getvalue()]


class _StubVlm(VlmDrawingExtractor):
    async def extract_from_images(self, images: list[bytes]) -> VlmDrawingExtraction:
        return VlmDrawingExtraction(
            product_name="Vector CAD Flange",
            materials=["SUS304"],
            dimensions_and_tolerances=["ID 40.0 +0.02/-0.00 mm"],
            standards=["DIN 2576"],
            gd_and_t_notes=["Flatness 0.05mm"],
        )


class _SpyEsp(EspClient):
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def dispatch_lead(self, *, campaign_id, from_domain, to_email, subject, body):
        self.sent.append({"from_domain": from_domain, "to_email": to_email, "body": body})
        return EspDispatchResult(accepted=True, provider="spy", external_id="e1")

    async def pause_campaign(self, campaign_id: str) -> bool:
        return True


def _blank_vector_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


class TestSecurityFooterVectorAndNurture(unittest.IsolatedAsyncioTestCase):
    async def test_vector_only_pdf_rasterization_and_vlm_fallback(self) -> None:
        pdf_bytes = _blank_vector_pdf_bytes()

        # Without renderer (auto_render=False): marks vector_only and leaves image list empty
        no_render = inspect_pdf_bytes(pdf_bytes, renderer=None, auto_render=False)
        self.assertTrue(no_render.is_vector_only_pdf)
        self.assertEqual(no_render.image_bytes_list, [])

        # With live pypdfium2 auto-renderer: renders real PNG bytes from vector PDF
        auto_rendered = inspect_pdf_bytes(pdf_bytes, auto_render=True)
        self.assertTrue(auto_rendered.is_vector_only_pdf)
        self.assertEqual(len(auto_rendered.image_bytes_list), 1)
        self.assertTrue(auto_rendered.image_bytes_list[0].startswith(b"\x89PNG"))

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "cad_vector.pdf"
            pdf_path.write_bytes(pdf_bytes)

            bd = await parse_rfq_artifact(
                file_path=pdf_path,
                vlm_extractor=_StubVlm(),
                pdf_renderer=_StubPdfRenderer(),
            )
            self.assertEqual(bd.product_name, "Vector CAD Flange")
            self.assertIn("SUS304", bd.materials)
            self.assertIn("ID 40.0 +0.02/-0.00 mm", bd.dimensions_and_tolerances)
            self.assertTrue(any("Flatness 0.05mm" in w for w in bd.missing_info_warnings))

    def test_hmac_verification_admin_auth_and_compliance_footer(self) -> None:
        payload = b'{"event_type":"REPLIED"}'
        secret = "whsec_test_123"
        sig = compute_hmac_sha256(payload, secret)

        self.assertTrue(verify_hmac_signature(payload, f"sha256={sig}", secret))
        self.assertTrue(verify_hmac_signature(payload, sig, secret))
        self.assertFalse(verify_hmac_signature(payload, "deadbeef", secret))
        self.assertFalse(verify_hmac_signature(payload, None, secret))
        self.assertTrue(verify_hmac_signature(payload, None, None))

        self.assertTrue(verify_admin_token("adm_key", None, "adm_key"))
        self.assertTrue(verify_admin_token(None, "Bearer adm_key", "adm_key"))
        self.assertFalse(verify_admin_token("wrong", None, "adm_key"))
        self.assertFalse(verify_admin_token(None, None, "adm_key"))

        store = KernelStore(":memory:")
        ont = OntologyService(store)
        assertions = AssertionKernel(ont)

        eu_footer = render_compliance_footer(
            jurisdiction="EU_UK_GDPR",
            factory_name="Ningbo Precision Co.",
            physical_address="No. 88 Beilun Rd, Ningbo",
            source_url="https://buyer.de/contact",
            privacy_policy_url="https://factory.com/privacy",
        )
        self.assertIn("GDPR Art. 14 Notice", eu_footer)
        self.assertIn("https://buyer.de/contact", eu_footer)

        # Missing footer fails ComplianceFooterAssertion
        missing = assertions.evaluate_outbound(
            AssertionContext(
                target_email="hans@buyer.de",
                smtp_status="VALID",
                jurisdiction="EU_UK_GDPR",
                jurisdiction_conf=0.9,
                subject="Bolt quote",
                body="Short clean body without footer.",
                require_compliance_footer=True,
            )
        )
        self.assertIn("ComplianceFooterAssertion", {v.rule for v in missing.violations})

        # With EU GDPR footer passes cleanly
        ok = assertions.evaluate_outbound(
            AssertionContext(
                target_email="hans@buyer.de",
                smtp_status="VALID",
                jurisdiction="EU_UK_GDPR",
                jurisdiction_conf=0.9,
                subject="Bolt quote",
                body=f"Short clean body.{eu_footer}",
                require_compliance_footer=True,
            )
        )
        self.assertTrue(ok.passed)
        store.close()

    async def test_factory_event_dormant_reactivation_and_procedural_eval(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        eng = DurableWorkflowEngine(store)
        dh = DomainHealthManager(store, ont)
        esp = _SpyEsp()
        dh.register_domain("outreach1.factory.com", pool_tier="new_warmup", daily_limit=30)

        factory = register_factory_dna(
            ont,
            FactoryKnowledgeBase(
                factory_name="Ningbo Precision Fasteners Co.",
                materials=["SUS304", "316L"],
                standards=["DIN 933"],
                certifications=["ISO 9001"],
            ),
        )
        register_track_a_workflows(
            eng, ont, Settings(), NoopEmailVerifier(), domain_health=dh, esp_client=esp
        )

        now = datetime.now(timezone.utc)

        # Account 1: Dormant (contacted 45 days ago) + SINGLE_SUPPLIER_RISK -> ELIGIBLE
        acc1 = ont.upsert_entity(
            "account",
            "dormantbuyer.com",
            display_name="Dormant Buyer",
            attributes={"inferred_country": "US", "jurisdiction": "US_CANSPAM", "jurisdiction_conf": 0.9},
        )
        ont.put_fact(acc1.id, "HARD_FACT", "kp_email:j.smith@dormantbuyer.com", "j.smith@dormantbuyer.com")
        ont.put_fact(acc1.id, "EPISODIC", "last_outreach_sent_at", (now - timedelta(days=45)).isoformat())
        ont.record_signal(acc1.id, "SINGLE_SUPPLIER_RISK", {"share": 0.9}, signal_strength=0.9)

        # Account 2: Contacted 5 days ago -> NOT DORMANT YET (must skip)
        acc2 = ont.upsert_entity(
            "account",
            "recentbuyer.com",
            attributes={"inferred_country": "US", "jurisdiction": "US_CANSPAM", "jurisdiction_conf": 0.9},
        )
        ont.put_fact(acc2.id, "HARD_FACT", "kp_email:k.lee@recentbuyer.com", "k.lee@recentbuyer.com")
        ont.put_fact(acc2.id, "EPISODIC", "last_outreach_sent_at", (now - timedelta(days=5)).isoformat())

        # Account 3: Dormant but already replied -> TERMINAL SIGNAL (must skip)
        acc3 = ont.upsert_entity(
            "account",
            "repliedbuyer.com",
            attributes={"inferred_country": "US", "jurisdiction": "US_CANSPAM", "jurisdiction_conf": 0.9},
        )
        ont.put_fact(acc3.id, "HARD_FACT", "kp_email:m.chen@repliedbuyer.com", "m.chen@repliedbuyer.com")
        ont.put_fact(acc3.id, "EPISODIC", "last_outreach_sent_at", (now - timedelta(days=50)).isoformat())
        ont.record_signal(acc3.id, "EMAIL_REPLIED", {"reply": "Send catalog"}, signal_strength=1.0)

        reactor = FactoryEventReactor(store, ont, eng, Settings())
        res = await reactor.trigger_event(
            FactoryEventRequest(
                factory_name="Ningbo Precision Fasteners Co.",
                event_type="RAW_MATERIAL_PRICE_DROP",
                event_summary="SUS304 wire rod cost dropped 7%, cutting M12 bolt pricing by 4.5%",
                target_countries=["US"],
                min_dormant_days=30,
            ),
            now=now,
        )

        self.assertEqual(len(res.workflows_started), 1)
        self.assertEqual(res.skipped_reasons.get("not_dormant_yet"), 1)
        self.assertEqual(res.skipped_reasons.get("terminal_signal"), 1)

        run_id = res.workflows_started[0]
        run = eng.get_run(run_id)
        self.assertIsNotNone(run)
        self.assertEqual(run.status, "WAITING_HUMAN")  # type: ignore[union-attr]
        self.assertEqual(run.required_action, "APPROVE_REACTIVATION")  # type: ignore[union-attr]
        self.assertIn("SUS304 wire rod cost dropped 7%", run.state["draft"]["body"])  # type: ignore[union-attr]
        self.assertIn("unsubscribe", run.state["draft"]["body"].lower())  # type: ignore[union-attr]

        # Human approves reactivation -> dispatches via ESP & records SENT procedural telemetry
        run2 = await eng.send_signal(run_id, "HUMAN_APPROVED", {})
        self.assertEqual(run2.status, "WAITING_TIMER")
        self.assertEqual(len(esp.sent), 1)

        # Simulate buyer reply webhook -> cancels sleep & updates PROCEDURAL reply rate
        processor = EspWebhookProcessor(ont, eng, dh, esp)
        await processor.handle_event(
            EspWebhookEvent(
                provider="instantly",
                event_id="evt-react-1",
                event_type="REPLIED",
                recipient_email="j.smith@dormantbuyer.com",
                sending_domain="outreach1.factory.com",
                account_domain="dormantbuyer.com",
            )
        )
        leaderboard = ProceduralEvalTracker(store, ont).get_signal_conversion_stats()
        single_sup_row = next(r for r in leaderboard if r["signal_type"] == "SINGLE_SUPPLIER_RISK")
        self.assertEqual(single_sup_row["sent"], 1)
        self.assertEqual(single_sup_row["replied"], 1)
        self.assertEqual(single_sup_row["reply_rate"], 1.0)
        store.close()


if __name__ == "__main__":
    unittest.main()

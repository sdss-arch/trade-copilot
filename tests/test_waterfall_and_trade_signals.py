"""Tests for Kernel 2 WaterfallEngine, DomainEmailPermutator, MX Gateway & TradeSignalAnalyzer."""

from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

import httpx

from app.kernel.ontology import OntologyService
from app.kernel.storage import KernelStore
from app.kernel.waterfall import WaterfallContext, WaterfallEngine
from app.services.email_verifier import EmailVerifier, NoopEmailVerifier
from app.track_a.dns_probe import DnsMxProbe, DomainEmailPermutator, classify_mail_gateway
from app.track_a.trade_signals import ShipmentRecord, TradeSignalAnalyzer
from app.track_a.waterfall_steps import (
    CacheFactStep,
    DnsGatewayStep,
    HumanFormEscalationStep,
    KpEmailVerificationGate,
    PatternPermutationStep,
    WebsiteCrawlStep,
)


class _StubMxProbe(DnsMxProbe):
    def __init__(self, hosts: list[str]) -> None:
        self.hosts = hosts

    async def lookup_mx(self, domain: str) -> list[str]:
        return self.hosts


class _SelectiveVerifier(EmailVerifier):
    def __init__(self, valid_set: set[str]) -> None:
        self.valid_set = valid_set

    async def verify(self, email: str) -> str:
        return "VALID" if email.lower() in self.valid_set else "INVALID"


class TestWaterfallAndTradeSignals(unittest.IsolatedAsyncioTestCase):
    async def test_waterfall_dead_domain_aborts_before_crawl(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        engine = WaterfallEngine(
            steps=[
                CacheFactStep(ont),
                DnsGatewayStep(_StubMxProbe([]), ont),
                WebsiteCrawlStep(ont),
                PatternPermutationStep(),
            ],
            gate=KpEmailVerificationGate(ont, NoopEmailVerifier()),
        )
        trace = await engine.run(
            WaterfallContext(domain="deadbuyer.invalid", website_url="https://deadbuyer.invalid")
        )
        self.assertIsNone(trace.verified_value)
        self.assertEqual(trace.steps_executed, ["dns_mx_gateway_probe"])
        self.assertEqual(trace.steps_skipped["company_website_crawl"], "run_condition_false")
        self.assertAlmostEqual(trace.total_cost_units, 0.1)
        store.close()

    async def test_waterfall_pattern_inference_and_second_run_cache_shortcircuit(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        acc = ont.upsert_entity("account", "acmemfg.example", display_name="Acme Mfg")

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if url == "https://acmemfg.example":
                return httpx.Response(
                    200,
                    text="""
                    <html>
                      <head><title>Acme Mfg | CNC Hydraulic Parts</title></head>
                      <body>
                        <p>Houston, Texas OEM hydraulic parts.</p>
                        <a href="/contact">Contact</a>
                      </body>
                    </html>
                    """,
                )
            if url == "https://acmemfg.example/contact":
                # Only info@ and an unrelated sales employee m.davis@ exist publicly
                return httpx.Response(
                    200,
                    text="""
                    <html><body>
                      <a href="mailto:info@acmemfg.example">General</a>
                      <p>Sales inquiries: m.davis@acmemfg.example</p>
                    </body></html>
                    """,
                )
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)
        orig_client = httpx.AsyncClient

        def patched_client(*args, **kwargs):
            kwargs["transport"] = transport
            kwargs.pop("proxy", None)
            return orig_client(*args, **kwargs)

        self.assertEqual(classify_mail_gateway(["mxa-001.gslb.pphosted.com"]), "proofpoint")
        self.assertEqual(
            DomainEmailPermutator.generate_candidates("Sarah Jenkins", "acmemfg.example", "{f}.{last}")[0],
            "s.jenkins@acmemfg.example",
        )

        verifier = _SelectiveVerifier({"s.jenkins@acmemfg.example"})
        engine = WaterfallEngine(
            steps=[
                CacheFactStep(ont),
                DnsGatewayStep(_StubMxProbe(["mxa-001.gslb.pphosted.com"]), ont),
                WebsiteCrawlStep(ont),
                PatternPermutationStep(),
                HumanFormEscalationStep(),
            ],
            gate=KpEmailVerificationGate(ont, verifier),
        )

        with patch("httpx.AsyncClient", side_effect=patched_client):
            # Run 1: Website crawl finds m.davis@ (rejected by verifier), infers {f}.{last},
            # then PatternPermutationStep generates s.jenkins@ which passes verifier!
            trace1 = await engine.run(
                WaterfallContext(
                    entity_id=acc.id,
                    domain="acmemfg.example",
                    website_url="https://acmemfg.example",
                    target_person_name="Sarah Jenkins",
                )
            )
            self.assertTrue(trace1.short_circuited)
            self.assertEqual(trace1.winning_step, "domain_pattern_permutator")
            self.assertEqual(trace1.verified_value["email"], "s.jenkins@acmemfg.example")

            # Run 2: Must short-circuit at CacheFactStep with 0.0 cost!
            trace2 = await engine.run(
                WaterfallContext(
                    entity_id=acc.id,
                    domain="acmemfg.example",
                    website_url="https://acmemfg.example",
                    target_person_name="Sarah Jenkins",
                )
            )
            self.assertEqual(trace2.winning_step, "cache_fact_lookup")
            self.assertEqual(trace2.total_cost_units, 0.0)
            self.assertEqual(trace2.steps_executed, ["cache_fact_lookup"])

        store.close()

    def test_trade_signal_analyzer_detects_single_supplier_and_drop(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        analyzer = TradeSignalAnalyzer(ont)

        ref = datetime(2026, 11, 20, tzinfo=timezone.utc)
        records = [
            # 4 prior shipments (120 days ago) from same single supplier
            ShipmentRecord(
                importer_domain="acme-hydraulics.example",
                importer_name="Acme Hydraulics Inc",
                supplier_name="Old Factory A",
                hs_code="731815",
                shipment_date=ref - timedelta(days=150),
                quantity=10.0,
            ),
            ShipmentRecord(
                importer_domain="acme-hydraulics.example",
                importer_name="Acme Hydraulics Inc",
                supplier_name="Old Factory A",
                hs_code="731815",
                shipment_date=ref - timedelta(days=130),
                quantity=10.0,
            ),
            ShipmentRecord(
                importer_domain="acme-hydraulics.example",
                importer_name="Acme Hydraulics Inc",
                supplier_name="Old Factory A",
                hs_code="731815",
                shipment_date=ref - timedelta(days=110),
                quantity=10.0,
            ),
            # Recent 90 days dropped sharply to quantity 2.0
            ShipmentRecord(
                importer_domain="acme-hydraulics.example",
                importer_name="Acme Hydraulics Inc",
                supplier_name="Old Factory A",
                hs_code="731815",
                shipment_date=ref - timedelta(days=20),
                quantity=2.0,
            ),
        ]
        summaries = analyzer.ingest_shipments(records, reference_date=ref)
        self.assertEqual(len(summaries), 1)
        s = summaries[0]
        self.assertEqual(s.priority_tier, "A")
        self.assertIn("SINGLE_SUPPLIER_RISK", s.signals_emitted)
        self.assertIn("SHIPMENT_DROP", s.signals_emitted)
        self.assertEqual(s.top_supplier_share, 1.0)
        self.assertEqual(len(ont.list_relations(s.account_entity_id, direction="incoming")), 1)
        store.close()


if __name__ == "__main__":
    unittest.main()

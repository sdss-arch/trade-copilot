"""Tests for Kernel 1, 3, and 4: Ontology, Ledger, Durable Crash/Resume & AssertionKernel."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from app.kernel.assertions import AssertionContext, AssertionKernel
from app.kernel.ontology import OntologyService
from app.kernel.storage import KernelStore
from app.kernel.workflow import (
    Complete,
    DurableWorkflowEngine,
    Interrupt,
    Next,
    SleepUntil,
    WorkflowDefinition,
)
from app.schemas.b2b import FactoryKnowledgeBase
from app.services.email_classifier import hash_email
from app.track_a.factory_registry import register_factory_dna


class TestKernelDurableAndAssertions(unittest.IsolatedAsyncioTestCase):
    async def test_crash_recovery_interrupt_signal_and_timer_wake(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = str(Path(tmpdir) / "durable_kernel.db")

            def register_sample(eng: DurableWorkflowEngine) -> None:
                async def step_one(state: dict):
                    return Interrupt(
                        reason="Wait for human approval",
                        required_action="APPROVE",
                        resume_node="step_two",
                        state={**state, "step1": True},
                    )

                async def step_two(state: dict):
                    wake = datetime.now(timezone.utc) + timedelta(days=3)
                    return SleepUntil(
                        wake_at=wake,
                        resume_node="step_three",
                        state={**state, "approved": state["_last_signal"]["name"]},
                    )

                async def step_three(state: dict):
                    return Complete(state={**state, "done": True})

                eng.register(
                    WorkflowDefinition(
                        name="sample_durable",
                        entry_node="step_one",
                        nodes={"step_one": step_one, "step_two": step_two, "step_three": step_three},
                    )
                )

            # Session 1: Start workflow -> pauses at WAITING_HUMAN
            store1 = KernelStore(db_path)
            ont1 = OntologyService(store1)
            acc = ont1.upsert_entity("account", "acme-ind.example", display_name="Acme Ind")
            eng1 = DurableWorkflowEngine(store1)
            register_sample(eng1)

            run1 = await eng1.start("sample_durable", acc.id, {"seed": 42})
            self.assertEqual(run1.status, "WAITING_HUMAN")
            self.assertEqual(run1.current_node, "step_two")
            store1.close()

            # Session 2: Simulate process crash & restart with fresh Store + Engine
            store2 = KernelStore(db_path)
            eng2 = DurableWorkflowEngine(store2)
            register_sample(eng2)

            run2 = await eng2.send_signal(run1.run_id, "HUMAN_APPROVED", {"by": "boss"})
            self.assertEqual(run2.status, "WAITING_TIMER")
            self.assertEqual(run2.state["approved"], "HUMAN_APPROVED")

            # Advance virtual clock past wake_at and tick timers
            future = datetime.now(timezone.utc) + timedelta(days=4)
            woken = await eng2.tick_due_timers(now=future)
            self.assertEqual(len(woken), 1)
            self.assertEqual(woken[0].status, "COMPLETED")
            self.assertTrue(woken[0].state["done"])
            self.assertEqual(len(eng2.list_checkpoints(run1.run_id)), 3)
            store2.close()

    async def test_ledger_idempotency_gdpr_erasure_and_atomic_cancel(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        eng = DurableWorkflowEngine(store)

        async def wait_node(state: dict):
            return Interrupt(
                reason="Wait",
                required_action="APPROVE",
                resume_node="wait_node",
                state=state,
            )

        eng.register(WorkflowDefinition("loop", "wait_node", {"wait_node": wait_node}))

        acc = ont.upsert_entity("account", "buyer.de", display_name="Buyer DE")
        _, created1 = ont.record_signal(
            acc.id, "SHIPMENT_DROP", {"drop": 0.6}, idempotency_key="drop:buyer.de:2026-11"
        )
        _, created2 = ont.record_signal(
            acc.id, "SHIPMENT_DROP", {"drop": 0.6}, idempotency_key="drop:buyer.de:2026-11"
        )
        self.assertTrue(created1)
        self.assertFalse(created2)

        run = await eng.start("loop", acc.id, {})
        self.assertEqual(run.status, "WAITING_HUMAN")

        cancelled = eng.cancel_active_for_entity(acc.id, "ESP_UNSUBSCRIBED")
        self.assertEqual(cancelled, 1)
        self.assertEqual(eng.get_run(run.run_id).status, "CANCELLED")  # type: ignore[union-attr]

        digest = hash_email("hans@buyer.de")
        ont.add_suppression(digest, "gdpr_erasure", erase_entity_id=acc.id)
        self.assertIsNone(ont.get_entity(acc.id))
        self.assertTrue(ont.is_suppressed(digest))
        store.close()

    def test_assertion_kernel_blocks_hallucination_cliche_ratelock_and_pool(self) -> None:
        store = KernelStore(":memory:")
        ont = OntologyService(store)
        factory = register_factory_dna(
            ont,
            FactoryKnowledgeBase(
                factory_name="Precision Bolt Works",
                standards=["DIN 933"],
                certifications=["ISO 9001"],
            ),
        )
        acc = ont.upsert_entity("account", "strictbuyer.com")
        assertions = AssertionKernel(ont)

        # 1. Hallucinated CE & DIN 9999 + AI cliché
        bad = assertions.evaluate_outbound(
            AssertionContext(
                factory_entity_id=factory.id,
                account_entity_id=acc.id,
                target_email="j.doe@strictbuyer.com",
                smtp_status="VALID",
                jurisdiction="US_CANSPAM",
                jurisdiction_conf=0.9,
                subject="Hope this email finds you well",
                body="We are CE certified and supply DIN 9999 bolts.",
            )
        )
        rules = {v.rule for v in bad.violations}
        self.assertFalse(bad.passed)
        self.assertIn("FactoryFactAssertion", rules)
        self.assertIn("AntiClicheAssertion", rules)

        # 2. Proofpoint >1 URL + pattern_inferred Catch-all on new_warmup pool
        pool_bad = assertions.evaluate_outbound(
            AssertionContext(
                factory_entity_id=factory.id,
                account_entity_id=acc.id,
                target_email="j.doe@strictbuyer.com",
                smtp_status="CATCH_ALL",
                email_source="pattern_inferred",
                jurisdiction="US_CANSPAM",
                jurisdiction_conf=0.9,
                mail_gateway="proofpoint",
                sending_pool_tier="new_warmup",
                subject="DIN 933 spec benchmark",
                body="Check https://a.com and https://b.com for our ISO 9001 bolts.",
            )
        )
        pool_rules = {v.rule for v in pool_bad.violations}
        self.assertIn("GatewayAssertion", pool_rules)
        self.assertIn("PoolIsolationAssertion", pool_rules)

        # 3. 7-day company-level contact rate lock
        ont.put_fact(
            acc.id,
            "EPISODIC",
            "last_outreach_sent_at",
            datetime.now(timezone.utc).isoformat(),
        )
        locked = assertions.evaluate_outbound(
            AssertionContext(
                factory_entity_id=factory.id,
                account_entity_id=acc.id,
                target_email="other.kp@strictbuyer.com",
                smtp_status="VALID",
                jurisdiction="US_CANSPAM",
                jurisdiction_conf=0.9,
                subject="DIN 933 spec benchmark",
                body="Plain clean ISO 9001 tolerance sheet available.",
            )
        )
        self.assertIn("CompanyRateLockAssertion", {v.rule for v in locked.violations})
        store.close()


if __name__ == "__main__":
    unittest.main()

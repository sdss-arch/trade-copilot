"""Long-cycle FACTORY_EVENT dormant account re-activation & PROCEDURAL signal attribution."""

from datetime import datetime, timedelta, timezone
import json
from typing import Literal
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.kernel.assertions import AssertionContext, AssertionKernel
from app.kernel.ontology import OntologyService
from app.kernel.storage import KernelStore
from app.kernel.workflow import DurableWorkflowEngine
from app.schemas.b2b import FactoryKnowledgeBase
from app.services.compliance_footer import render_compliance_footer
from app.services.email_classifier import hash_email


class FactoryEventRequest(BaseModel):
    """Global commercial/factory milestone used to re-activate dormant buyers with real news."""

    factory_name: str
    event_type: Literal[
        "RAW_MATERIAL_PRICE_DROP",
        "NEW_CERTIFICATION",
        "CAPACITY_EXPANSION",
        "SHIPPING_RATE_DROP",
    ]
    event_summary: str = Field(..., min_length=5)
    target_countries: list[str] = Field(default_factory=list)
    min_dormant_days: int = Field(default=30, ge=7)
    max_accounts: int = Field(default=50, ge=1, le=200)


class ReactivationResult(BaseModel):
    event_id: str
    accounts_scanned: int
    workflows_started: list[str] = Field(default_factory=list)
    skipped_reasons: dict[str, int] = Field(default_factory=dict)


class FactoryEventReactor:
    """Finds dormant eligible buyer accounts and launches grounded re-activation workflows."""

    def __init__(
        self,
        store: KernelStore,
        ontology: OntologyService,
        engine: DurableWorkflowEngine,
        settings: Settings,
    ) -> None:
        self.store = store
        self.ontology = ontology
        self.engine = engine
        self.settings = settings
        self.assertions = AssertionKernel(ontology)

    async def trigger_event(
        self,
        req: FactoryEventRequest,
        *,
        now: datetime | None = None,
    ) -> ReactivationResult:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)

        factory_key = "_".join(req.factory_name.strip().lower().split())
        factory_ent = self.ontology.get_entity_by_key("factory_line", factory_key)
        if not factory_ent:
            raise KeyError(f"Factory '{req.factory_name}' not found")
        kb = FactoryKnowledgeBase(**factory_ent.attributes)

        event_rec, _ = self.ontology.record_signal(
            factory_ent.id,
            "FACTORY_EVENT",
            req.model_dump(),
            signal_strength=0.85,
            occurred_at=current,
            ttl_days=60,
        )

        accounts = self.ontology.list_entities("account", limit=500)
        dormant_cutoff = current - timedelta(days=req.min_dormant_days)
        started: list[str] = []
        skipped: dict[str, int] = {}

        def _skip(reason: str) -> None:
            skipped[reason] = skipped.get(reason, 0) + 1

        for acc in accounts:
            if len(started) >= req.max_accounts:
                break

            # 1. Must not have an in-flight workflow
            active_row = self.store.conn.execute(
                """
                SELECT 1 FROM workflow_runs
                WHERE subject_entity_id = ? AND status IN ('RUNNING', 'WAITING_HUMAN', 'WAITING_TIMER')
                LIMIT 1
                """,
                (acc.id,),
            ).fetchone()
            if active_row:
                _skip("active_workflow")
                continue

            # 2. Must not have replied, unsubscribed, or bounced
            signals = self.ontology.list_active_signals(acc.id)
            if any(
                s.signal_type in {"EMAIL_REPLIED", "EMAIL_UNSUBSCRIBED", "EMAIL_BOUNCED"}
                for s in signals
            ):
                _skip("terminal_signal")
                continue

            # 3. Check dormancy window using EPISODIC last_outreach_sent_at
            episodic = self.ontology.get_facts(acc.id, memory_kind="EPISODIC")
            last_sent_str = next(
                (f.fact_value for f in episodic if f.fact_key == "last_outreach_sent_at"), None
            )
            if not last_sent_str:
                _skip("never_contacted_yet")
                continue
            try:
                last_sent_dt = datetime.fromisoformat(last_sent_str)
                if last_sent_dt.tzinfo is None:
                    last_sent_dt = last_sent_dt.replace(tzinfo=timezone.utc)
            except ValueError:
                _skip("invalid_sent_timestamp")
                continue
            if last_sent_dt > dormant_cutoff:
                _skip("not_dormant_yet")
                continue

            # 4. Find cached KP email & jurisdiction facts
            hard_facts = self.ontology.get_facts(acc.id, memory_kind="HARD_FACT")
            kp_fact = next((f for f in hard_facts if f.fact_key.startswith("kp_email:")), None)
            if not kp_fact:
                _skip("no_kp_email")
                continue
            kp_email = kp_fact.fact_value
            if self.ontology.is_suppressed(hash_email(kp_email)):
                _skip("suppressed")
                continue

            inferred_country = acc.attributes.get("inferred_country", "US")
            if req.target_countries and inferred_country not in req.target_countries:
                _skip("country_filter")
                continue

            jurisdiction = acc.attributes.get("jurisdiction", "US_CANSPAM")
            jurisdiction_conf = float(acc.attributes.get("jurisdiction_conf", 0.85))
            gateway = next(
                (f.fact_value for f in hard_facts if f.fact_key == "mail_gateway"), "unknown"
            )

            # 5. Draft value-driven re-activation email + mandatory legal footer
            company_label = acc.display_name or acc.canonical_key
            subject = f"Update relevant to {company_label}: {req.event_type.replace('_', ' ').lower()}"
            core_body = (
                f"Hi {company_label} team,\n\n"
                f"Sharing a concrete production update from {kb.factory_name}: {req.event_summary}.\n\n"
                f"If you are reviewing secondary supplier benchmarks for your upcoming quarterly schedule, "
                f"happy to send updated landed-cost comparison numbers.\n\n"
                f"Best,\n{kb.sender_name}\n{kb.sender_title}, {kb.factory_name}"
            )
            footer = render_compliance_footer(
                jurisdiction=jurisdiction,
                factory_name=kb.factory_name,
                physical_address=kb.physical_address,
                source_url=kp_fact.provenance_url or f"https://{acc.canonical_key}",
                privacy_policy_url=kb.privacy_policy_url,
            )
            full_body = f"{core_body}{footer}"

            report = self.assertions.evaluate_outbound(
                AssertionContext(
                    factory_entity_id=factory_ent.id,
                    account_entity_id=acc.id,
                    target_email=kp_email,
                    email_category="corporate_biz",
                    smtp_status="VALID",
                    jurisdiction=jurisdiction,
                    jurisdiction_conf=jurisdiction_conf,
                    mail_gateway=gateway,
                    subject=subject,
                    body=full_body,
                    company_cooldown_days=req.min_dormant_days,
                    require_compliance_footer=True,
                )
            )
            if not report.passed and not report.requires_human:
                _skip("assertion_blocked")
                continue

            run = await self.engine.start(
                "b2b_reactivation",
                subject_entity_id=acc.id,
                initial_state={
                    "account_entity_id": acc.id,
                    "factory_entity_id": factory_ent.id,
                    "company_domain": acc.canonical_key,
                    "kp_contact": {
                        "email": kp_email,
                        "email_category": "corporate_biz",
                        "smtp_status": "VALID",
                    },
                    "factory_event": req.model_dump(),
                    "draft": {"subject": subject, "body": full_body},
                    "assertion_report": report.model_dump(),
                },
            )
            started.append(run.run_id)

        return ReactivationResult(
            event_id=event_rec.id,
            accounts_scanned=len(accounts),
            workflows_started=started,
            skipped_reasons=skipped,
        )


class ProceduralEvalTracker:
    """Closed-loop attribution recording reply/bounce rates per trigger signal into PROCEDURAL memory."""

    def __init__(self, store: KernelStore, ontology: OntologyService) -> None:
        self.store = store
        self.ontology = ontology

    def record_outcome(self, account_entity_id: str, outcome: Literal["SENT", "REPLIED", "BOUNCED"]) -> None:
        signals = self.ontology.list_active_signals(account_entity_id)
        trigger_types = sorted(
            {
                s.signal_type
                for s in signals
                if s.signal_type in {"SINGLE_SUPPLIER_RISK", "SHIPMENT_DROP", "HIRING_EXPANSION", "FACTORY_EVENT"}
            }
        ) or ["BASELINE_COLD"]

        for trig in trigger_types:
            key = f"signal_stats:{trig}"
            existing = next(
                (
                    f
                    for f in self.ontology.get_facts(account_entity_id, memory_kind="PROCEDURAL")
                    if f.fact_key == key
                ),
                None,
            )
            stats = json.loads(existing.fact_value) if existing else {"sent": 0, "replied": 0, "bounced": 0}
            if outcome == "SENT":
                stats["sent"] += 1
            elif outcome == "REPLIED":
                stats["replied"] += 1
            elif outcome == "BOUNCED":
                stats["bounced"] += 1
            self.ontology.put_fact(
                account_entity_id, "PROCEDURAL", key, json.dumps(stats)
            )

    def get_signal_conversion_stats(self) -> list[dict]:
        rows = self.store.conn.execute(
            "SELECT fact_key, fact_value FROM memory_facts WHERE memory_kind = 'PROCEDURAL' AND fact_key LIKE 'signal_stats:%'"
        ).fetchall()
        agg: dict[str, dict[str, int]] = {}
        for r in rows:
            sig_name = str(r["fact_key"]).split(":", 1)[1]
            data = json.loads(r["fact_value"])
            bucket = agg.setdefault(sig_name, {"sent": 0, "replied": 0, "bounced": 0})
            bucket["sent"] += int(data.get("sent", 0))
            bucket["replied"] += int(data.get("replied", 0))
            bucket["bounced"] += int(data.get("bounced", 0))

        leaderboard: list[dict] = []
        for sig_name, counts in agg.items():
            sent = counts["sent"]
            reply_rate = round(counts["replied"] / sent, 4) if sent > 0 else 0.0
            bounce_rate = round(counts["bounced"] / sent, 4) if sent > 0 else 0.0
            leaderboard.append(
                {
                    "signal_type": sig_name,
                    "sent": sent,
                    "replied": counts["replied"],
                    "bounced": counts["bounced"],
                    "reply_rate": reply_rate,
                    "bounce_rate": bounce_rate,
                }
            )
        leaderboard.sort(key=lambda item: (item["reply_rate"], item["sent"]), reverse=True)
        return leaderboard

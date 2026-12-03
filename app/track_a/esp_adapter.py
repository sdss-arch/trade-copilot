"""ESP adapters (Instantly/Smartlead), domain health circuit breaker & webhook processor."""

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Literal
import httpx
from pydantic import BaseModel

from app.core.config import Settings
from app.kernel.ontology import OntologyService
from app.kernel.storage import KernelStore, utc_iso
from app.kernel.workflow import DurableWorkflowEngine
from app.services.email_classifier import hash_email, normalize_email
from app.track_a.nurture_and_eval import ProceduralEvalTracker

BOUNCE_TRIP_THRESHOLD = 0.018     # 1.8% (safety margin under 2.0% redline)
COMPLAINT_TRIP_THRESHOLD = 0.0008  # 0.08% (safety margin under 0.10% redline)
MIN_SAMPLE_FOR_TRIP = 10


class DomainHealthManager:
    """Manages sending-domain pools, daily warmup quotas, and automatic circuit breakers."""

    def __init__(self, store: KernelStore, ontology: OntologyService) -> None:
        self.store = store
        self.ontology = ontology

    def register_domain(
        self,
        domain: str,
        *,
        pool_tier: Literal["new_warmup", "mature_aged"] = "new_warmup",
        daily_limit: int | None = None,
    ) -> dict:
        clean = domain.strip().lower()
        cap = daily_limit if daily_limit is not None else (30 if pool_tier == "new_warmup" else 50)
        if pool_tier == "new_warmup":
            cap = min(cap, 40)  # Enforce hard <= 40/day warmup guardrail
        now = utc_iso()
        today = datetime.now(timezone.utc).date().isoformat()
        self.store.conn.execute(
            """
            INSERT INTO sending_domains (
                domain, pool_tier, daily_limit, sent_today, total_sent,
                total_bounces, total_complaints, status, last_reset_date, updated_at
            ) VALUES (?, ?, ?, 0, 0, 0, 0, 'HEALTHY', ?, ?)
            ON CONFLICT(domain) DO UPDATE SET
                pool_tier = excluded.pool_tier,
                daily_limit = excluded.daily_limit,
                updated_at = excluded.updated_at
            """,
            (clean, pool_tier, cap, today, now),
        )
        self.store.conn.commit()
        return self.get_domain(clean)  # type: ignore[return-value]

    def get_domain(self, domain: str) -> dict | None:
        row = self.store.conn.execute(
            "SELECT * FROM sending_domains WHERE domain = ?", (domain.strip().lower(),)
        ).fetchone()
        return dict(row) if row else None

    def list_domains(self) -> list[dict]:
        rows = self.store.conn.execute("SELECT * FROM sending_domains ORDER BY domain").fetchall()
        return [dict(r) for r in rows]

    def select_domain_for_send(self, *, requires_mature_pool: bool = False) -> dict | None:
        today = datetime.now(timezone.utc).date().isoformat()
        rows = self.store.conn.execute(
            "SELECT * FROM sending_domains WHERE status = 'HEALTHY' ORDER BY sent_today ASC"
        ).fetchall()
        for r in rows:
            rec = dict(r)
            if rec["last_reset_date"] != today:
                self.store.conn.execute(
                    "UPDATE sending_domains SET sent_today = 0, last_reset_date = ? WHERE domain = ?",
                    (today, rec["domain"]),
                )
                self.store.conn.commit()
                rec["sent_today"] = 0
            if requires_mature_pool and rec["pool_tier"] != "mature_aged":
                continue
            if rec["sent_today"] < rec["daily_limit"]:
                return rec
        return None

    def record_send(self, domain: str) -> None:
        today = datetime.now(timezone.utc).date().isoformat()
        self.store.conn.execute(
            """
            UPDATE sending_domains
            SET sent_today = CASE WHEN last_reset_date = ? THEN sent_today + 1 ELSE 1 END,
                total_sent = total_sent + 1,
                last_reset_date = ?,
                updated_at = ?
            WHERE domain = ?
            """,
            (today, today, utc_iso(), domain.strip().lower()),
        )
        self.store.conn.commit()

    def record_negative_event(self, domain: str, kind: Literal["bounce", "complaint"]) -> bool:
        """Increment bounce/complaint metrics and trip circuit breaker if threshold exceeded."""
        clean = domain.strip().lower()
        col = "total_bounces" if kind == "bounce" else "total_complaints"
        self.store.conn.execute(
            f"UPDATE sending_domains SET {col} = {col} + 1, updated_at = ? WHERE domain = ?",
            (utc_iso(), clean),
        )
        self.store.conn.commit()
        rec = self.get_domain(clean)
        if not rec or rec["total_sent"] < MIN_SAMPLE_FOR_TRIP:
            return False

        bounce_rate = rec["total_bounces"] / rec["total_sent"]
        complaint_rate = rec["total_complaints"] / rec["total_sent"]
        if bounce_rate >= BOUNCE_TRIP_THRESHOLD or complaint_rate >= COMPLAINT_TRIP_THRESHOLD:
            self.store.conn.execute(
                "UPDATE sending_domains SET status = 'TRIPPED', updated_at = ? WHERE domain = ?",
                (utc_iso(), clean),
            )
            self.store.conn.commit()
            self.ontology.record_signal(
                None,
                "DOMAIN_CIRCUIT_TRIPPED",
                {
                    "domain": clean,
                    "bounce_rate": round(bounce_rate, 4),
                    "complaint_rate": round(complaint_rate, 5),
                },
                signal_strength=1.0,
            )
            return True
        return False


class EspDispatchResult(BaseModel):
    accepted: bool
    provider: str
    external_id: str | None = None
    message: str = ""


class EspClient(ABC):
    @abstractmethod
    async def dispatch_lead(
        self,
        *,
        campaign_id: str,
        from_domain: str,
        to_email: str,
        subject: str,
        body: str,
    ) -> EspDispatchResult:
        """Enqueue a lead & personalized email into the ESP sequence."""

    @abstractmethod
    async def pause_campaign(self, campaign_id: str) -> bool:
        """Emergency pause when circuit breaker trips."""


class NoopEspClient(EspClient):
    async def dispatch_lead(self, *, campaign_id, from_domain, to_email, subject, body):
        return EspDispatchResult(
            accepted=True,
            provider="noop",
            external_id=f"noop:{from_domain}:{to_email}",
            message="Simulated local ESP dispatch",
        )

    async def pause_campaign(self, campaign_id: str) -> bool:
        return True


class InstantlyEspClient(EspClient):
    """Instantly API v2 adapter."""

    BASE_URL = "https://api.instantly.ai/api/v2"

    def __init__(self, api_key: str, timeout: float = 12.0) -> None:
        self.api_key = api_key
        self.timeout = timeout

    async def dispatch_lead(self, *, campaign_id, from_domain, to_email, subject, body):
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.BASE_URL}/leads",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "campaign_id": campaign_id,
                    "email": to_email,
                    "custom_variables": {"subject": subject, "body": body, "from_domain": from_domain},
                },
            )
            resp.raise_for_status()
            data = resp.json()
        return EspDispatchResult(
            accepted=True, provider="instantly", external_id=str(data.get("id", ""))
        )

    async def pause_campaign(self, campaign_id: str) -> bool:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.BASE_URL}/campaigns/{campaign_id}/pause",
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
            resp.raise_for_status()
        return True


class SmartleadEspClient(EspClient):
    """Smartlead REST API adapter."""

    BASE_URL = "https://server.smartlead.ai/api/v1"

    def __init__(self, api_key: str, timeout: float = 12.0) -> None:
        self.api_key = api_key
        self.timeout = timeout

    async def dispatch_lead(self, *, campaign_id, from_domain, to_email, subject, body):
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.BASE_URL}/campaigns/{campaign_id}/leads",
                params={"api_key": self.api_key},
                json={
                    "lead_list": [
                        {
                            "email": to_email,
                            "custom_fields": {"subject": subject, "body": body, "from_domain": from_domain},
                        }
                    ]
                },
            )
            resp.raise_for_status()
            data = resp.json()
        return EspDispatchResult(
            accepted=True, provider="smartlead", external_id=str(data.get("ok", True))
        )

    async def pause_campaign(self, campaign_id: str) -> bool:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.BASE_URL}/campaigns/{campaign_id}/status",
                params={"api_key": self.api_key},
                json={"status": "PAUSED"},
            )
            resp.raise_for_status()
        return True


def build_esp_client(settings: Settings) -> EspClient:
    provider = settings.esp_provider.lower()
    if provider == "instantly" and settings.esp_api_key:
        return InstantlyEspClient(settings.esp_api_key, timeout=settings.http_timeout_seconds)
    if provider == "smartlead" and settings.esp_api_key:
        return SmartleadEspClient(settings.esp_api_key, timeout=settings.http_timeout_seconds)
    return NoopEspClient()


class EspWebhookEvent(BaseModel):
    provider: str
    event_id: str
    event_type: Literal["REPLIED", "UNSUBSCRIBED", "HARD_BOUNCE", "SPAM_COMPLAINT"]
    recipient_email: str
    sending_domain: str
    account_domain: str | None = None
    campaign_id: str | None = None
    reply_text: str | None = None


class EspWebhookProcessor:
    """Idempotent webhook handler updating suppression, cancelling follow-ups, and tripping breakers."""

    def __init__(
        self,
        ontology: OntologyService,
        workflow_engine: DurableWorkflowEngine,
        domain_health: DomainHealthManager,
        esp_client: EspClient,
    ) -> None:
        self.ontology = ontology
        self.workflow_engine = workflow_engine
        self.domain_health = domain_health
        self.esp_client = esp_client
        self.eval_tracker = ProceduralEvalTracker(ontology.store, ontology)

    async def handle_event(self, event: EspWebhookEvent) -> dict:
        account_domain = (
            event.account_domain or normalize_email(event.recipient_email).partition("@")[2]
        ).lower()
        account = self.ontology.get_entity_by_key("account", account_domain)
        account_id = account.id if account else None

        signal_name_map = {
            "REPLIED": "EMAIL_REPLIED",
            "UNSUBSCRIBED": "EMAIL_UNSUBSCRIBED",
            "HARD_BOUNCE": "EMAIL_BOUNCED",
            "SPAM_COMPLAINT": "EMAIL_SPAM_COMPLAINT",
        }
        sig_type = signal_name_map[event.event_type]
        _, created = self.ontology.record_signal(
            account_id,
            sig_type,
            event.model_dump(),
            signal_strength=1.0,
            idempotency_key=f"esp:{event.provider}:{event.event_id}",
        )
        if not created:
            return {"status": "duplicate_ignored", "cancelled_workflows": 0, "circuit_tripped": False}

        cancelled = 0
        if account_id:
            cancelled = self.workflow_engine.cancel_active_for_entity(account_id, reason=sig_type)
            if event.event_type == "REPLIED":
                self.eval_tracker.record_outcome(account_id, "REPLIED")
            elif event.event_type == "HARD_BOUNCE":
                self.eval_tracker.record_outcome(account_id, "BOUNCED")

        tripped = False
        if event.event_type in {"UNSUBSCRIBED", "HARD_BOUNCE", "SPAM_COMPLAINT"}:
            reason_map = {
                "UNSUBSCRIBED": "unsubscribed",
                "HARD_BOUNCE": "hard_bounce",
                "SPAM_COMPLAINT": "spam_complaint",
            }
            self.ontology.add_suppression(
                hash_email(event.recipient_email),
                reason_map[event.event_type],
                scope="GLOBAL",
            )
            if event.event_type == "HARD_BOUNCE":
                tripped = self.domain_health.record_negative_event(event.sending_domain, "bounce")
            elif event.event_type == "SPAM_COMPLAINT":
                tripped = self.domain_health.record_negative_event(event.sending_domain, "complaint")
            if tripped and event.campaign_id:
                await self.esp_client.pause_campaign(event.campaign_id)

        return {
            "status": "processed",
            "signal_type": sig_type,
            "cancelled_workflows": cancelled,
            "circuit_tripped": tripped,
        }

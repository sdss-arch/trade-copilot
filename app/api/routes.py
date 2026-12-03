"""FastAPI control plane with HMAC webhook auth, admin API key guard & Track A workflows."""

from typing import Literal
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.core.security import verify_admin_token, verify_hmac_signature
from app.kernel.ontology import OntologyService
from app.kernel.postgres_store import VectorMemoryService
from app.kernel.storage import KernelStore
from app.kernel.workflow import DurableWorkflowEngine, WorkflowRun
from app.schemas.b2b import FactoryKnowledgeBase
from app.services.email_classifier import hash_email, normalize_email
from app.services.email_verifier import build_email_verifier
from app.track_a.esp_adapter import (
    DomainHealthManager,
    EspWebhookEvent,
    EspWebhookProcessor,
    build_esp_client,
)
from app.track_a.factory_registry import register_factory_dna
from app.track_a.nurture_and_eval import (
    FactoryEventReactor,
    FactoryEventRequest,
    ProceduralEvalTracker,
    ReactivationResult,
)
from app.track_a.trade_signals import AccountSignalSummary, ShipmentRecord, TradeSignalAnalyzer
from app.track_a.worker import run_scheduler_tick
from app.track_a.workflows import register_track_a_workflows

router = APIRouter()


class StartAccountRequest(BaseModel):
    company_domain: str
    factory_name: str
    target_person_name: str | None = None
    sending_pool_tier: str | None = None


class StartRfqRequest(BaseModel):
    raw_text: str | None = None
    file_path: str | None = None
    factory_name: str | None = None


class WorkflowSignalRequest(BaseModel):
    signal_name: str
    payload: dict = Field(default_factory=dict)


class SuppressionRequest(BaseModel):
    email: str
    reason: str
    scope: str = "GLOBAL"
    erase_entity_id: str | None = None


class DomainRegisterRequest(BaseModel):
    domain: str
    pool_tier: Literal["new_warmup", "mature_aged"] = "new_warmup"
    daily_limit: int | None = None


def require_admin_auth(
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    """Protect management endpoints when ADMIN_API_KEY is configured."""
    if not verify_admin_token(x_api_key, authorization, settings.admin_api_key):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


def get_runtime(settings: Settings = Depends(get_settings)):
    store = KernelStore(settings.sqlite_db_path)
    ontology = OntologyService(store)
    engine = DurableWorkflowEngine(store)
    domain_health = DomainHealthManager(store, ontology)
    esp_client = build_esp_client(settings)
    register_track_a_workflows(
        engine,
        ontology,
        settings,
        build_email_verifier(settings),
        domain_health=domain_health,
        esp_client=esp_client,
    )
    try:
        yield store, ontology, engine, domain_health, esp_client, settings
    finally:
        store.close()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "kernel": "next-gen-track-a-r4"}


@router.post("/api/v1/factories", dependencies=[Depends(require_admin_auth)])
async def upsert_factory(payload: FactoryKnowledgeBase, rt=Depends(get_runtime)) -> dict[str, str]:
    store, ontology, _, _, _, _ = rt
    ent = register_factory_dna(ontology, payload)
    VectorMemoryService(store).upsert_chunk(
        ent.id,
        "factory_summary",
        f"{payload.factory_name}: {' '.join(payload.product_lines)} {' '.join(payload.materials)} {' '.join(payload.standards)}",
    )
    return {"factory_entity_id": ent.id, "canonical_key": ent.canonical_key}


@router.post(
    "/api/v1/trade/shipments",
    response_model=list[AccountSignalSummary],
    dependencies=[Depends(require_admin_auth)],
)
async def ingest_shipments(
    records: list[ShipmentRecord], rt=Depends(get_runtime)
) -> list[AccountSignalSummary]:
    _, ontology, _, _, _, _ = rt
    return TradeSignalAnalyzer(ontology).ingest_shipments(records)


@router.post(
    "/api/v1/workflows/account/start",
    response_model=WorkflowRun,
    dependencies=[Depends(require_admin_auth)],
)
async def start_account_workflow(
    payload: StartAccountRequest, rt=Depends(get_runtime)
) -> WorkflowRun:
    _, ontology, engine, _, _, _ = rt
    factory_key = "_".join(payload.factory_name.strip().lower().split())
    factory = ontology.get_entity_by_key("factory_line", factory_key)
    if not factory:
        raise HTTPException(status_code=404, detail="Factory entity not registered")
    domain = payload.company_domain.strip().lower()
    return await engine.start(
        "b2b_account_acquisition",
        subject_entity_id=None,
        initial_state={
            "company_domain": domain,
            "website_url": f"https://{domain}",
            "factory_entity_id": factory.id,
            "target_person_name": payload.target_person_name,
            "sending_pool_tier": payload.sending_pool_tier,
        },
    )


@router.post(
    "/api/v1/workflows/rfq/start",
    response_model=WorkflowRun,
    dependencies=[Depends(require_admin_auth)],
)
async def start_rfq_workflow(payload: StartRfqRequest, rt=Depends(get_runtime)) -> WorkflowRun:
    if not payload.raw_text and not payload.file_path:
        raise HTTPException(status_code=400, detail="Provide raw_text or file_path")
    _, ontology, engine, _, _, _ = rt
    factory_id = None
    if payload.factory_name:
        factory = ontology.get_entity_by_key(
            "factory_line", "_".join(payload.factory_name.strip().lower().split())
        )
        if factory:
            factory_id = factory.id
    return await engine.start(
        "rfq_triage",
        subject_entity_id=None,
        initial_state={
            "raw_text": payload.raw_text,
            "file_path": payload.file_path,
            "factory_entity_id": factory_id,
        },
    )


@router.post(
    "/api/v1/workflows/{run_id}/signal",
    response_model=WorkflowRun,
    dependencies=[Depends(require_admin_auth)],
)
async def send_workflow_signal(
    run_id: str, payload: WorkflowSignalRequest, rt=Depends(get_runtime)
) -> WorkflowRun:
    _, _, engine, _, _, _ = rt
    try:
        return await engine.send_signal(run_id, payload.signal_name, payload.payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/api/v1/events/factory",
    response_model=ReactivationResult,
    dependencies=[Depends(require_admin_auth)],
)
async def trigger_factory_event(
    payload: FactoryEventRequest, rt=Depends(get_runtime)
) -> ReactivationResult:
    store, ontology, engine, _, _, settings = rt
    reactor = FactoryEventReactor(store, ontology, engine, settings)
    try:
        return await reactor.trigger_event(payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/v1/eval/signals", dependencies=[Depends(require_admin_auth)])
async def get_signal_eval_leaderboard(rt=Depends(get_runtime)) -> list[dict]:
    store, ontology, _, _, _, _ = rt
    return ProceduralEvalTracker(store, ontology).get_signal_conversion_stats()


@router.post("/api/v1/domains", dependencies=[Depends(require_admin_auth)])
async def register_domain(payload: DomainRegisterRequest, rt=Depends(get_runtime)) -> dict:
    _, _, _, domain_health, _, _ = rt
    return domain_health.register_domain(
        payload.domain, pool_tier=payload.pool_tier, daily_limit=payload.daily_limit
    )


@router.get("/api/v1/domains", dependencies=[Depends(require_admin_auth)])
async def list_domains(rt=Depends(get_runtime)) -> list[dict]:
    _, _, _, domain_health, _, _ = rt
    return domain_health.list_domains()


@router.post("/api/v1/webhooks/esp/{provider}")
async def ingest_esp_webhook(
    provider: str,
    request: Request,
    x_webhook_signature: str | None = Header(default=None),
    x_signature: str | None = Header(default=None),
    rt=Depends(get_runtime),
) -> dict:
    _, ontology, engine, domain_health, esp_client, settings = rt
    raw_body = await request.body()
    sig_header = x_webhook_signature or x_signature
    if not verify_hmac_signature(raw_body, sig_header, settings.esp_webhook_secret):
        raise HTTPException(status_code=401, detail="Invalid webhook HMAC signature")

    payload = EspWebhookEvent.model_validate_json(raw_body)
    payload.provider = provider
    processor = EspWebhookProcessor(ontology, engine, domain_health, esp_client)
    return await processor.handle_event(payload)


@router.post("/api/v1/scheduler/tick", dependencies=[Depends(require_admin_auth)])
async def trigger_scheduler_tick(rt=Depends(get_runtime)) -> dict[str, int]:
    _, _, engine, _, _, _ = rt
    return await run_scheduler_tick(engine)


@router.get("/api/v1/memory/search", dependencies=[Depends(require_admin_auth)])
async def search_vector_memory(
    q: str = Query(..., min_length=2),
    entity_type: str | None = Query(default=None),
    top_k: int = Query(default=5, ge=1, le=20),
    rt=Depends(get_runtime),
) -> list[dict]:
    store, _, _, _, _, _ = rt
    return VectorMemoryService(store).search_similar(q, entity_type=entity_type, top_k=top_k)


@router.post("/api/v1/suppression", dependencies=[Depends(require_admin_auth)])
async def suppress_email(payload: SuppressionRequest, rt=Depends(get_runtime)) -> dict[str, str]:
    _, ontology, engine, _, _, _ = rt
    digest = hash_email(normalize_email(payload.email))
    ontology.add_suppression(
        digest, payload.reason, scope=payload.scope, erase_entity_id=payload.erase_entity_id
    )
    if payload.erase_entity_id:
        engine.cancel_active_for_entity(payload.erase_entity_id, reason=payload.reason)
    return {"email_hash": digest, "status": "suppressed"}

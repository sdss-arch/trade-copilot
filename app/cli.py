"""CLI entrypoint for the Next-Gen Event-Sourced Track A B2B Foreign Trade Copilot."""

import argparse
import asyncio
import csv
from datetime import datetime
import json
from pathlib import Path

from app.core.config import get_settings
from app.kernel.eval_harness import run_agent_eval
from app.kernel.ontology import OntologyService
from app.kernel.storage import KernelStore
from app.kernel.workflow import DurableWorkflowEngine
from app.schemas.b2b import FactoryKnowledgeBase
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
)
from app.track_a.trade_signals import ShipmentRecord, TradeSignalAnalyzer
from app.track_a.worker import run_scheduler_tick
from app.track_a.workflows import register_track_a_workflows


def _setup_runtime():
    settings = get_settings()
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
    return store, ontology, engine, domain_health, esp_client


def _cmd_ingest_shipments(csv_path: str) -> None:
    store, ontology, _, _, _ = _setup_runtime()
    try:
        records: list[ShipmentRecord] = []
        with Path(csv_path).open("r", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                records.append(
                    ShipmentRecord(
                        importer_domain=row["importer_domain"],
                        importer_name=row["importer_name"],
                        supplier_name=row["supplier_name"],
                        hs_code=row["hs_code"],
                        shipment_date=datetime.fromisoformat(row["shipment_date"]),
                        quantity=float(row.get("quantity") or 1.0),
                    )
                )
        summaries = TradeSignalAnalyzer(ontology).ingest_shipments(records)
        print(json.dumps([s.model_dump() for s in summaries], indent=2, ensure_ascii=False))
    finally:
        store.close()


async def _cmd_run_account(domain: str, factory_json: str, kp_name: str | None) -> None:
    store, ontology, engine, _, _ = _setup_runtime()
    try:
        kb = FactoryKnowledgeBase.model_validate_json(
            Path(factory_json).read_text(encoding="utf-8")
        )
        factory_ent = register_factory_dna(ontology, kb)
        clean_domain = (
            domain.strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
        )
        run = await engine.start(
            "b2b_account_acquisition",
            subject_entity_id=None,
            initial_state={
                "company_domain": clean_domain,
                "website_url": f"https://{clean_domain}",
                "factory_entity_id": factory_ent.id,
                "target_person_name": kp_name,
            },
        )
        print(run.model_dump_json(indent=2))
    finally:
        store.close()


async def _cmd_signal(run_id: str, signal_name: str, payload_json: str) -> None:
    store, _, engine, _, _ = _setup_runtime()
    try:
        run = await engine.send_signal(run_id, signal_name, json.loads(payload_json))
        print(run.model_dump_json(indent=2))
    finally:
        store.close()


async def _cmd_rfq_start(text: str | None, file_path: str | None, factory_json: str | None) -> None:
    store, ontology, engine, _, _ = _setup_runtime()
    try:
        factory_id = None
        if factory_json:
            kb = FactoryKnowledgeBase.model_validate_json(
                Path(factory_json).read_text(encoding="utf-8")
            )
            factory_id = register_factory_dna(ontology, kb).id
        run = await engine.start(
            "rfq_triage",
            subject_entity_id=None,
            initial_state={"raw_text": text, "file_path": file_path, "factory_entity_id": factory_id},
        )
        print(run.model_dump_json(indent=2))
    finally:
        store.close()


async def _cmd_webhook_sim(
    provider: str, event_id: str, event_type: str, email: str, sending_domain: str
) -> None:
    store, ontology, engine, domain_health, esp_client = _setup_runtime()
    try:
        processor = EspWebhookProcessor(ontology, engine, domain_health, esp_client)
        res = await processor.handle_event(
            EspWebhookEvent(
                provider=provider,
                event_id=event_id,
                event_type=event_type,  # type: ignore[arg-type]
                recipient_email=email,
                sending_domain=sending_domain,
            )
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Next-Gen Foreign Trade AI Kernel CLI (Track A)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ship = sub.add_parser("ingest-shipments", help="Analyze customs CSV and emit buying signals")
    p_ship.add_argument("csv_path")

    p_acc = sub.add_parser("run-account", help="Start durable B2B acquisition workflow for a domain")
    p_acc.add_argument("domain")
    p_acc.add_argument("--factory-json", required=True)
    p_acc.add_argument("--kp-name", default=None)

    p_sig = sub.add_parser("signal", help="Send external signal to resume a paused workflow run")
    p_sig.add_argument("run_id")
    p_sig.add_argument("signal_name")
    p_sig.add_argument("--payload", default="{}")

    p_rfq = sub.add_parser(
        "rfq-start", help="Start durable RFQ triage workflow (supports text, PDF, or drawing image)"
    )
    grp = p_rfq.add_mutually_exclusive_group(required=True)
    grp.add_argument("--text")
    grp.add_argument("--file")
    p_rfq.add_argument("--factory-json", default=None)

    p_stat = sub.add_parser("run-status", help="Inspect persisted workflow run & checkpoints")
    p_stat.add_argument("run_id")

    p_dom_add = sub.add_parser("domain-add", help="Register a sending domain with warmup pool cap")
    p_dom_add.add_argument("domain")
    p_dom_add.add_argument("--pool", choices=["new_warmup", "mature_aged"], default="new_warmup")
    p_dom_add.add_argument("--daily-limit", type=int, default=None)

    sub.add_parser("domain-list", help="List sending domains and circuit-breaker health")
    sub.add_parser("tick-timers", help="Sweep due WAITING_TIMER workflows")
    sub.add_parser("eval-signals", help="Show PROCEDURAL signal conversion leaderboard")

    p_fev = sub.add_parser("factory-event", help="Trigger long-cycle FACTORY_EVENT dormant wakeup")
    p_fev.add_argument("factory_name")
    p_fev.add_argument(
        "event_type",
        choices=[
            "RAW_MATERIAL_PRICE_DROP",
            "NEW_CERTIFICATION",
            "CAPACITY_EXPANSION",
            "SHIPPING_RATE_DROP",
        ],
    )
    p_fev.add_argument("event_summary")
    p_fev.add_argument("--min-dormant-days", type=int, default=30)

    p_eval = sub.add_parser("agent-eval", help="Run offline golden eval suite for SDR Agent")
    p_eval.add_argument("--prompt-version", default="sdr_v1_engineer")

    p_wh = sub.add_parser("webhook-sim", help="Simulate an ESP webhook event")
    p_wh.add_argument("event_type", choices=["REPLIED", "UNSUBSCRIBED", "HARD_BOUNCE", "SPAM_COMPLAINT"])
    p_wh.add_argument("email")
    p_wh.add_argument("sending_domain")
    p_wh.add_argument("--event-id", default="sim-1")

    args = parser.parse_args()
    if args.command == "ingest-shipments":
        _cmd_ingest_shipments(args.csv_path)
    elif args.command == "run-account":
        asyncio.run(_cmd_run_account(args.domain, args.factory_json, args.kp_name))
    elif args.command == "signal":
        asyncio.run(_cmd_signal(args.run_id, args.signal_name, args.payload))
    elif args.command == "rfq-start":
        asyncio.run(_cmd_rfq_start(args.text, args.file, args.factory_json))
    elif args.command == "run-status":
        store, _, engine, _, _ = _setup_runtime()
        try:
            run = engine.get_run(args.run_id)
            print(
                json.dumps(
                    {
                        "run": run.model_dump() if run else None,
                        "checkpoints": engine.list_checkpoints(args.run_id),
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
        finally:
            store.close()
    elif args.command == "domain-add":
        store, _, _, dh, _ = _setup_runtime()
        try:
            print(
                json.dumps(
                    dh.register_domain(args.domain, pool_tier=args.pool, daily_limit=args.daily_limit),
                    indent=2,
                )
            )
        finally:
            store.close()
    elif args.command == "domain-list":
        store, _, _, dh, _ = _setup_runtime()
        try:
            print(json.dumps(dh.list_domains(), indent=2))
        finally:
            store.close()
    elif args.command == "tick-timers":
        store, _, engine, _, _ = _setup_runtime()
        try:
            print(json.dumps(asyncio.run(run_scheduler_tick(engine)), indent=2))
        finally:
            store.close()
    elif args.command == "eval-signals":
        store, ontology, _, _, _ = _setup_runtime()
        try:
            print(
                json.dumps(
                    ProceduralEvalTracker(store, ontology).get_signal_conversion_stats(),
                    indent=2,
                    ensure_ascii=False,
                )
            )
        finally:
            store.close()
    elif args.command == "factory-event":
        store, ontology, engine, _, _ = _setup_runtime()
        try:
            reactor = FactoryEventReactor(store, ontology, engine, get_settings())
            res = asyncio.run(
                reactor.trigger_event(
                    FactoryEventRequest(
                        factory_name=args.factory_name,
                        event_type=args.event_type,
                        event_summary=args.event_summary,
                        min_dormant_days=args.min_dormant_days,
                    )
                )
            )
            print(res.model_dump_json(indent=2))
        finally:
            store.close()
    elif args.command == "agent-eval":
        report = asyncio.run(run_agent_eval(prompt_version=args.prompt_version))
        print(report.model_dump_json(indent=2))
    elif args.command == "webhook-sim":
        asyncio.run(
            _cmd_webhook_sim("instantly", args.event_id, args.event_type, args.email, args.sending_domain)
        )


if __name__ == "__main__":
    main()

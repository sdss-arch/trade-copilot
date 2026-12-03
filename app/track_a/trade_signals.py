"""Customs shipment time-series analyzer emitting SINGLE_SUPPLIER_RISK & SHIPMENT_DROP signals."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pydantic import BaseModel

from app.kernel.ontology import OntologyService


class ShipmentRecord(BaseModel):
    """Normalized bill-of-lading shipment row (e.g. ImportYeti / commercial customs export)."""

    importer_domain: str
    importer_name: str
    supplier_name: str
    hs_code: str
    shipment_date: datetime
    quantity: float = 1.0


class AccountSignalSummary(BaseModel):
    """Computed priority tier & vulnerability signals for an imported buyer account."""

    account_entity_id: str
    company_domain: str
    total_shipments: int
    top_supplier: str
    top_supplier_share: float
    recent_90d_qty: float
    prior_90d_qty: float
    signals_emitted: list[str]
    priority_tier: str  # A | B | C


class TradeSignalAnalyzer:
    """Ingests shipment time-series into the Ontology Graph and emits buying-window signals."""

    def __init__(self, ontology: OntologyService) -> None:
        self.ontology = ontology

    def ingest_shipments(
        self,
        records: list[ShipmentRecord],
        reference_date: datetime | None = None,
    ) -> list[AccountSignalSummary]:
        ref = reference_date or datetime.now(timezone.utc)
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=timezone.utc)

        by_importer: dict[str, list[ShipmentRecord]] = defaultdict(list)
        for rec in records:
            by_importer[rec.importer_domain.strip().lower()].append(rec)

        summaries: list[AccountSignalSummary] = []
        for domain, rows in by_importer.items():
            importer_name = rows[0].importer_name
            account = self.ontology.upsert_entity(
                "account",
                domain,
                display_name=importer_name,
                attributes={"website_url": f"https://{domain}", "hs_codes": sorted({r.hs_code for r in rows})},
            )

            supplier_counts: dict[str, int] = defaultdict(int)
            recent_qty = 0.0
            prior_qty = 0.0
            cutoff_90 = ref - timedelta(days=90)
            cutoff_180 = ref - timedelta(days=180)

            for r in rows:
                sup_key = r.supplier_name.strip().lower()
                supplier_counts[r.supplier_name.strip()] += 1
                supplier_ent = self.ontology.upsert_entity(
                    "supplier", sup_key, display_name=r.supplier_name.strip()
                )
                self.ontology.link_relation(
                    supplier_ent.id,
                    account.id,
                    "SUPPLIES_TO",
                    attributes={"hs_code": r.hs_code},
                    weight=float(supplier_counts[r.supplier_name.strip()]),
                )

                s_dt = r.shipment_date
                if s_dt.tzinfo is None:
                    s_dt = s_dt.replace(tzinfo=timezone.utc)
                if cutoff_90 <= s_dt <= ref:
                    recent_qty += r.quantity
                elif cutoff_180 <= s_dt < cutoff_90:
                    prior_qty += r.quantity

            total = len(rows)
            top_supplier, top_count = max(supplier_counts.items(), key=lambda x: x[1])
            top_share = round(top_count / total, 4) if total else 0.0

            emitted: list[str] = []
            score = 0.0

            if total >= 3 and top_share >= 0.80:
                _, created = self.ontology.record_signal(
                    account.id,
                    "SINGLE_SUPPLIER_RISK",
                    {"top_supplier": top_supplier, "share": top_share, "total_shipments": total},
                    signal_strength=min(0.95, top_share),
                    idempotency_key=f"single_sup:{domain}:{top_supplier}:{total}",
                    occurred_at=ref,
                    ttl_days=45,
                )
                emitted.append("SINGLE_SUPPLIER_RISK")
                score += 50.0

            if prior_qty > 0 and recent_qty <= prior_qty * 0.50:
                drop_ratio = round(1.0 - (recent_qty / prior_qty), 4)
                self.ontology.record_signal(
                    account.id,
                    "SHIPMENT_DROP",
                    {"prior_90d_qty": prior_qty, "recent_90d_qty": recent_qty, "drop_ratio": drop_ratio},
                    signal_strength=0.90,
                    idempotency_key=f"drop:{domain}:{ref.strftime('%Y-%m')}",
                    occurred_at=ref,
                    ttl_days=30,
                )
                emitted.append("SHIPMENT_DROP")
                score += 50.0

            tier = "A" if score >= 50.0 else ("B" if total >= 3 else "C")
            self.ontology.upsert_entity(
                "account",
                domain,
                priority_tier=tier,
                attributes={"signal_score": score, "top_supplier_share": top_share},
            )
            summaries.append(
                AccountSignalSummary(
                    account_entity_id=account.id,
                    company_domain=domain,
                    total_shipments=total,
                    top_supplier=top_supplier,
                    top_supplier_share=top_share,
                    recent_90d_qty=recent_qty,
                    prior_90d_qty=prior_qty,
                    signals_emitted=emitted,
                    priority_tier=tier,
                )
            )
        return summaries

"""Factory DNA knowledge registration into Ontology HARD_FACT memory."""

import re

from app.kernel.ontology import EntityRecord, OntologyService
from app.schemas.b2b import FactoryKnowledgeBase


def register_factory_dna(
    ontology: OntologyService, kb: FactoryKnowledgeBase
) -> EntityRecord:
    """Persist factory capabilities into Ontology HARD_FACT whitelist for anti-hallucination checks."""
    key = re.sub(r"\s+", "_", kb.factory_name.strip().lower())
    entity = ontology.upsert_entity(
        "factory_line",
        key,
        display_name=kb.factory_name,
        attributes=kb.model_dump(),
    )
    for std in kb.standards:
        norm = re.sub(r"\s+", " ", std.strip().upper())
        ontology.put_fact(entity.id, "HARD_FACT", f"standard:{norm}", norm)
    for cert in kb.certifications:
        norm = re.sub(r"\s+", " ", cert.strip().upper())
        ontology.put_fact(entity.id, "HARD_FACT", f"cert:{norm}", norm)
    for mat in kb.materials:
        norm = mat.strip()
        ontology.put_fact(entity.id, "HARD_FACT", f"material:{norm.lower()}", norm)
    ontology.put_fact(
        entity.id, "HARD_FACT", "lead_time_days", str(kb.standard_lead_time_days)
    )
    return entity

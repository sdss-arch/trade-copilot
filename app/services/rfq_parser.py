"""Complex English RFQ & industrial specification parser with Chinese workshop checklist."""

import re

from app.schemas.b2b import FactoryKnowledgeBase, RfqBreakdown

MATERIAL_RE = re.compile(
    r"\b(SUS\s*304|SUS\s*316L?|SS\s*304|SS\s*316L?|304|316L|316|Q235|45#|1045|4140|"
    r"6061-T6|7075|C36000|brass|stainless steel|carbon steel|alloy steel|aluminum)\b",
    re.IGNORECASE,
)
STANDARD_RE = re.compile(
    r"\b(DIN\s*\d+|ISO\s*\d+(?:-\d+)?|ASTM\s*[A-Z]\d+(?:-\d+)?|"
    r"ANSI\s*[A-Z0-9.\-]+|SAE\s*[A-Z0-9]+|RoHS|REACH|CE|UL)\b",
    re.IGNORECASE,
)
SURFACE_RE = re.compile(
    r"\b(zinc plated|hot[- ]dip galvanized|galvanized|anodized|black oxide|"
    r"powder coated|passivat(?:ed|ion)|nickel plated|chrome plated|polishing)\b",
    re.IGNORECASE,
)
THREAD_OR_DIM_RE = re.compile(
    r"(?:\bM\d+(?:\.\d+)?\s*[x×]\s*\d+(?:\.\d+)?\b|±\s*\d+(?:\.\d+)?\s*(?:mm|in|inch)?|"
    r"\b(?:OD|ID|L|length|dia)\s*[:=]?\s*\d+(?:\.\d+)?\s*(?:mm|cm|in|inch)\b)",
    re.IGNORECASE,
)
INCH_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:\"|\binch(?:es)?\b|\bin\b)", re.IGNORECASE)
QTY_RE = re.compile(
    r"\b(\d[\d,]*\s*(?:pcs|pieces|units|sets|kits|tons|kg))\b",
    re.IGNORECASE,
)
INCOTERM_RE = re.compile(r"\b(EXW|FOB|CIF|CFR|CNF|DDP|DAP|FCA)\b", re.IGNORECASE)
LEAD_TIME_DAYS_RE = re.compile(r"\b(?:within|in|lead\s*time[:\s]*)\s*(\d+)\s*days?\b", re.IGNORECASE)
LEAD_TIME_WEEKS_RE = re.compile(r"\b(?:within|in|lead\s*time[:\s]*)\s*(\d+)\s*weeks?\b", re.IGNORECASE)
ZIP_OR_PORT_RE = re.compile(
    r"\b(?:port|los angeles|long beach|rotterdam|hamburg|houston|new york|zip|postal|\d{5})\b",
    re.IGNORECASE,
)


def _infer_product_name(text: str) -> str:
    for line in text.splitlines():
        clean = line.strip()
        if not clean:
            continue
        lower = clean.lower()
        if lower.startswith("subject:"):
            return clean.split(":", 1)[1].strip()[:80]
        if any(
            kw in lower
            for kw in ("rfq", "quote", "quotation", "bolt", "valve", "shaft", "bracket", "flange", "machined")
        ):
            return clean[:80]
    return "Industrial Component RFQ"


def parse_rfq_text(
    raw_text: str,
    factory: FactoryKnowledgeBase | None = None,
) -> RfqBreakdown:
    """Parse an English RFQ/spec sheet into Chinese workshop checklist + risk warnings + reply."""
    materials = sorted({m.strip() for m in MATERIAL_RE.findall(raw_text)})
    standards = sorted({re.sub(r"\s+", " ", s.strip().upper()) for s in STANDARD_RE.findall(raw_text)})
    surfaces = sorted({s.strip().lower() for s in SURFACE_RE.findall(raw_text)})
    dimensions = sorted({d.strip() for d in THREAD_OR_DIM_RE.findall(raw_text)})
    quantities = sorted({q.strip() for q in QTY_RE.findall(raw_text)})
    incoterms = sorted({i.strip().upper() for i in INCOTERM_RE.findall(raw_text)})

    inch_hints: list[str] = []
    seen_inches: set[str] = set()
    for val_str in INCH_RE.findall(raw_text):
        if val_str in seen_inches:
            continue
        seen_inches.add(val_str)
        mm_val = round(float(val_str) * 25.4, 2)
        inch_hints.append(f'{val_str}" ≈ {mm_val} mm')

    lead_days: int | None = None
    if m_days := LEAD_TIME_DAYS_RE.search(raw_text):
        lead_days = int(m_days.group(1))
    elif m_weeks := LEAD_TIME_WEEKS_RE.search(raw_text):
        lead_days = int(m_weeks.group(1)) * 7

    warnings: list[str] = []
    clarification_questions: list[str] = []

    lower_mats = {m.lower() for m in materials}
    if "stainless steel" in lower_mats and not any(
        g in lower_mats for g in ("304", "sus304", "sus 304", "ss304", "316", "316l", "sus316", "sus 316")
    ):
        warnings.append("材质风险：买家只写了 stainless steel，未明确 304 还是 316L（原料价差较大）")
        clarification_questions.append(
            "Could you confirm the exact stainless steel grade required (e.g., AISI 304 vs. 316L)?"
        )
    if not materials:
        warnings.append("缺失材质信息：询盘未提及具体材料牌号")
        clarification_questions.append("Could you specify the material grade for this item?")

    if not dimensions and not inch_hints:
        warnings.append("缺失图纸/关键尺寸：请向买家索取 2D/3D 图纸（STEP/PDF）及关键公差")
        clarification_questions.append(
            "Please share the 2D/3D engineering drawing (PDF/STEP) with critical tolerances."
        )

    if not surfaces:
        warnings.append("未明确表面处理工艺（电镀/氧化/钝化/本色），影响表面处理外协成本")
        clarification_questions.append(
            "Do you require a specific surface finish or salt-spray rating (e.g., zinc plating, passivation)?"
        )

    if any(term in incoterms for term in ("DDP", "DAP", "CIF")) and not ZIP_OR_PORT_RE.search(raw_text):
        warnings.append(f"物流风险：买家要求 {'/'.join(incoterms)} 条款，但未提供目的港或收货邮编")
        clarification_questions.append(
            f"For {'/'.join(incoterms)} pricing, please share your destination port or delivery ZIP/postal code."
        )

    if lead_days is not None and factory and lead_days < factory.standard_lead_time_days:
        warnings.append(
            f"交期预警：买家要求 {lead_days} 天交货，短于工厂常规交期 {factory.standard_lead_time_days} 天"
        )
        clarification_questions.append(
            f"Our standard production lead time is around {factory.standard_lead_time_days} days; "
            "is a split shipment acceptable if expedited delivery is needed?"
        )

    product_name = _infer_product_name(raw_text)
    checklist_lines = [
        f"【产品名称】{product_name}",
        f"【材质牌号】{', '.join(materials) or '未注明（需确认）'}",
        f"【尺寸/公差】{', '.join(dimensions) or '未提取到'}",
        f"【英制换算】{', '.join(inch_hints) or '无英制尺寸'}",
        f"【表面处理】{', '.join(surfaces) or '未注明（需确认）'}",
        f"【执行标准】{', '.join(standards) or '未注明'}",
        f"【采购数量】{', '.join(quantities) or '未注明'}",
        f"【贸易术语】{', '.join(incoterms) or '未注明'}",
        f"【期望交期】{f'{lead_days} 天' if lead_days is not None else '未注明'}",
        "【风险与待确认项】" + (" | ".join(warnings) if warnings else "参数完整，可直接转车间核价"),
    ]

    if clarification_questions:
        bullets = "\n".join(f"- {q}" for q in clarification_questions)
        reply_en = (
            "Hi,\n\n"
            f"Thanks for sending over the RFQ for {product_name}. "
            "Our engineering team is reviewing the specs now. To prepare an accurate quotation "
            "without assumptions, could you clarify the following points?\n\n"
            f"{bullets}\n\n"
            "Once confirmed, we will revert promptly with our detailed cost breakdown and lead time.\n\n"
            "Best regards,"
        )
    else:
        reply_en = (
            "Hi,\n\n"
            f"Thanks for the clear specifications on {product_name}. "
            "Our engineering and production teams have all key parameters and are finalizing the "
            "quotation now. We will follow up shortly with unit pricing, tooling details (if any), "
            "and exact lead time.\n\n"
            "Best regards,"
        )

    return RfqBreakdown(
        product_name=product_name,
        materials=materials,
        dimensions_and_tolerances=dimensions,
        inch_to_mm_hints=inch_hints,
        surface_treatments=surfaces,
        standards=standards,
        quantities=quantities,
        incoterms=incoterms,
        requested_lead_time_days=lead_days,
        missing_info_warnings=warnings,
        workshop_checklist_zh="\n".join(checklist_lines),
        clarification_reply_en=reply_en,
    )

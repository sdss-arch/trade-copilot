"""Multimodal VLM engineering drawing extractor for scanned PDFs and CAD snapshots."""

from abc import ABC, abstractmethod
import base64
import json
from pathlib import Path
import httpx
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.schemas.b2b import FactoryKnowledgeBase, RfqBreakdown
from app.services.document_reader import PdfPageRenderer, inspect_document
from app.services.rfq_parser import parse_rfq_text


class VlmDrawingExtraction(BaseModel):
    """Structured specs extracted by a Vision-Language Model from a drawing image."""

    product_name: str | None = None
    materials: list[str] = Field(default_factory=list)
    dimensions_and_tolerances: list[str] = Field(default_factory=list)
    surface_treatments: list[str] = Field(default_factory=list)
    standards: list[str] = Field(default_factory=list)
    gd_and_t_notes: list[str] = Field(default_factory=list)


class VlmDrawingExtractor(ABC):
    @abstractmethod
    async def extract_from_images(self, images: list[bytes]) -> VlmDrawingExtraction:
        """Extract engineering tolerances, materials, and GD&T notes from drawing images."""


class NoopVlmExtractor(VlmDrawingExtractor):
    async def extract_from_images(self, images: list[bytes]) -> VlmDrawingExtraction:
        return VlmDrawingExtraction()


class OpenAIVisionDrawingExtractor(VlmDrawingExtractor):
    """OpenAI-compatible Vision API adapter for scanned CAD/PDF engineering drawings."""

    def __init__(self, api_key: str, base_url: str, model: str, timeout: float = 30.0) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    async def extract_from_images(self, images: list[bytes]) -> VlmDrawingExtraction:
        if not images:
            return VlmDrawingExtraction()
        content: list[dict] = [
            {
                "type": "text",
                "text": (
                    "Extract industrial engineering specifications from these drawing pages. "
                    "Return strict JSON with keys: product_name, materials, dimensions_and_tolerances, "
                    "surface_treatments, standards, gd_and_t_notes."
                ),
            }
        ]
        for img_bytes in images[:3]:
            b64 = base64.b64encode(img_bytes).decode("ascii")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"},
                }
            )
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "messages": [{"role": "user", "content": content}],
                    "temperature": 0.1,
                    "response_format": {"type": "json_object"},
                },
            )
            resp.raise_for_status()
            raw = resp.json()["choices"][0]["message"]["content"]
            return VlmDrawingExtraction.model_validate(json.loads(raw))


def build_vlm_extractor(settings: Settings) -> VlmDrawingExtractor:
    if settings.llm_api_key:
        return OpenAIVisionDrawingExtractor(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            model=settings.vlm_model,
        )
    return NoopVlmExtractor()


async def parse_rfq_artifact(
    *,
    raw_text: str | None = None,
    file_path: str | Path | None = None,
    factory: FactoryKnowledgeBase | None = None,
    vlm_extractor: VlmDrawingExtractor | None = None,
    pdf_renderer: PdfPageRenderer | None = None,
) -> RfqBreakdown:
    """Parse text, native PDF, pure-vector CAD PDF, or scanned engineering drawing via VLM."""
    inspection = inspect_document(file_path, pdf_renderer=pdf_renderer) if file_path else None
    text_corpus = (raw_text or "") + ("\n" + inspection.text if inspection and inspection.text else "")
    breakdown = parse_rfq_text(text_corpus.strip(), factory=factory)

    if inspection and inspection.is_low_text_density:
        vlm_notes: list[str] = []
        if vlm_extractor and inspection.image_bytes_list:
            vlm_res = await vlm_extractor.extract_from_images(inspection.image_bytes_list)
            if vlm_res.product_name and breakdown.product_name == "Industrial Component RFQ":
                breakdown.product_name = vlm_res.product_name
            breakdown.materials = sorted(set(breakdown.materials) | set(vlm_res.materials))
            breakdown.dimensions_and_tolerances = sorted(
                set(breakdown.dimensions_and_tolerances) | set(vlm_res.dimensions_and_tolerances)
            )
            breakdown.surface_treatments = sorted(
                set(breakdown.surface_treatments) | set(vlm_res.surface_treatments)
            )
            breakdown.standards = sorted(set(breakdown.standards) | set(vlm_res.standards))
            vlm_notes = vlm_res.gd_and_t_notes
        elif inspection.is_vector_only_pdf and not inspection.image_bytes_list:
            breakdown.missing_info_warnings.append(
                "纯矢量 CAD PDF（无文本层且无内嵌位图）：当前未启用矢量渲染器，请安装 pypdfium2 或人工核对原图"
            )
        elif not inspection.image_bytes_list and not text_corpus.strip():
            breakdown.missing_info_warnings.append(
                "扫描件无文本层且未提取到位图：请人工打开原图核对尺寸公差"
            )

        if vlm_notes or (vlm_extractor and inspection.image_bytes_list):
            suffix = f"（形位公差/GD&T: {', '.join(vlm_notes)}）" if vlm_notes else ""
            breakdown.missing_info_warnings.append(
                f"图纸视觉抽取提示：本文件为低文本密度工程图纸，请车间技术员对比原图二次复核尺寸公差{suffix}"
            )
            breakdown.workshop_checklist_zh += (
                f"\n【视觉图纸补充】材质={', '.join(breakdown.materials) or '未识别'} | "
                f"尺寸公差={', '.join(breakdown.dimensions_and_tolerances) or '未识别'}"
                + (f" | GD&T={', '.join(vlm_notes)}" if vlm_notes else "")
            )
    return breakdown

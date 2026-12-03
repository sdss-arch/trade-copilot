"""Commercial-safe document extraction (.txt, .pdf via BSD pypdf, vector raster via pypdfium2, .docx via MIT)."""

from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Protocol


class PdfPageRenderer(Protocol):
    """Renders vector PDF pages to PNG bytes when no text layer or embedded bitmap exists."""

    def render_pages_to_png(self, pdf_bytes: bytes, max_pages: int = 3, scale: float = 2.0) -> list[bytes]:
        """Return list of PNG image bytes for up to max_pages pages."""


class Pypdfium2PageRenderer:
    """Apache-2.0 / BSD-3-Clause vector PDF renderer powered by pypdfium2."""

    def render_pages_to_png(self, pdf_bytes: bytes, max_pages: int = 3, scale: float = 2.0) -> list[bytes]:
        import pypdfium2 as pdfium  # lazy import so core env works without pypdfium2

        pdf = pdfium.PdfDocument(pdf_bytes)
        pngs: list[bytes] = []
        try:
            for idx in range(min(len(pdf), max_pages)):
                page = pdf[idx]
                bitmap = page.render(scale=scale)
                pil_img = bitmap.to_pil()
                buf = BytesIO()
                pil_img.save(buf, format="PNG")
                pngs.append(buf.getvalue())
                page.close()
        finally:
            pdf.close()
        return pngs


def default_pdf_renderer() -> PdfPageRenderer | None:
    """Return Pypdfium2PageRenderer if pypdfium2 is installed, else None."""
    try:
        import pypdfium2  # noqa: F401
        return Pypdfium2PageRenderer()
    except ImportError:
        return None


@dataclass
class DocumentInspection:
    text: str
    page_count: int = 1
    is_low_text_density: bool = False
    is_vector_only_pdf: bool = False
    image_bytes_list: list[bytes] = field(default_factory=list)


def inspect_pdf_bytes(
    data: bytes,
    min_chars_per_page: int = 40,
    renderer: PdfPageRenderer | None = None,
    max_render_pages: int = 3,
    auto_render: bool = True,
) -> DocumentInspection:
    """Extract text, embedded bitmaps, and rasterize pure-vector CAD PDFs when needed."""
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data))
    pages_text: list[str] = []
    images: list[bytes] = []

    for page in reader.pages:
        pages_text.append(page.extract_text() or "")
        for img in getattr(page, "images", []):
            images.append(img.data)

    combined = "\n".join(pages_text).strip()
    page_count = max(1, len(reader.pages))
    low_density = (len(combined) / page_count) < min_chars_per_page
    vector_only = low_density and not images

    if vector_only:
        active_renderer = renderer if renderer is not None else (
            default_pdf_renderer() if auto_render else None
        )
        if active_renderer is not None:
            images = active_renderer.render_pages_to_png(data, max_pages=max_render_pages)

    return DocumentInspection(
        text=combined,
        page_count=page_count,
        is_low_text_density=low_density,
        is_vector_only_pdf=vector_only,
        image_bytes_list=images,
    )


def extract_text_from_docx_bytes(data: bytes) -> str:
    """Extract plain text from DOCX bytes using MIT python-docx."""
    from docx import Document

    doc = Document(BytesIO(data))
    lines = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                lines.append(" | ".join(cells))
    return "\n".join(lines).strip()


def inspect_document(
    file_path: str | Path,
    pdf_renderer: PdfPageRenderer | None = None,
) -> DocumentInspection:
    """Inspect .txt/.md/.pdf/.docx/.png/.jpg files for text or drawing images."""
    path = Path(file_path)
    suffix = path.suffix.lower()
    raw = path.read_bytes()
    if suffix == ".pdf":
        return inspect_pdf_bytes(raw, renderer=pdf_renderer)
    if suffix == ".docx":
        return DocumentInspection(text=extract_text_from_docx_bytes(raw))
    if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        return DocumentInspection(
            text="", page_count=1, is_low_text_density=True, image_bytes_list=[raw]
        )
    return DocumentInspection(text=raw.decode("utf-8", errors="replace").strip())

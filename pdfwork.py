import io

import fitz  # PyMuPDF
from PIL import Image

from torii import image_ext

MAX_PIXELS = 40_000_000  # xotira (Render 512 MB) uchun
MAX_SIDE = 30_000


def pdf_page_count(data: bytes) -> int:
    with fitz.open(stream=data, filetype="pdf") as doc:
        return doc.page_count


def open_pdf(data: bytes):
    return fitz.open(stream=data, filetype="pdf")


def render_page(doc, index: int, dpi: int = 150, quality: int = 90) -> bytes:
    """PDF sahifasini JPEG rasmga aylantiradi."""
    page = doc[index]
    zoom = dpi / 72
    w, h = page.rect.width * zoom, page.rect.height * zoom
    scale = min(1.0, (MAX_PIXELS / (w * h)) ** 0.5, MAX_SIDE / max(w, h))
    zoom *= scale
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    return pix.tobytes("jpg", jpg_quality=quality)


def new_pdf():
    return fitz.open()


def add_image(out, raw: bytes) -> None:
    """Rasmni natijaviy PDF'ning yangi sahifasi sifatida qo'shadi."""
    ext = image_ext(raw)
    try:
        img = fitz.open(stream=raw, filetype=None if ext == "bin" else ext)
        pdf_bytes = img.convert_to_pdf()
    except Exception:
        # MuPDF tanimagan format (masalan webp) -> Pillow orqali JPEG
        buf = io.BytesIO()
        Image.open(io.BytesIO(raw)).convert("RGB").save(buf, "JPEG", quality=92)
        img = fitz.open(stream=buf.getvalue(), filetype="jpg")
        pdf_bytes = img.convert_to_pdf()
    out.insert_pdf(fitz.open("pdf", pdf_bytes))

import io

import fitz  # PyMuPDF
from PIL import Image

from torii import image_ext


def pdf_page_count(data: bytes) -> int:
    with fitz.open(stream=data, filetype="pdf") as doc:
        return doc.page_count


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

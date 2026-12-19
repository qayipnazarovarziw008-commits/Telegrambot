"""Alohida jarayon: PDF sahifasini JPEG'ga aylantirib stdout'ga yozadi.
Asosiy bot bloklanmasligi va xotira alohida bo'lishi uchun ishlatiladi."""
import sys

import fitz  # PyMuPDF

MAX_PIXELS = 6_000_000
MAX_SIDE = 30_000
DPI = 150
QUALITY = 90


def main() -> None:
    path, index = sys.argv[1], int(sys.argv[2])
    with fitz.open(path) as doc:
        page = doc[index]
        zoom = DPI / 72
        w, h = page.rect.width * zoom, page.rect.height * zoom
        zoom *= min(1.0, (MAX_PIXELS / (w * h)) ** 0.5, MAX_SIDE / max(w, h))
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        sys.stdout.buffer.write(pix.tobytes("jpg", jpg_quality=QUALITY))


if __name__ == "__main__":
    main()

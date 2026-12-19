import asyncio
import base64
import json
import mimetypes

import aiohttp

API_URL = "https://api.toriitranslate.com/api/v2/upload"


class ToriiError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # HTTP status (agar bo'lsa)


def image_ext(raw: bytes) -> str:
    if raw[:3] == b"\xff\xd8\xff":
        return "jpg"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    return "bin"


async def translate_image(api_key: str, data: bytes, filename: str, target_lang: str):
    """Rasmni Torii orqali tarjima qiladi. Qaytaradi: (rasm baytlari, credits)."""
    form = aiohttp.FormData()
    ctype = mimetypes.guess_type(filename)[0] or "image/jpeg"
    form.add_field("file", data, filename=filename, content_type=ctype)
    form.add_field("target_lang", target_lang)
    headers = {"Authorization": f"Bearer {api_key}"}
    timeout = aiohttp.ClientTimeout(total=180)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(API_URL, data=form, headers=headers) as resp:
                body = await resp.text()
                status = resp.status
    except asyncio.TimeoutError as e:
        raise ToriiError("Torii javob bermadi (vaqt tugadi)") from e
    except aiohttp.ClientError as e:
        raise ToriiError(f"Tarmoq xatosi: {type(e).__name__}") from e
    if status != 200:
        raise ToriiError(f"HTTP {status}: {body[:300]}", status)
    try:
        js = json.loads(body)
    except ValueError:
        raise ToriiError(f"Javob JSON emas: {body[:200]}")
    img = js.get("image") if isinstance(js, dict) else None
    if not isinstance(img, str) or not img:
        keys = list(js.keys()) if isinstance(js, dict) else type(js).__name__
        raise ToriiError(f"Javobda 'image' yo'q. Kelgan maydonlar: {keys}")
    if img.startswith("data:"):
        img = img.split(",", 1)[1]
    try:
        raw = base64.b64decode(img, validate=True)
    except ValueError:
        raise ToriiError("'image' Base64 emas")
    return raw, js.get("credits")

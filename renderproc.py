import asyncio
import os
import sys

RENDER_WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "render_worker.py")


async def render_page_async(path: str, index: int, worker: str = RENDER_WORKER, timeout: float = 120) -> bytes:
    """Sahifani alohida jarayonda rasmga aylantiradi (asosiy event loop bloklanmaydi)."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, worker, path, str(index),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError("rasmga aylantirish vaqti tugadi")
    if proc.returncode != 0:
        tail = err[-150:].decode(errors="ignore").strip()
        raise RuntimeError(f"rasmga aylantirish xatosi (kod {proc.returncode}) {tail}")
    if not out:
        raise RuntimeError("rasmga aylantirish bo'sh natija berdi")
    return out

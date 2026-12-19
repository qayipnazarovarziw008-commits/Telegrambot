import asyncio
import gc
import logging
import os
import resource
import tempfile
import time

import asyncpg
from aiogram import Bot
from aiogram.types import BufferedInputFile

from pdfwork import add_image, new_pdf
from renderproc import render_page_async
from torii import ToriiError, translate_image
from utils import plan_parts

log = logging.getLogger("jobs")

TG_LIMIT = 49 * 1024 * 1024  # Telegram bot yuborish chegarasi ~50 MB
PART_TARGET = 45 * 1024 * 1024  # bo'laklash uchun maqsadli hajm
MAX_ATTEMPTS = 3  # har bir sahifa uchun urinishlar
RETRY_DELAYS = (3, 10)  # urinishlar orasida kutish (soniya)
MAX_CONSECUTIVE_FAILS = 3  # ketma-ket 3 sahifa xato bo'lsa vazifa to'xtaydi
FATAL_STATUSES = (401, 403)  # kalit rad etildi — qayta urinish befoyda

_wake = asyncio.Event()


def wake() -> None:
    """Navbatga yangi vazifa qo'shilganda ishchini uyg'otadi."""
    _wake.set()


async def worker(bot: Bot, pool: asyncpg.Pool, lang: str, admin_id: int, get_key):
    """Navbat ishchisi: vazifalarni birin-ketin bajaradi. DB — yagona haqiqat manbai."""
    # Qayta ishga tushganda yarim qolgan vazifalar navbatga qaytadi (tayyor sahifalar saqlanadi)
    # Ketma-ket 3 marta qulagan vazifa to'xtatiladi (kredit yo'qolmasligi uchun)
    stuck = await pool.fetch(
        """UPDATE translation_jobs SET status='failed', updated_at=now(),
               error='Bot qayta-qayta to''xtadi (xotira yetishmasligi?)'
           WHERE status='running' AND restarts >= 2 RETURNING id, chat_id"""
    )
    for r in stuck:
        try:
            await bot.send_message(
                r["chat_id"] or admin_id,
                f"#{r['id']}: bot 3 marta qulagani uchun to'xtatildi (xotira yetishmasligi mumkin). /retry {r['id']}",
            )
        except Exception:
            pass
    n = await pool.fetchval(
        "WITH r AS (UPDATE translation_jobs SET status='pending', restarts=restarts+1 WHERE status='running' RETURNING 1) SELECT COUNT(*) FROM r"
    )
    if n:
        log.info("%s ta yarim qolgan vazifa navbatga qaytarildi", n)
    while True:
        try:
            _wake.clear()
            job_id = await pool.fetchval(
                """UPDATE translation_jobs SET status='running', updated_at=now()
                   WHERE id = (SELECT id FROM translation_jobs WHERE status='pending'
                               ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
                   RETURNING id"""
            )
            if job_id is None:
                try:
                    await asyncio.wait_for(_wake.wait(), timeout=30)
                except asyncio.TimeoutError:
                    pass
                continue
            try:
                await _run(bot, pool, job_id, admin_id, lang, get_key)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.error("job %s xatosi: %s: %s", job_id, type(e).__name__, str(e)[:200])
                await _fail(bot, pool, await _chat(pool, job_id, admin_id), job_id,
                            f"to'xtadi ({type(e).__name__})")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error("worker xatosi: %s: %s", type(e).__name__, str(e)[:200])
            await asyncio.sleep(5)


async def _chat(pool, job_id, admin_id) -> int:
    return await pool.fetchval("SELECT chat_id FROM translation_jobs WHERE id=$1", job_id) or admin_id


async def _fail(bot, pool, chat_id, job_id, text: str):
    await pool.execute(
        "UPDATE translation_jobs SET status='failed', error=$2, updated_at=now() WHERE id=$1 AND status<>'cancelled'",
        job_id, text[:300],
    )
    try:
        await bot.send_message(chat_id, f"#{job_id}: {text}\nQayta urinish: /retry {job_id}")
    except Exception:
        pass


async def _stage(msg, text: str):
    try:
        await msg.edit_text(text)
    except Exception:
        pass


async def _page_failed(pool, job_id, n, text: str):
    await pool.execute(
        "UPDATE translation_pages SET status='failed', error=$3 WHERE job_id=$1 AND page_no=$2",
        job_id, n, text[:300],
    )


async def _translate_with_retry(api_key, src, n, lang):
    last = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return await translate_image(api_key, src, f"page{n}.jpg", lang)
        except ToriiError as e:
            last = e
            if e.status in FATAL_STATUSES:
                raise
            log.warning("sahifa %s, urinish %s/%s: %s", n, attempt, MAX_ATTEMPTS, str(e)[:120])
            if attempt < MAX_ATTEMPTS:
                await asyncio.sleep(RETRY_DELAYS[attempt - 1])
    raise last


async def _run(bot, pool, job_id, admin_id, lang, get_key):
    job = await pool.fetchrow(
        "SELECT source_file_id, total_pages, manhwa_id, file_name, chat_id FROM translation_jobs WHERE id=$1",
        job_id,
    )
    chat_id = job["chat_id"] or admin_id
    total = job["total_pages"]
    api_key = await get_key()
    if not api_key:
        await _fail(bot, pool, chat_id, job_id, "API Key yo'q. Avval /apikey.")
        return
    msg = await bot.send_message(chat_id, f"#{job_id}: boshlandi...")
    buf = await bot.download(job["source_file_id"])
    fd, path = tempfile.mkstemp(suffix=".pdf")
    with os.fdopen(fd, "wb") as f:
        f.write(buf.read())
    del buf
    rows = await pool.fetch(
        "SELECT page_no FROM translation_pages WHERE job_id=$1 AND status<>'done' ORDER BY page_no", job_id
    )
    fails, fatal = 0, None
    try:
        for r in rows:
            n = r["page_no"]
            if await pool.fetchval("SELECT status FROM translation_jobs WHERE id=$1", job_id) == "cancelled":
                await bot.send_message(chat_id, f"#{job_id}: bekor qilindi.")
                return
            t0 = time.monotonic()
            await _stage(msg, f"#{job_id}: {n}-sahifa rasmga aylantirilmoqda...")
            try:
                src = await render_page_async(path, n - 1)
                await _stage(msg, f"#{job_id}: {n}-sahifa Torii'ga yuborildi ({len(src) // 1024} KB)...")
                out, _ = await _translate_with_retry(api_key, src, n, lang)
            except ToriiError as e:
                await _page_failed(pool, job_id, n, str(e))
                if e.status in FATAL_STATUSES:
                    fatal = e
                    break
                fails += 1
                if fails >= MAX_CONSECUTIVE_FAILS:
                    break
                continue
            except Exception as e:  # render xatosi va boshqa kutilmagan holatlar
                await _page_failed(pool, job_id, n, f"{type(e).__name__}: {e}")
                fails += 1
                if fails >= MAX_CONSECUTIVE_FAILS:
                    break
                continue
            fails = 0
            await pool.execute(
                "UPDATE translation_pages SET status='done', image=$3, error=NULL WHERE job_id=$1 AND page_no=$2",
                job_id, n, out,
            )
            done = await pool.fetchval(
                """UPDATE translation_jobs SET updated_at=now(),
                       done_pages=(SELECT COUNT(*) FROM translation_pages WHERE job_id=$1 AND status='done')
                   WHERE id=$1 RETURNING done_pages""",
                job_id,
            )
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
            log.info("job %s: sahifa %s tayyor (%s/%s), xotira ~%s MB", job_id, n, done, total, rss)
            del src, out
            gc.collect()
            await _stage(msg, f"#{job_id}: tarjima {done}/{total}")
            await asyncio.sleep(max(0.0, 1.0 - (time.monotonic() - t0)))  # Torii: 1 so'rov/soniya
    finally:
        try:
            os.remove(path)
        except OSError:
            pass

    if fatal:
        await _fail(bot, pool, chat_id, job_id,
                    f"Torii kalitni rad etdi ({fatal}). Kalitni /apikey bilan yangilang.")
        return
    done = await pool.fetchval(
        "SELECT COUNT(*) FROM translation_pages WHERE job_id=$1 AND status='done'", job_id
    )
    if done < total:
        bad = await pool.fetch(
            "SELECT page_no, error FROM translation_pages WHERE job_id=$1 AND status='failed' ORDER BY page_no", job_id
        )
        pages = ", ".join(str(b["page_no"]) for b in bad) or "-"
        last = ((bad[-1]["error"] if bad else "") or "")[:200]
        await _fail(bot, pool, chat_id, job_id, f"{done}/{total} sahifa tayyor. Xato sahifalar: {pages}\n{last}")
        return

    await msg.edit_text(f"#{job_id}: PDF yig'ilmoqda...")
    await _deliver(bot, pool, job, job_id, chat_id, total)


async def _deliver(bot, pool, job, job_id, chat_id, total):
    sizes = [r["s"] for r in await pool.fetch(
        "SELECT octet_length(image) AS s FROM translation_pages WHERE job_id=$1 ORDER BY page_no", job_id)]
    parts = plan_parts(sizes, PART_TARGET)
    fname = job["file_name"] or f"chapter_{job_id}.pdf"
    stem = fname[:-4] if fname.lower().endswith(".pdf") else fname
    target, thread, title = chat_id, None, None
    if job["manhwa_id"]:
        t = await pool.fetchrow(
            """SELECT t.chat_id, t.topic_id, m.title FROM topics t
               JOIN manhwa m ON m.id = t.manhwa_id WHERE t.manhwa_id = $1""",
            job["manhwa_id"],
        )
        if t:
            target, thread, title = t["chat_id"], t["topic_id"], t["title"]
    total_mb = 0.0
    for i, (a, b) in enumerate(parts, 1):
        pdf = new_pdf()
        for n in range(a, b + 1):
            img = await pool.fetchval(
                "SELECT image FROM translation_pages WHERE job_id=$1 AND page_no=$2", job_id, n)
            await asyncio.to_thread(add_image, pdf, bytes(img))
        data = pdf.tobytes(garbage=3, deflate=True)
        pdf.close()
        mb = len(data) / 1024 / 1024
        total_mb += mb
        if len(data) > TG_LIMIT:
            await pool.execute(
                "UPDATE translation_jobs SET status='too_large', error=$2, updated_at=now() WHERE id=$1",
                job_id, f"qism {i}: {mb:.1f} MB (>49 MB)",
            )
            await bot.send_message(chat_id, f"#{job_id}: {i}-qism {mb:.1f} MB — Telegram chegarasidan katta. Sahifalar bazada saqlandi.")
            return
        name = f"{stem}.pdf" if len(parts) == 1 else f"{stem}_part{i}.pdf"
        label = f"{title}\n{name}" if title else f"#{job_id} {name}"
        if len(parts) > 1:
            label += f" ({i}/{len(parts)})"
        await bot.send_document(target, BufferedInputFile(data, filename=name),
                                message_thread_id=thread, caption=label)
        await asyncio.sleep(1)
    await pool.execute("UPDATE translation_jobs SET status='done', updated_at=now() WHERE id=$1 AND status='running'", job_id)
    await pool.execute("UPDATE translation_pages SET image=NULL WHERE job_id=$1", job_id)
    where = f"«{title}» Topic'iga yuborildi" if title else "sizga yuborildi"
    extra = "" if job["manhwa_id"] is None or title else " (manhwa Topic'i topilmadi)"
    await bot.send_message(chat_id, f"#{job_id}: tayyor ✅ {where}{extra}. {total} sahifa, {len(parts)} fayl, {total_mb:.1f} MB")

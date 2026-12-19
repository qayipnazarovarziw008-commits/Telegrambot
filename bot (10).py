import asyncio
import hashlib
import logging
import os

import asyncpg
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (BufferedInputFile, CallbackQuery, FSInputFile, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message, ErrorEvent)
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web
from cryptography.fernet import Fernet, InvalidToken

import jobs
from matching import detect_name, find_matches
from panel import build_text, keyboard as panel_keyboard
from pdfwork import pdf_page_count
from torii import ToriiError, image_ext, translate_image

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bot")

# --- Environment Variables (kodga hech narsa yozilmaydi) ---
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
DATABASE_URL = os.environ["DATABASE_URL"]
PORT = int(os.getenv("PORT", "10000"))  # Render PORT ni o'zi beradi
BASE_URL = (os.getenv("WEBHOOK_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
FORUM_CHAT_ID = int(os.getenv("FORUM_CHAT_ID") or 0)  # forum guruh ID (-100...)
TARGET_LANG = os.getenv("TORII_TARGET_LANG", "uz")

# Torii kaliti shu kalit bilan shifrlanadi (Render env'da saqlanadi)
fernet = Fernet(os.environ["DATA_ENCRYPTION_KEY"].encode())

WEBHOOK_PATH = "/webhook"
WEBHOOK_SECRET = hashlib.sha256(BOT_TOKEN.encode()).hexdigest()[:32]

router = Router()  # hamma uchun (/start)
admin_router = Router()  # faqat ADMIN_ID
admin_router.message.filter(F.from_user.id == ADMIN_ID)
admin_router.callback_query.filter(F.from_user.id == ADMIN_ID)


class ApiKeyForm(StatesGroup):
    waiting_key = State()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT PRIMARY KEY,
    username TEXT,
    full_name TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS manhwa (
    id SERIAL PRIMARY KEY,
    title TEXT NOT NULL UNIQUE,
    name_en TEXT,
    name_uz TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS topics (
    id SERIAL PRIMARY KEY,
    manhwa_id INT NOT NULL UNIQUE REFERENCES manhwa(id) ON DELETE CASCADE,
    chat_id BIGINT NOT NULL,
    topic_id BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_settings (
    name TEXT PRIMARY KEY,
    value_encrypted TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS translation_jobs (
    id SERIAL PRIMARY KEY,
    manhwa_id INT REFERENCES manhwa(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source_file_id TEXT,
    total_pages INT NOT NULL DEFAULT 0,
    done_pages INT NOT NULL DEFAULT 0,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS translation_pages (
    id SERIAL PRIMARY KEY,
    job_id INT NOT NULL REFERENCES translation_jobs(id) ON DELETE CASCADE,
    page_no INT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    file_path TEXT,
    error TEXT,
    UNIQUE (job_id, page_no)
);
ALTER TABLE translation_pages ADD COLUMN IF NOT EXISTS image BYTEA;
ALTER TABLE manhwa ADD COLUMN IF NOT EXISTS aliases TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE translation_jobs ADD COLUMN IF NOT EXISTS file_name TEXT;
ALTER TABLE translation_jobs ADD COLUMN IF NOT EXISTS chat_id BIGINT;
ALTER TABLE translation_jobs ADD COLUMN IF NOT EXISTS restarts INT NOT NULL DEFAULT 0;
"""

class NewForm(StatesGroup):
    waiting_poster = State()
    waiting_en = State()
    waiting_uz = State()


class TrForm(StatesGroup):
    waiting_pdf = State()
    choosing = State()


class PdfForm(StatesGroup):
    waiting_pdf = State()


class TestForm(StatesGroup):
    waiting_image = State()


API_KEY_NAME = "torii_api_key"


async def get_api_key(pool: asyncpg.Pool) -> str | None:
    """Keyingi bosqichlar uchun: kalitni faqat vaqtincha xotirada ochadi."""
    enc = await pool.fetchval(
        "SELECT value_encrypted FROM api_settings WHERE name = $1", API_KEY_NAME
    )
    if not enc:
        return None
    try:
        return fernet.decrypt(enc.encode()).decode()
    except InvalidToken:
        return None


@router.message(CommandStart())
async def start(message: Message, pool: asyncpg.Pool):
    u = message.from_user
    await pool.execute(
        """INSERT INTO users (user_id, username, full_name)
           VALUES ($1, $2, $3)
           ON CONFLICT (user_id) DO UPDATE
           SET username = EXCLUDED.username, full_name = EXCLUDED.full_name""",
        u.id, u.username, u.full_name,
    )
    await message.answer(f"Salom, {u.full_name}! Bot ishlayapti ✅")


@admin_router.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer(
        "/apikey — Torii API Key kiritish/almashtirish\n"
        "/apistatus — kalit holati\n"
        "/manhwa — manhwalar ro'yxati\n"
        "/jobs — tarjima vazifalari\n"
        "/stats — statistika\n"
        "/new — yangi manhwa + Topic\n"
        "/chatid — joriy chat ID (forum guruhda yuboring)\n"
        "/forumtest — forum sozlamasini tekshirish (kreditsiz)\n"
        "/panel — boshqaruv paneli\n"
        "/tr — bobni tarjima qilib VIP Topic'ga yuborish\n"
        "/pdftest [N] — PDF'ning dastlabki N sahifasini tarjima qilish (standart 10)\n"
        "/retry ID — xato/bekor vazifani qayta navbatga qo'yish\n"
        "/canceljob ID — vazifani bekor qilish\n"
        "/ttest [til] — Torii rasm tarjimasini sinash (standart: uz)\n"
        "/cancel — bekor qilish\n\n"
        "Keyingi bosqichda: /tr"
    )


@admin_router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Bekor qilindi.")


@admin_router.message(Command("apikey"))
async def apikey(message: Message, state: FSMContext):
    await state.set_state(ApiKeyForm.waiting_key)
    await message.answer("Torii API Key'ni yuboring (xabar o'chiriladi). Bekor qilish: /cancel")


@admin_router.message(ApiKeyForm.waiting_key, F.text)
async def apikey_receive(message: Message, state: FSMContext, pool: asyncpg.Pool):
    key = message.text.strip()
    await state.clear()
    try:
        await message.delete()
    except Exception:
        pass  # o'chirib bo'lmasa ham davom etadi
    token = fernet.encrypt(key.encode()).decode()
    await pool.execute(
        """INSERT INTO api_settings (name, value_encrypted) VALUES ($1, $2)
           ON CONFLICT (name) DO UPDATE
           SET value_encrypted = EXCLUDED.value_encrypted, updated_at = now()""",
        API_KEY_NAME, token,
    )
    await message.answer("API Key shifrlangan holda saqlandi ✅")


@admin_router.message(Command("apistatus"))
async def apistatus(message: Message, pool: asyncpg.Pool):
    row = await pool.fetchrow(
        "SELECT updated_at FROM api_settings WHERE name = $1", API_KEY_NAME
    )
    if row:
        await message.answer(f"API Key mavjud ✅ (yangilangan: {row['updated_at']:%Y-%m-%d %H:%M} UTC)")
    else:
        await message.answer("API Key yo'q ❌. /apikey orqali kiriting.")


@admin_router.message(Command("ttest"))
async def ttest(message: Message, command: CommandObject, state: FSMContext):
    lang = (command.args or "uz").strip()
    await state.set_state(TestForm.waiting_image)
    await state.update_data(lang=lang)
    await message.answer(f"Test rasm yuboring (target_lang={lang}). Fayl sifatida yuborsangiz sifat saqlanadi. Bekor qilish: /cancel")


@admin_router.message(TestForm.waiting_image, F.photo | F.document)
async def ttest_image(message: Message, state: FSMContext, bot: Bot, pool: asyncpg.Pool):
    lang = (await state.get_data()).get("lang", "uz")
    await state.clear()
    if message.photo:
        tg_file, name = message.photo[-1], "page.jpg"
    else:
        tg_file, name = message.document, message.document.file_name or "page.jpg"
        if not (tg_file.mime_type or "").startswith("image/"):
            await message.answer("Faqat rasm yuboring.")
            return
    api_key = await get_api_key(pool)
    if not api_key:
        await message.answer("API Key yo'q. Avval /apikey.")
        return
    status = await message.answer("Tarjima qilinmoqda...")
    try:
        buf = await bot.download(tg_file)
        raw, credits = await translate_image(api_key, buf.read(), name, lang)
    except ToriiError as e:
        await status.edit_text(f"Xato: {e}")
        return
    except Exception as e:
        log.exception("ttest xatosi")
        await status.edit_text(f"Kutilmagan xato: {type(e).__name__}")
        return
    finally:
        api_key = None  # xotiradan tozalash
    await status.delete()
    await message.answer_document(
        BufferedInputFile(raw, filename=f"translated.{image_ext(raw)}"),
        caption=f"Tayyor ✅ target_lang={lang}, credits={credits}",
    )


@admin_router.message(Command("chatid"))
async def chatid(message: Message):
    await message.answer(f"chat_id: {message.chat.id}")


@admin_router.message(Command("forumtest"))
async def forumtest(message: Message, bot: Bot):
    if not FORUM_CHAT_ID:
        await message.answer("FORUM_CHAT_ID sozlanmagan (0).")
        return
    try:
        chat = await bot.get_chat(FORUM_CHAT_ID)
        me = await bot.get_chat_member(FORUM_CHAT_ID, bot.id)
    except Exception as e:
        await message.answer(f"Tekshiruv xatosi (FORUM_CHAT_ID={FORUM_CHAT_ID}): {e}")
        return
    await message.answer(
        f"FORUM_CHAT_ID: {FORUM_CHAT_ID}\nGuruh: {chat.title}\n"
        f"Forum (Topics): {'yoqilgan ✅' if chat.is_forum else 'o‘chiq ❌'}\n"
        f"Bot holati: {me.status}\n"
        f"Manage Topics: {getattr(me, 'can_manage_topics', None)}"
    )


@admin_router.message(Command("new"))
async def new_cmd(message: Message, state: FSMContext):
    if not FORUM_CHAT_ID:
        await message.answer("FORUM_CHAT_ID sozlanmagan. Render Environment'ga qo'shing.")
        return
    await state.set_state(NewForm.waiting_poster)
    await message.answer("Manhwa posterini yuboring. Bekor qilish: /cancel")


@admin_router.message(NewForm.waiting_poster, F.photo | F.document)
async def new_poster(message: Message, state: FSMContext, bot: Bot, pool: asyncpg.Pool):
    if message.photo:
        tg_file, name = message.photo[-1], "poster.jpg"
    else:
        tg_file, name = message.document, message.document.file_name or "poster.jpg"
        if not (tg_file.mime_type or "").startswith("image/"):
            await message.answer("Faqat rasm yuboring.")
            return
    api_key = await get_api_key(pool)
    if not api_key:
        await state.clear()
        await message.answer("API Key yo'q. Avval /apikey.")
        return
    status = await message.answer("Poster tarjima qilinmoqda...")
    try:
        buf = await bot.download(tg_file)
        raw, _ = await translate_image(api_key, buf.read(), name, TARGET_LANG)
    except ToriiError as e:
        await state.clear()
        await status.edit_text(f"Xato: {e}")
        return
    except Exception as e:
        log.exception("poster xatosi")
        await state.clear()
        await status.edit_text(f"Kutilmagan xato: {type(e).__name__}")
        return
    await state.update_data(poster=raw)
    await state.set_state(NewForm.waiting_en)
    await status.edit_text("Poster tarjima qilindi ✅")
    await message.answer("Manhwaning inglizcha nomini yozing:")


@admin_router.message(NewForm.waiting_en, F.text)
async def new_en(message: Message, state: FSMContext, pool: asyncpg.Pool):
    name = message.text.strip()[:200]
    if await pool.fetchval("SELECT 1 FROM manhwa WHERE lower(title) = lower($1)", name):
        await message.answer("Bu nom bazada bor. Boshqa nom yozing yoki /cancel.")
        return
    await state.update_data(name_en=name)
    await state.set_state(NewForm.waiting_uz)
    await message.answer("O'zbekcha nomini yozing (yo'q bo'lsa: -)")


@admin_router.message(NewForm.waiting_uz, F.text)
async def new_uz(message: Message, state: FSMContext, bot: Bot, pool: asyncpg.Pool):
    data = await state.get_data()
    await state.clear()
    name_en, raw = data["name_en"], data["poster"]
    uz = message.text.strip()[:200]
    uz = None if uz == "-" else uz
    topic_name = (uz or name_en)[:128]
    try:
        topic = await bot.create_forum_topic(FORUM_CHAT_ID, topic_name)
    except Exception as e:
        await message.answer(f"Topic yaratilmadi (FORUM_CHAT_ID={FORUM_CHAT_ID}): {e}")
        return
    async with pool.acquire() as conn:
        async with conn.transaction():
            mid = await conn.fetchval(
                "INSERT INTO manhwa (title, name_en, name_uz) VALUES ($1, $1, $2) RETURNING id",
                name_en, uz,
            )
            await conn.execute(
                "INSERT INTO topics (manhwa_id, chat_id, topic_id) VALUES ($1, $2, $3)",
                mid, FORUM_CHAT_ID, topic.message_thread_id,
            )
    try:
        await bot.send_photo(
            FORUM_CHAT_ID,
            BufferedInputFile(raw, filename=f"poster.{image_ext(raw)}"),
            message_thread_id=topic.message_thread_id,
            caption=topic_name,
        )
    except Exception as e:
        await message.answer(f"Topic va baza tayyor, lekin poster yuborilmadi: {e}")
        return
    await message.answer(f"Tayyor ✅ «{topic_name}» (topic ID: {topic.message_thread_id})")


@admin_router.message(Command("pdftest"))
async def pdftest(message: Message, command: CommandObject, state: FSMContext):
    try:
        limit = max(1, min(int((command.args or "10").strip()), 50))
    except ValueError:
        await message.answer("Foydalanish: /pdftest 10")
        return
    await state.set_state(PdfForm.waiting_pdf)
    await state.update_data(limit=limit)
    await message.answer(f"PDF yuboring (dastlabki {limit} sahifa tarjima qilinadi, ~1+ kredit/sahifa). Bekor qilish: /cancel")


async def prepare_pdf(message: Message, bot: Bot, pool: asyncpg.Pool):
    """PDF'ni tekshiradi. Qaytaradi (api_key, sahifalar_soni) yoki None."""
    doc = message.document
    if doc.mime_type != "application/pdf":
        await message.answer("Faqat PDF yuboring.")
        return None
    if (doc.file_size or 0) > 20 * 1024 * 1024:
        await message.answer("PDF 20 MB dan katta (Telegram bot yuklab olish chegarasi).")
        return None
    api_key = await get_api_key(pool)
    if not api_key:
        await message.answer("API Key yo'q. Avval /apikey.")
        return None
    try:
        buf = await bot.download(doc)
        return api_key, pdf_page_count(buf.read())
    except Exception as e:
        await message.answer(f"PDF o'qilmadi: {type(e).__name__}")
        return None


async def launch_job(pool, chat_id, file_id, file_name, total, manhwa_id=None):
    """Vazifani navbatga qo'yadi. Qaytaradi: (job_id, oldindagi vazifalar soni)."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            job_id = await conn.fetchval(
                """INSERT INTO translation_jobs (status, source_file_id, file_name, total_pages, manhwa_id, chat_id)
                   VALUES ('pending', $1, $2, $3, $4, $5) RETURNING id""",
                file_id, file_name, total, manhwa_id, chat_id,
            )
            await conn.execute(
                "INSERT INTO translation_pages (job_id, page_no) SELECT $1, g FROM generate_series(1, $2) g",
                job_id, total,
            )
    ahead = await pool.fetchval(
        "SELECT COUNT(*) FROM translation_jobs WHERE status IN ('pending','running') AND id < $1", job_id
    )
    jobs.wake()
    return job_id, ahead


def qnote(ahead: int) -> str:
    return f" Navbatda: {ahead} ta vazifa oldinda." if ahead else ""


@admin_router.message(PdfForm.waiting_pdf, F.document)
async def pdftest_file(message: Message, state: FSMContext, bot: Bot, pool: asyncpg.Pool):
    prepared = await prepare_pdf(message, bot, pool)
    if not prepared:
        return
    api_key, count = prepared
    limit = (await state.get_data()).get("limit", 10)
    await state.clear()
    total = min(count, limit)
    doc = message.document
    job_id, ahead = await launch_job(pool, message.chat.id, doc.file_id, doc.file_name, total)
    await message.answer(f"#{job_id}: PDF {count} sahifa, {total} tasi tarjima qilinadi.{qnote(ahead)}")


@admin_router.message(Command("tr"))
async def tr_cmd(message: Message, state: FSMContext, pool: asyncpg.Pool):
    if not await pool.fetchval("SELECT 1 FROM manhwa LIMIT 1"):
        await message.answer("Manhwa yo'q. Avval /new.")
        return
    await state.set_state(TrForm.waiting_pdf)
    await message.answer("Bob PDF faylini yuboring (20 MB gacha). Bekor qilish: /cancel")


@admin_router.message(TrForm.waiting_pdf, F.document)
async def tr_file(message: Message, state: FSMContext, bot: Bot, pool: asyncpg.Pool):
    prepared = await prepare_pdf(message, bot, pool)
    if not prepared:
        return
    api_key, count = prepared
    doc = message.document
    detected = detect_name(doc.file_name or "")
    rows = await pool.fetch("SELECT id, title, name_en, name_uz, aliases FROM manhwa ORDER BY title")
    candidates = {r["id"]: [r["title"], r["name_en"], r["name_uz"], *r["aliases"]] for r in rows}
    matches = find_matches(detected, candidates)
    if len(matches) == 1:
        await state.clear()
        title = next(r["title"] for r in rows if r["id"] == matches[0])
        job_id, ahead = await launch_job(pool, message.chat.id, doc.file_id, doc.file_name, count, matches[0])
        await message.answer(f"#{job_id}: «{title}» topilgan. {count} sahifa tarjima qilinadi (~{count}+ kredit).{qnote(ahead)}")
        return
    await state.set_state(TrForm.choosing)
    await state.update_data(file_id=doc.file_id, file_name=doc.file_name, count=count, detected=detected)
    pool_rows = rows[:90]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=r["title"][:40], callback_data=f"trpick:{r['id']}")] for r in pool_rows
    ])
    why = "bir nechta mos keldi" if matches else "topilmadi"
    await message.answer(f"Manhwa nomi {why} («{detected or doc.file_name}»). Qaysi biri? /cancel — bekor.", reply_markup=kb)


@admin_router.callback_query(TrForm.choosing, F.data.startswith("trpick:"))
async def tr_pick(cb: CallbackQuery, state: FSMContext, bot: Bot, pool: asyncpg.Pool):
    mid = int(cb.data.split(":", 1)[1])
    data = await state.get_data()
    api_key = await get_api_key(pool)
    if not api_key:
        await state.clear()
        await cb.answer("API Key yo'q. /apikey", show_alert=True)
        return
    await state.clear()
    title = await pool.fetchval("SELECT title FROM manhwa WHERE id=$1", mid)
    detected = data.get("detected") or ""
    if len(detected) >= 3:  # keyingi safar avtomatik aniqlash uchun bog'lanishni saqlaymiz
        await pool.execute(
            "UPDATE manhwa SET aliases = array_append(aliases, $2) WHERE id=$1 AND NOT ($2 = ANY(aliases))",
            mid, detected,
        )
    job_id, ahead = await launch_job(pool, cb.message.chat.id, data["file_id"],
                                     data["file_name"], data["count"], mid)
    await cb.message.edit_text(f"Tanlandi: «{title}». #{job_id} ({data['count']} sahifa).{qnote(ahead)}")
    await cb.answer()


@admin_router.message(Command("retry"))
async def retry(message: Message, command: CommandObject, pool: asyncpg.Pool):
    try:
        job_id = int((command.args or "").strip())
    except ValueError:
        await message.answer("Foydalanish: /retry 12")
        return
    status = await pool.fetchval("SELECT status FROM translation_jobs WHERE id=$1", job_id)
    if status not in ("failed", "too_large", "cancelled"):
        await message.answer("Qayta urinadigan vazifa yo'q (faqat xato/bekor qilingan vazifalar).")
        return
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "UPDATE translation_pages SET status='pending', error=NULL WHERE job_id=$1 AND status='failed'", job_id)
            await conn.execute(
                "UPDATE translation_jobs SET status='pending', error=NULL, restarts=0, chat_id=$2, updated_at=now() WHERE id=$1",
                job_id, message.chat.id)
    jobs.wake()
    await message.answer(f"#{job_id}: navbatga qo'yildi.")


@admin_router.message(Command("canceljob"))
async def canceljob(message: Message, command: CommandObject, pool: asyncpg.Pool):
    try:
        job_id = int((command.args or "").strip())
    except ValueError:
        await message.answer("Foydalanish: /canceljob 12")
        return
    res = await pool.execute(
        "UPDATE translation_jobs SET status='cancelled', updated_at=now() WHERE id=$1 AND status IN ('pending','running')",
        job_id)
    await message.answer("Bekor qilindi (sahifa tugagach to'xtaydi)." if res.endswith(" 1") else "Bunday faol vazifa yo'q.")


@admin_router.message(Command("manhwa"))
async def manhwa_list(message: Message, pool: asyncpg.Pool):
    rows = await pool.fetch(
        """SELECT m.title, t.topic_id FROM manhwa m
           LEFT JOIN topics t ON t.manhwa_id = m.id ORDER BY m.title LIMIT 50"""
    )
    if not rows:
        await message.answer("Manhwa yo'q.")
        return
    await message.answer("\n".join(f"• {r['title']} (topic: {r['topic_id'] or '-'})" for r in rows))


@admin_router.message(Command("jobs"))
async def jobs_list(message: Message, pool: asyncpg.Pool):
    rows = await pool.fetch(
        "SELECT id, status, done_pages, total_pages, error FROM translation_jobs ORDER BY id DESC LIMIT 10"
    )
    if not rows:
        await message.answer("Vazifalar yo'q.")
        return
    await message.answer(
        "\n".join(
            f"#{r['id']} {r['status']} {r['done_pages']}/{r['total_pages']}"
            + (f" — {r['error'][:50]}" if r["error"] and r["status"] != "done" else "")
            for r in rows
        )
    )


@admin_router.message(Command("stats"))
async def stats(message: Message, pool: asyncpg.Pool):
    users = await pool.fetchval("SELECT COUNT(*) FROM users")
    manhwa = await pool.fetchval("SELECT COUNT(*) FROM manhwa")
    jobs = await pool.fetchval("SELECT COUNT(*) FROM translation_jobs")
    await message.answer(f"Foydalanuvchilar: {users}\nManhwa: {manhwa}\nVazifalar: {jobs}")


_BASE = os.path.dirname(os.path.abspath(__file__))
# banner assets/ ichida yoki asosiy papkada bo'lishi mumkin
PANEL_BANNER = next(
    (p for p in (os.path.join(_BASE, "assets", "banner.jpg"), os.path.join(_BASE, "banner.jpg"))
     if os.path.exists(p)),
    "",
)
_banner_id = None  # Telegram file_id (qayta yuklamaslik uchun)


@admin_router.message(Command("panel"))
async def panel(message: Message, bot: Bot, pool: asyncpg.Pool):
    global _banner_id
    text = await build_text(bot, pool, API_KEY_NAME)
    if _banner_id or PANEL_BANNER:
        sent = await message.answer_photo(
            _banner_id or FSInputFile(PANEL_BANNER),
            caption=text, reply_markup=panel_keyboard(), parse_mode="HTML",
        )
        _banner_id = sent.photo[-1].file_id
    else:
        await message.answer(text, reply_markup=panel_keyboard(), parse_mode="HTML")


@admin_router.callback_query(F.data.startswith("panel:"))
async def _safe_answer(cb: CallbackQuery, text: str | None = None):
    try:
        await cb.answer(text)
    except Exception:
        pass  # tugma eskirgan ("query is too old") bo'lishi mumkin


async def panel_cb(cb: CallbackQuery, state: FSMContext, bot: Bot, pool: asyncpg.Pool):
    action = cb.data.split(":", 1)[1]
    m = cb.message
    if m is None:
        await _safe_answer(cb)
        return
    if action == "refresh":
        text = await build_text(bot, pool, API_KEY_NAME)
        try:
            if m.photo:
                await m.edit_caption(caption=text, reply_markup=panel_keyboard(), parse_mode="HTML")
            else:
                await m.edit_text(text, reply_markup=panel_keyboard(), parse_mode="HTML")
        except Exception:
            pass  # matn o'zgarmagan bo'lsa Telegram xato qaytaradi
        await _safe_answer(cb, "Yangilandi ✅")
        return
    await _safe_answer(cb)
    if action == "new":
        await new_cmd(m, state)
    elif action == "tr":
        await tr_cmd(m, state, pool)
    elif action == "manhwa":
        await manhwa_list(m, pool)
    elif action == "stats":
        await stats(m, pool)
    elif action == "jobs":
        await jobs_list(m, pool)
    elif action == "apikey":
        await apikey(m, state)


async def on_startup(bot: Bot, dispatcher: Dispatcher):
    pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5)
    await pool.execute(SCHEMA)
    dispatcher["pool"] = pool

    async def _key():
        return await get_api_key(pool)

    dispatcher["worker"] = asyncio.create_task(jobs.worker(bot, pool, TARGET_LANG, ADMIN_ID, _key))
    if BASE_URL:
        await bot.set_webhook(
            BASE_URL + WEBHOOK_PATH,
            secret_token=WEBHOOK_SECRET,
            allowed_updates=dispatcher.resolve_used_update_types(),
        )
        log.info("Webhook o'rnatildi: %s%s", BASE_URL, WEBHOOK_PATH)
    else:
        log.warning("BASE_URL yo'q: webhook o'rnatilmadi")


async def on_shutdown(bot: Bot, dispatcher: Dispatcher):
    worker = dispatcher.workflow_data.get("worker")
    if worker:
        worker.cancel()
    pool = dispatcher.workflow_data.get("pool")
    if pool:
        await pool.close()


async def on_error(event: ErrorEvent, bot: Bot):
    # Faqat tur va qisqa matn loglanadi (xabar mazmuni, jumladan API Key, hech qachon)
    exc = event.exception
    text = str(exc)[:200]
    log.error("Handler xatosi: %s: %s", type(exc).__name__, text)
    if "query is too old" in text or "message is not modified" in text:
        return True  # zararsiz
    try:
        await bot.send_message(ADMIN_ID, f"Ichki xato: {type(exc).__name__}: {text}")
    except Exception:
        pass
    return True


async def health(_: web.Request) -> web.Response:
    return web.Response(text="ok")


def main():
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    dp.include_router(admin_router)
    dp.errors.register(on_error)
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    SimpleRequestHandler(dp, bot, secret_token=WEBHOOK_SECRET).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    web.run_app(app, host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()

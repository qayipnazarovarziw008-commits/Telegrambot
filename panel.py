import html
from datetime import datetime, timedelta, timezone

UZT = timezone(timedelta(hours=5))  # O'zbekiston vaqti (UTC+5, yozgi vaqt yo'q)
VERSION = "v1.0.0"

ACTIVITY_SQL = """
(SELECT 'job' AS kind, COALESCE(m.title, j.file_name, '#' || j.id) AS title, j.updated_at AS ts
   FROM translation_jobs j LEFT JOIN manhwa m ON m.id = j.manhwa_id WHERE j.status = 'done')
UNION ALL
(SELECT 'new', title, created_at FROM manhwa)
ORDER BY ts DESC LIMIT 5
"""


def fmt_time(ts, now=None) -> str:
    now = now or datetime.now(UZT)
    t = ts.astimezone(UZT)
    day = "Bugun" if t.date() == now.date() else t.strftime("%d.%m")
    return f"{day}, {t:%H:%M}"


def _short(s: str, n: int = 28) -> str:
    s = s or ""
    return html.escape(s if len(s) <= n else s[: n - 1] + "…")


async def build_text(bot, pool, key_name: str) -> str:
    manhwa = await pool.fetchval("SELECT COUNT(*) FROM manhwa")
    done = await pool.fetchval("SELECT COUNT(*) FROM translation_pages WHERE status='done'")
    failed = await pool.fetchval("SELECT COUNT(*) FROM translation_pages WHERE status='failed'")
    rate = f"{round(done * 100 / (done + failed))}%" if done + failed else "—"
    key_at = await pool.fetchval("SELECT updated_at FROM api_settings WHERE name = $1", key_name)
    queue = await pool.fetchval("SELECT COUNT(*) FROM translation_jobs WHERE status IN ('pending','running')")
    acts = await pool.fetch(ACTIVITY_SQL)
    try:
        webhook_ok = bool((await bot.get_webhook_info()).url)
    except Exception:
        webhook_ok = False

    now = datetime.now(UZT)
    lines = [
        "<b>👑 Fork Manga VIP Bot</b> — Admin Panel",
        "",
        f"📖 <b>{manhwa}</b> manhwa   🔄 <b>{done}</b> sahifa   ✅ <b>{rate}</b>",
        "",
        "🔑 API kalit: " + ("<b>mavjud</b> (shifrlangan)" if key_at else "<b>yo'q</b> ❌ — /apikey"),
        f"⏳ Navbat: <b>{queue}</b> ta vazifa",
        "",
        "🕘 <b>So'nggi faollik</b>",
    ]
    if acts:
        for a in acts:
            icon, text = ("✅", "tarjimasi tayyor") if a["kind"] == "job" else ("➕", "yangi manhwa")
            lines.append(f"{icon} «{_short(a['title'])}» {text} — {fmt_time(a['ts'], now)}")
    else:
        lines.append("Hali faollik yo'q")
    lines += [
        "",
        f"🗄 Baza: ulangan | 🌐 Webhook: {'faol' if webhook_ok else 'yo‘q ❌'} | {VERSION}",
        f"<i>Yangilandi: {now:%H:%M}</i>",
    ]
    return "\n".join(lines)


def keyboard():
    from aiogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup

    return InlineKeyboardMarkup(inline_keyboard=[
        [B(text="➕ Yangi manhwa", callback_data="panel:new"),
         B(text="🔄 Bob tarjima", callback_data="panel:tr")],
        [B(text="📚 Manhwalar", callback_data="panel:manhwa"),
         B(text="📊 Statistika", callback_data="panel:stats")],
        [B(text="🗂 Vazifalar", callback_data="panel:jobs"),
         B(text="🔑 API kalit", callback_data="panel:apikey")],
        [B(text="♻️ Yangilash", callback_data="panel:refresh")],
    ])

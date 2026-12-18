# Telegram Bot — GitHub + Render

## Arxitektura
- Webhook rejimi (polling emas): Render Web Service HTTP so'rov kelganda uyg'onadi.
- PostgreSQL (Render): `DATABASE_URL` orqali, jadval avtomatik yaratiladi.
- Start Command: `python bot.py`
- Build Command: `pip install -r requirements.txt`

## Deploy (telefonda)
1. GitHub'da yangi **private** repository oching.
2. Fayllarni yuklang: bot.py, requirements.txt, render.yaml, .gitignore, .env.example, README.md
   (Add file > Upload files). `.env` yuklamang.
3. @BotFather'dan token oling. ADMIN_ID ni @userinfobot orqali bilib oling.
4. render.com > New > **Blueprint** > repository'ni tanlang (render.yaml o'qiladi).
5. So'ralganda `BOT_TOKEN` va `ADMIN_ID` ni kiriting > Apply.
6. Deploy tugagach botga /start yuboring. Admin /stats ishlaydi.

Qo'lda yaratsangiz: Web Service + PostgreSQL oching, Web Service'ga
BOT_TOKEN, ADMIN_ID, DATABASE_URL (Internal Database URL) qo'shing.

## Render Free cheklovlari (24/7 KAFOLATLANMAGAN)
- Free Web Service ~15 daqiqa so'rov bo'lmasa uxlaydi; keyingi so'rovda
  ~30-60 soniyada uyg'onadi. Bu vaqtda bot javobi kechikadi.
  Telegram webhook so'rovlarini qayta yuboradi, lekin kechikish bo'ladi.
- Oyiga cheklangan bepul soatlar mavjud.
- Free PostgreSQL muddati cheklangan (taxminan 30 kun) va keyin o'chirilishi
  mumkin. Muhim ma'lumot uchun pullik baza yoki zaxira nusxa kerak.
  Joriy shartlarni Render hujjatlaridan tekshiring.
- UptimeRobot kabi xizmat bilan `/health` ni har 5 daqiqada chaqirish
  uxlashni kamaytiradi, lekin kafolat emas.

## Haqiqiy 24/7 uchun
Web Service planini **Starter** ga, bazani pullik rejaga o'tkazing.
Kod o'zgarmaydi.

## Environment Variables (Render)
- `BOT_TOKEN`, `ADMIN_ID` — qo'lda kiritiladi
- `DATABASE_URL` — render.yaml orqali avtomatik
- `DATA_ENCRYPTION_KEY` — Torii kalitini shifrlash uchun (Torii API Key emas!)

Kalit yaratish (kompyuterda yoki Pydroid/Colab'da):
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`

Muhim: `DATA_ENCRYPTION_KEY` yo'qolsa yoki almashsa, saqlangan Torii kalitini
ochib bo'lmaydi. Uni xavfsiz joyda zaxiralang. Torii API Key Render'ga yozilmaydi,
u botga `/apikey` orqali yuboriladi.

## Buyruqlar (faqat ADMIN_ID)
/apikey, /apistatus, /new, /tr, /pdftest [N], /jobs, /retry ID, /canceljob ID, /manhwa, /stats, /chatid, /help, /cancel

## Ishonchlilik
- Navbat: vazifalar bazada saqlanadi va birin-ketin bajariladi.
- Bot qayta ishga tushsa, yarim qolgan vazifa avtomatik davom etadi (tayyor sahifalar bazada).
- Har bir sahifa xato bersa 3 marta urinadi. Ketma-ket 3 sahifa xato bo'lsa vazifa to'xtaydi (/retry).
- HTTP 401/403 (kalit rad etildi) bo'lsa darhol to'xtaydi.
- Yakuniy PDF 45 MB dan oshsa, bir necha qismga bo'linib yuboriladi.
- Cheklov: Telegram bot orqali 20 MB dan katta PDF qabul qilinmaydi. Katta PDF'ni bo'lib yuboring.
- Cheklov: yuborish paytida xato bo'lib /retry qilinsa, avval yuborilgan qismlar takror yuborilishi mumkin.

## Testlar
`python -m unittest discover -s tests -v` (nom moslashtirish va PDF bo'laklash mantiqi)

## Qo'lda tekshirish ro'yxati
1. /apistatus -> kalit bor. 2. /pdftest 3 + PDF -> chapter fayl keladi.
3. /new -> Topic va poster. 4. /tr + PDF -> to'g'ri Topic'ga tushadi.
5. Ketma-ket 2 ta /tr -> ikkinchisi "Navbatda" deydi.
6. Jarayon paytida Render'da Manual Deploy -> vazifa qayta ishga tushgach davom etadi.
7. Noto'g'ri kalit bilan /pdftest 2 -> "kalitni rad etdi" xabari.

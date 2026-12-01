# 🇺🇿 Ovoz Bot — o'zbekcha matn ↔ ovoz Telegram boti

To'liq **lokal va tekin** ishlaydi: hech qanday pullik API yo'q, modellar o'z kompyuteringizda.

- 🔊 **Matn → Ovoz** — [Gapiring](https://huggingface.co/islomov/gapi-uz-gapiring-v2) (Gapi, CC BY 4.0)
- 📝 **Ovoz → Matn** — [rubaiSTT v2](https://huggingface.co/islomov/rubaistt_v2_medium) (Whisper Medium, Apache 2.0)

## Imkoniyatlar

**Foydalanuvchi uchun**
- Matn yozsangiz — ovozli xabar yoki MP3 qaytaradi (sonlar, sanalar, pul so'z bilan o'qiladi; lotin/kirill)
- Ovozli xabar, audio, video, dumaloq video yoki forward qilingan ovoz — matnga aylantiradi
- 🔤 STT natijasi tanlangan alifboda: **lotin** (oʻ, gʻ, maʼlumot), **yangi alifbo** (ö, ğ, ş, ç — 2027-yil
  22-apreldan), **o' g'** (oddiy apostrof) yoki **кирилл**. Natija ostidagi tugma bilan bir zumda boshqa alifboga
  o'giriladi. Kirillcha yoki yangi alifboda yozilgan matnni ham ovozga aylantiradi
- `.txt` fayl yuborsangiz — audiokitob (MP3) qilib beradi
- ⚙️ Sozlamalar (tugmalar bilan): 2 ovoz, 16 uslub (iliq, quvnoq, jiddiy, operator, kitob, yangilik, ertak, hazilkash, keksa…), 3 tezlik, 2 format
- Natija ostida tugmalar: «boshqa ovozda», «ovozga aylantirish», «TXT fayl»
- Navbat: bir vaqtda ko'p so'rov kelsa, «⏳ oldingizda N ta so'rov» deb ko'rsatadi
- `/stats` — shaxsiy statistika va bugungi qolgan limit

**Limitlar** (`.env` da o'zgartiriladi, `0` — o'chiq; adminlar va VIP'larga taalluqli emas)

| Limit | Standart |
|---|---|
| 🔊 TTS: kuniga | 20 000 belgi (~20 daqiqa ovoz) |
| 📝 STT: kuniga | 30 daqiqa audio |
| 📝 Bitta audio | 10 daqiqagacha |
| ⏱ So'rovlar orasida | 3 soniya |

Limit har kuni 00:00 da yangilanadi. `.txt` fayl qolgan limitdan uzun bo'lsa, sig'gan qismi o'qiladi.

**Admin uchun** (`ADMIN_IDS` da ko'rsatilganlar)
- `/admin` — statistika (jami, bugun yangi/faol, TTS/STT soni), oxirgi foydalanuvchilar, CSV eksport
- 📣 Hammaga xabar tarqatish (matn, rasm, video — istalgan turdagi xabar, tasdiq bilan)
- `/ban <id>`, `/unban <id>`, `/user <id>`
- `/vip <id>`, `/unvip <id>` — foydalanuvchini limitlardan ozod qilish
- Xatoliklar avtomatik ravishda adminga yuboriladi

**Ishonchlilik**
- Tahrirlangan xabarlar, kanal postlari xatoga olib kelmaydi
- Botni bloklagan foydalanuvchilar avtomatik belgilanadi
- Loglar `data/bot.log` ga yoziladi (aylanma, 3×5 MB)
- Kunlik limit (`DAILY_LIMIT`)

## O'rnatish

Kerak: Python 3.10+, `ffmpeg`, ~4 GB bo'sh joy (modellar birinchi ishga tushishda yuklanadi).

```bash
git clone https://github.com/<user>/<repo>.git ovoz-bot && cd ovoz-bot
brew install ffmpeg            # Linux: sudo apt install ffmpeg
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env           # BOT_TOKEN va ADMIN_IDS ni yozing
python main.py
```

## Doimiy ishlatish

**macOS (uydagi kompyuter):** Mac yonganda o'zi ishga tushadi, yiqilsa qayta turadi.
```bash
bash deploy/install_macos.sh
```

**Linux server (Ubuntu/Debian):** repo ichida `sudo bash deploy/install_server.sh` — alohida `ovozbot` foydalanuvchisi, faqat TTS, 2 yadro / 1 GB chegarasi bilan systemd xizmati. Yangilash uchun shu buyruqni qayta ishga tushiring.

**Docker:** `docker build -t ovoz-bot .` → `docker run -d --restart=always -e BOT_TOKEN=... -e ADMIN_IDS=... -v ovozbot-data:/app/data ovoz-bot`
(faqat TTS, model image ichida, ~300 MB xotira).

## Render'ga deploy (bepul)

Repo ochiq bo'lgani uchun Render'ga GitHub ulanishi ham, token ham kerak emas — Render kodni o'zi oladi va
`Dockerfile` bo'yicha yig'adi. Bot Render'da avtomatik **webhook** rejimida ishlaydi.

1. **Render → New → Web Service → Public Git Repository** — shu repo manzilini kiriting.
2. **Language:** Docker (avtomatik aniqlanadi), **Branch:** `main`, **Instance:** **Free**.
3. **Environment Variables:** `BOT_TOKEN` (@BotFather), `ADMIN_IDS` (Telegram ID'ingiz), `DATABASE_URL` (Neon —
   foydalanuvchilar saqlanib qolishi uchun), ixtiyoriy `STT_API_URL` + `STT_API_KEY` (uydagi STT, pastga qarang).
   Qolganlari image'da: `STT_ENABLED=false`, `TTS_MODEL=edge`; `RENDER_EXTERNAL_URL` va `PORT` ni Render o'zi beradi.
4. **Deploy Web Service.** Loglarda `Webhook rejimi…` va `Bot ishga tushdi: @…` chiqadi.

Har push'dan keyin avtomatik yangilash: Render → xizmat → **Settings → Deploy Hook** URL'ini GitHub repo'da
**Settings → Secrets and variables → Actions** ga `RENDER_DEPLOY_HOOK` nomi bilan qo'shing
(`.github/workflows/docker.yml` uni chaqiradi). Yoki Render'da **Manual Deploy** tugmasini bosing.

Tekshirish: `https://<xizmat>.onrender.com/healthz` → `{"ok": true, "db": "postgres", "stt": "remote", ...}`

**Uydagi kompyuterda STT:** bepul serverda STT modeli sig'maydi. Uni uydagi kompyuterda `stt_server.py`
(`ovoz` paketi, FastAPI) bilan ishga tushirib, Cloudflare Tunnel orqali chiqaring va bot'ga `STT_API_URL`,
`STT_API_KEY` bering — bot ovozli xabarlarni o'sha yerga yuboradi.

Muhim:

- **Bepul Web Service** 15 daqiqa so'rov bo'lmasa uxlaydi. Kelgan xabar uni uyg'otadi, lekin uzoq jimlikdan keyingi
  birinchi javob ~30–60 soniya kechikadi. Doim tez javob kerak bo'lsa — Background Worker ($7/oy), `WEBHOOK_URL` bo'sh.
- **Bitta token — bitta joy.** Bir bot token'i bilan ikki joyda bir vaqtda ishlatib bo'lmaydi (Telegram `Conflict`).
- **Baza:** Render konteyner fayllari har deploy'da tozalanadi — foydalanuvchilar va statistika (`/app/data`) saqlanishi
  uchun **Persistent Disk** ulang (pullik, mount path `/app/data`).

## Resurslar

| | Xotira (RAM) | Disk | Tezlik |
|---|---|---|---|
| Faqat TTS (`STT_ENABLED=false`) | ~0,3 GB | ~0,35 GB | 1 daqiqalik ovoz: ≈ 5 s (Apple M5, 4 oqim) · ≈ 35–40 s (VPS, AMD EPYC 2 GHz, 2 yadro) |
| TTS + STT | Apple M: ~1–2 GB · Linux CPU: ~3–4 GB | ~2 GB | 1 daqiqalik audio ≈ 10–20 s (Apple M / GPU), oddiy CPU'da 3–5× sekinroq |

Bot faqat so'rov kelganda protsessorni yuklaydi; bo'sh turganda yuklama deyarli nol.

## Litsenziyalar

Kod — MIT. Modellar: Gapiring — CC BY 4.0 (*Gapiring by Gapi, an adaptation of Kyutai Pocket TTS*);
rubaiSTT v2 — Apache 2.0.

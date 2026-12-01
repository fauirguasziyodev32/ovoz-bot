"""Tugmalar (reply va inline klaviaturalar)."""

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from .engines import FORMATS, PACES, STYLES, VOICES
from .translit import SCRIPTS

BTN_TTS = "🔊 Matn → Ovoz"
BTN_STT = "📝 Ovoz → Matn"
BTN_SETTINGS = "⚙️ Sozlamalar"
BTN_STATS = "📊 Statistikam"
BTN_HELP = "ℹ️ Yordam"
MENU_BUTTONS = (BTN_TTS, BTN_STT, BTN_SETTINGS, BTN_STATS, BTN_HELP)


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[KeyboardButton(BTN_TTS), KeyboardButton(BTN_STT)],
         [KeyboardButton(BTN_SETTINGS), KeyboardButton(BTN_STATS)],
         [KeyboardButton(BTN_HELP)]],
        resize_keyboard=True,
        input_field_placeholder="Matn yozing yoki ovozli xabar yuboring…",
    )


def _mark(on: bool, label: str) -> str:
    return f"✅ {label}" if on else label


def settings(user) -> InlineKeyboardMarkup:
    from .engines import STYLE_BY_KEY

    style = STYLE_BY_KEY.get(user["style"], STYLES[0])
    return InlineKeyboardMarkup([
        [B(f"Ovoz: {VOICES.get(user['voice'], '—')}", callback_data="menu:voice")],
        [B(f"Uslub: {style.label}", callback_data="menu:style")],
        [B(f"Tezlik: {PACES.get(user['pace'], '—')}", callback_data="menu:pace")],
        [B(f"Format: {FORMATS.get(user['fmt'], '—')}", callback_data="menu:fmt")],
        [B(f"Matn alifbosi: {SCRIPTS.get(user['script'], '—')}", callback_data="menu:script")],
        [B("🎧 Namunani eshitish", callback_data="sample")],
        [B("✖️ Yopish", callback_data="close")],
    ])


def choose(kind: str, user) -> InlineKeyboardMarkup:
    current = user[kind]
    if kind == "style":
        items = [(s.key, s.label) for s in STYLES]
        per_row = 2
    else:
        items = list({"voice": VOICES, "pace": PACES, "fmt": FORMATS, "script": SCRIPTS}[kind].items())
        per_row = 1 if kind in ("fmt", "script") else len(items)
    rows, row = [], []
    for key, label in items:
        row.append(B(_mark(key == current, label), callback_data=f"set:{kind}:{key}"))
        if len(row) == per_row:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([B("⬅️ Orqaga", callback_data="menu:main")])
    return InlineKeyboardMarkup(rows)


def after_tts(key: str, voice: str) -> InlineKeyboardMarkup:
    other = "m1" if voice == "f1" else "f1"
    return InlineKeyboardMarkup([[
        B(f"🔁 {VOICES[other]} ovozida", callback_data=f"re:{key}:{other}"),
        B("⚙️ Uslub", callback_data="menu:style"),
    ]])


def after_stt(key: str, long: bool, script: str = "lat") -> InlineKeyboardMarkup:
    row = [B("🔊 Ovozga aylantirish", callback_data=f"say:{key}")]
    if not long:
        row.append(B("📄 TXT fayl", callback_data=f"txt:{key}:{script}"))
    conv = [B(label, callback_data=f"conv:{key}:{s}") for s, label in SCRIPTS.items() if s != script]
    return InlineKeyboardMarkup([row, *(conv[i:i + 2] for i in range(0, len(conv), 2))])


def admin_panel() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [B("📊 Statistika", callback_data="adm:stats"), B("👥 Oxirgilar", callback_data="adm:recent")],
        [B("📣 Xabar yuborish", callback_data="adm:broadcast"), B("⬇️ CSV", callback_data="adm:csv")],
        [B("✖️ Yopish", callback_data="close")],
    ])


def confirm_broadcast() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[B("✅ Yuborish", callback_data="adm:bc_go"),
                                  B("❌ Bekor qilish", callback_data="adm:bc_cancel")]])

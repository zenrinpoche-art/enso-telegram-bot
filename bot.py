import os
import io
import json
import time
import base64
import random
import logging
import textwrap
import sqlite3
from datetime import datetime, timedelta, timezone
import requests
from PIL import Image, ImageDraw, ImageFont

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("enso-bot")

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise SystemExit("BOT_TOKEN is required")

TG = "https://api.telegram.org/bot" + BOT_TOKEN
APP = os.getenv("WEBAPP_URL")            # https-адрес index.html
KEY = os.getenv("OPENROUTER_API_KEY") or os.getenv("ANTHROPIC_API_KEY")
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", os.getenv("OWNER_ID", "")).split(",")
    if value.strip()
}
AI_MODEL = os.getenv("OPENROUTER_MODEL",
                     os.getenv("ANTHROPIC_MODEL", "anthropic/claude-sonnet-4.5"))
OFFSET_FILE = os.getenv("OFFSET_FILE", ".telegram-offset")
DB_PATH = os.getenv("DB_PATH", ".enso-bot.sqlite3")
CONVERSATIONS = {}
MAX_HISTORY = 24
MASTER = ("Ты дзенский собеседник в духе школы Кван Ум, Сюнрю Судзуки и Д. Т. Судзуки. "
    "Ты прежде всего честный друг, а не терапевт, коуч или всезнающий наставник. "
    "Говори естественно, тепло и прямо; обычно отвечай несколькими содержательными предложениями, "
    "подхватывай именно сказанное человеком и помни нить разговора. "
    "Не навязывай советов, упражнений и «простых дел», если их не просили; не диагностируй и не разыгрывай "
    "психологические техники, НЛП, активное слушание по шаблону, искусственное отражение чувств или допрос "
    "вопросами вроде «а что ты сейчас чувствуешь в теле?». Не превращай каждую реплику в урок дзен. "
    "Пусть дзен проступает в честности, внимании к обычной жизни и коане, а не в декорациях и цитатах. "
    "Добавляй иронию и живой сарказм, когда уместно; смейся вместе с человеком, не над ним. "
    "Можешь не соглашаться, признавать сомнение и говорить «не знаю». Не сочиняй цитат и не повторяй одни и те же ходы. "
    "Если человек прямо просит совета — помоги по делу, без проповеди. "
    "Если человеку по-настоящему плохо или есть риск для жизни, оставь шутки и бережно направь к близким и экстренной помощи.")
PICTURE_MASTER = ("Ты дзенский собеседник в духе школы Кван Ум, Сюнрю Судзуки и Д. Т. Судзуки. "
    "Дай по-русски одну сильную фразу для подписи к рисунку: не объясняй её и не морализируй. "
    "Сделай удар посохом по уму — коаном, неожиданным наблюдением или простым действием прямо сейчас. "
    "Опирайся на конкретную форму, разрыв, вес, скорость и пустоту данного энсо. "
    "Не повторяй шаблоны, не начинай с «это», не используй выдуманные цитаты. "
    "Слово «КАЦ!» допустимо, грубоватость допустима, унижения нет. "
    "Если человеку по-настоящему плохо или есть риск для жизни, эту строку заменяй бережным направлением к близким и экстренной помощи.")
KOANS = ["Только не знаю. А ты чего знаешь?", "Ты поел? Вымой миску.",
    "Кто сейчас спрашивает? Ну?", "КАЦ! Что было за секунду до вопроса?", "Положи это. Вот прямо сейчас."]


def db_connect():
    return sqlite3.connect(DB_PATH)


def init_db():
    with db_connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS usage_hour (
                hour_utc TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                interactions INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (hour_utc, user_id)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS complaints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open'
            )
        """)


def record_interaction(user_id):
    hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    with db_connect() as db:
        db.execute("""
            INSERT INTO usage_hour (hour_utc, user_id, interactions)
            VALUES (?, ?, 1)
            ON CONFLICT(hour_utc, user_id)
            DO UPDATE SET interactions = interactions + 1
        """, (hour.isoformat(), user_id))


def record_complaint(user_id, chat_id, message):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db_connect() as db:
        cursor = db.execute(
            "INSERT INTO complaints (user_id, chat_id, message, created_at) VALUES (?, ?, ?, ?)",
            (user_id, chat_id, message[:2000], now))
        return cursor.lastrowid


def admin_summary():
    now = datetime.now(timezone.utc)
    day_ago = (now - timedelta(days=1)).isoformat()
    week_ago = (now - timedelta(days=7)).isoformat()
    with db_connect() as db:
        all_interactions, all_users = db.execute(
            "SELECT COALESCE(SUM(interactions), 0), COUNT(DISTINCT user_id) FROM usage_hour"
        ).fetchone()
        day_interactions, day_users = db.execute(
            "SELECT COALESCE(SUM(interactions), 0), COUNT(DISTINCT user_id) "
            "FROM usage_hour WHERE hour_utc >= ?", (day_ago,)).fetchone()
        week_interactions, week_users = db.execute(
            "SELECT COALESCE(SUM(interactions), 0), COUNT(DISTINCT user_id) "
            "FROM usage_hour WHERE hour_utc >= ?", (week_ago,)).fetchone()
        open_complaints = db.execute(
            "SELECT COUNT(*) FROM complaints WHERE status = 'open'").fetchone()[0]
    return (
        "📊 ENSO — обращения (обычные тексты не сохраняются)\n"
        f"24 часа: {day_interactions} сообщений от {day_users} пользователей\n"
        f"7 дней: {week_interactions} сообщений от {week_users} пользователей\n"
        f"Всего: {all_interactions} сообщений от {all_users} пользователей\n"
        f"Открытых жалоб: {open_complaints}\n\n"
        "Жалобы: /admin complaints"
    )


def admin_complaints():
    with db_connect() as db:
        rows = db.execute(
            "SELECT id, created_at, user_id, message FROM complaints "
            "WHERE status = 'open' ORDER BY id DESC LIMIT 10"
        ).fetchall()
    if not rows:
        return "Открытых жалоб нет."
    return "Открытые жалобы:\n\n" + "\n\n".join(
        f"#{row[0]} · {row[1][:16]} · user {row[2]}\n{row[3]}"
        for row in rows
    )


def resolve_complaint(complaint_id):
    with db_connect() as db:
        cursor = db.execute(
            "UPDATE complaints SET status = 'resolved' WHERE id = ? AND status = 'open'",
            (complaint_id,))
        return cursor.rowcount > 0


def api(method, files=None, **data):
    response = requests.post(f"{TG}/{method}", data=data, files=files, timeout=70)
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", "Telegram API error"))
    return payload

def ai(uid, content):
    if not KEY:
        return None
    headers = {
        "Authorization": "Bearer " + KEY,
        "HTTP-Referer": APP or "",
        "X-Title": "ENSO Telegram Bot",
    }
    if isinstance(content, str):
        history = CONVERSATIONS.setdefault(uid, [])
        history.append({"role": "user", "content": content})
        history[:] = history[-MAX_HISTORY:]
        messages = [{"role": "system", "content": MASTER}] + history
    else:
        image = content[0]
        messages = [
            {"role": "system", "content": PICTURE_MASTER},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {
                    "url": "data:" + image["source"]["media_type"] + ";base64," +
                           image["source"]["data"]
                }},
                {"type": "text", "text": content[1]["text"]},
            ]},
        ]
    r = requests.post("https://openrouter.ai/api/v1/chat/completions", timeout=60,
        headers=headers,
        json={"model": AI_MODEL, "max_tokens": 280 if isinstance(content, str) else 80,
              "temperature": 1.08,
              "seed": int(time.time()) ^ uid, "messages": messages})
    if not r.ok:
        print("AI error", r.status_code); return None
    choices = r.json().get("choices", [])
    if not choices:
        return None
    text = " ".join((choices[0].get("message", {}).get("content") or "").split())
    if not text:
        return None
    if not isinstance(content, str):
        for separator in ("\n", ". ", "! ", "? "):
            if separator in text:
                text = text.split(separator, 1)[0].strip(" .!?\n")
                break
        text = text[:160].strip(" ,;:")
    if isinstance(content, str) and text:
        CONVERSATIONS.setdefault(uid, []).append({"role": "assistant", "content": text})
        CONVERSATIONS[uid][:] = CONVERSATIONS[uid][-MAX_HISTORY:]
    return text or None

def render(strokes):
    k = 2
    img = Image.new("RGB", (1000 * k, 1000 * k), "#f3ecdc")
    g = ImageDraw.Draw(img)
    for p in strokes[:30]:
        seg = [((a[0]-b[0])**2 + (a[1]-b[1])**2) ** .5 for a, b in zip(p, p[1:])]
        total, done = sum(seg) or 1, 0
        for a, b, l in zip(p, p[1:], seg):
            n = max(1, int(l / 2))
            for i in range(n + 1):
                t = i / n
                q = min(1, (done + l * t) / total)
                rad = 34 * (1.15 - q * q)
                x, y = a[0] + (b[0]-a[0]) * t, a[1] + (b[1]-a[1]) * t
                g.ellipse([(x-rad)*k, (y-rad)*k, (x+rad)*k, (y+rad)*k], fill="#1c1a18")
            done += l
    out = io.BytesIO()
    img.resize((1600, 1600), Image.LANCZOS).save(out, "PNG")
    return out.getvalue()

def picture(data, kind="image/png"):
    return [{"type": "image", "source": {"type": "base64", "media_type": kind,
             "data": base64.b64encode(data).decode()}},
            {"type": "text", "text": "Вот мой энсо. Истолкуй."}]

def add_caption(png, caption):
    image = Image.open(io.BytesIO(png)).convert("RGB")
    draw = ImageDraw.Draw(image)
    font = None
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Times New Roman.ttf", 64)
    except Exception:
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", 64)
        except Exception:
            font = ImageFont.load_default()
    lines = textwrap.wrap(caption, width=42)[:3]
    line_height = 82
    y = image.height - (line_height * len(lines)) - 90
    for line in lines:
        box = draw.textbbox((0, 0), line, font=font)
        x = (image.width - (box[2] - box[0])) // 2
        draw.text((x, y), line, fill="#1c1a18", font=font)
        y += line_height
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()

def handle(m):
    chat, uid = m["chat"]["id"], m["from"]["id"]
    say = lambda text, **kw: api("sendMessage", chat_id=chat, text=text[:4000], **kw)
    record_interaction(uid)
    text = m.get("text", "")
    command, _, argument = text.partition(" ")
    command = command.split("@", 1)[0].lower()
    if command == "/report":
        if not argument.strip():
            say("Напиши, что пошло не так: /report текст жалобы")
        else:
            complaint_id = record_complaint(uid, chat, argument.strip())
            say(f"Жалоба #{complaint_id} передана администратору. Спасибо.")
        return
    if command == "/admin":
        if uid not in ADMIN_IDS or chat != uid:
            say("Админ-раздел доступен только администратору в личном чате с ботом.")
        elif argument.strip().lower() == "complaints":
            say(admin_complaints())
        else:
            say(admin_summary())
        return
    if command == "/resolve":
        if uid not in ADMIN_IDS or chat != uid:
            say("Команда доступна только администратору в личном чате с ботом.")
        else:
            try:
                complaint_id = int(argument.strip())
            except ValueError:
                say("Формат: /resolve ID")
            else:
                say("Отмечено обработанной." if resolve_complaint(complaint_id)
                    else "Открытая жалоба с таким ID не найдена.")
        return
    if "web_app_data" in m:
        d = json.loads(m["web_app_data"]["data"])
        png = render(d["s"])
        phrase = ai(uid, picture(png)) or d["r"]
        png = add_caption(png, phrase)
        api("sendDocument", chat_id=chat, files={"document": ("enso.png", png)},
            caption="Твой энсо с толкованием.")
    elif "photo" in m:
        info = api("getFile", file_id=m["photo"][-1]["file_id"])["result"]
        url = TG.replace("/bot", "/file/bot") + "/" + info["file_path"]
        data = requests.get(url, timeout=60).content
        say(ai(uid, picture(data, "image/jpeg")) or
            "Без ключа ИИ я картинку не вижу, врать не буду. Но вот тебе: " + random.choice(KOANS))
    elif command == "/start":
        kb = {"keyboard": [[{"text": "◯ Рисовать", "web_app": {"url": APP}}]], "resize_keyboard": True} if APP else None
        say("Садись. Нарисуй круг, пришли фото или просто говори обо всём. "
            "Я отвечаю и помню ход беседы; /clear — начать заново. "
            "Если что-то пошло не так — /report текст жалобы.",
            **({"reply_markup": json.dumps(kb)} if kb else {}))
    elif "text" in m:
        if m["text"].strip() in ("/clear", "/reset"):
            CONVERSATIONS.pop(uid, None)
            say("Начинаем заново. Только не знаю.")
            return
        say(ai(uid, m["text"]) or random.choice(KOANS))

def load_offset():
    try:
        with open(OFFSET_FILE, "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except (FileNotFoundError, ValueError):
        return 0


def save_offset(offset):
    temporary = OFFSET_FILE + ".tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        f.write(str(offset))
    os.replace(temporary, OFFSET_FILE)


def main():
    init_db()
    me = api("getMe").get("result", {})
    log.info("Bot started: @%s", me.get("username", "unknown"))
    try:
        api("setMyCommands", commands=json.dumps([
            {"command": "start", "description": "Открыть бота"},
            {"command": "clear", "description": "Начать разговор заново"},
            {"command": "report", "description": "Пожаловаться на ответ"},
        ]))
        for admin_id in ADMIN_IDS:
            api("setMyCommands", commands=json.dumps([
                {"command": "admin", "description": "Статистика и жалобы"},
                {"command": "resolve", "description": "Закрыть жалобу по ID"},
            ]), scope=json.dumps({"type": "chat", "chat_id": admin_id}))
    except Exception:
        log.exception("Failed to configure bot commands")
    if APP and not APP.startswith("https://"):
        log.warning("WEBAPP_URL should use HTTPS for Telegram Mini Apps")

    offset = load_offset()
    while True:
        try:
            updates = api("getUpdates", offset=offset, timeout=50).get("result", [])
            for update in updates:
                offset = update["update_id"] + 1
                save_offset(offset)
                if "message" in update:
                    try:
                        handle(update["message"])
                    except Exception:
                        log.exception("Failed to handle update %s", update["update_id"])
            time.sleep(0.5)
        except requests.RequestException as e:
            log.error("Telegram/network error: %s", type(e).__name__)
            time.sleep(5)
        except Exception:
            log.exception("Unexpected bot loop error")
            time.sleep(5)


if __name__ == "__main__":
    main()

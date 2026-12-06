"""
Meme Radar Bot
--------------
প্রতিবার চালু হলে বট যা করে:
  1. টেলিগ্রামের নতুন কমান্ড পড়ে (/addadmin, /removeadmin, /admins ...)
  2. Google Trends আর Reddit থেকে এখন ভাইরাল হচ্ছে এমন জিনিস খোঁজে
  3. Gemini AI দিয়ে যাচাই করে, কোনটা দিয়ে মিম টোকেন বানানো যায়
  4. ভালো স্কোর পেলে ওনার আর সব অ্যাডমিনকে বাংলা + ইংরেজিতে মেসেজ পাঠায়
  5. data/state.json ফাইলে সব সেভ করে রাখে
"""

import html
import json
import os
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import requests

# ---------------- সেটিংস ----------------
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
OWNER_ID = int(os.environ.get("OWNER_ID", "0").strip() or 0)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

MIN_SCORE = int(os.environ.get("MIN_SCORE", "7"))        # এর কম স্কোর হলে অ্যালার্ট যাবে না
MAX_ALERTS_PER_RUN = int(os.environ.get("MAX_ALERTS", "3"))

# প্রথমটা কাজ না করলে বট নিজে পরেরটা চেষ্টা করবে
GEMINI_MODELS = [m for m in [
    os.environ.get("GEMINI_MODEL", "").strip(),
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
] if m]

TRENDS_COUNTRIES = ["US", "GB"]
SUBREDDITS = ["memes", "wholesomememes", "aww", "AnimalsBeingDerps", "Damnthatsinteresting"]

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "state.json")
TG_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
HEADERS = {"User-Agent": "meme-radar-bot/1.0 (telegram alert bot)"}


# ---------------- state (মেমোরি ফাইল) ----------------
def load_state():
    state = {}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, json.JSONDecodeError):
            state = {}
    state.setdefault("admins", [])
    state.setdefault("last_update_id", 0)
    state.setdefault("seen", [])
    state.setdefault("last_run", "")
    state.setdefault("heartbeat_day", "")
    return state


def save_state(state):
    state["seen"] = state["seen"][-2000:]  # ফাইল যেন অনেক বড় না হয়
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ---------------- টেলিগ্রাম ----------------
def tg_send(chat_id, text):
    try:
        r = requests.post(f"{TG_API}/sendMessage", json={
            "chat_id": chat_id,
            "text": text[:4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
        }, timeout=20)
        if not r.ok:
            print(f"[telegram] {chat_id} এ পাঠানো যায়নি: {r.text[:200]}")
        return r.ok
    except requests.RequestException as e:
        print(f"[telegram] error: {e}")
        return False


def is_owner(uid):
    return uid == OWNER_ID


def is_admin(state, uid):
    return is_owner(uid) or uid in state["admins"]


def all_receivers(state):
    ids = [OWNER_ID] + [a for a in state["admins"] if a != OWNER_ID]
    return [i for i in ids if i]


HELP_TEXT = (
    "🤖 <b>Meme Radar Bot</b>\n\n"
    "বট প্রতি ~১৫ মিনিটে ভাইরাল জিনিস খুঁজে আপনাকে জানাবে।\n"
    "⏱ কমান্ডের উত্তর সাথে সাথে না, পরের রানে (সর্বোচ্চ ~১৫ মিনিটে) আসবে।\n\n"
    "<b>সবার জন্য:</b>\n"
    "/id — নিজের টেলিগ্রাম আইডি দেখুন\n\n"
    "<b>অ্যাডমিনদের জন্য:</b>\n"
    "/status — বটের অবস্থা\n\n"
    "<b>শুধু ওনারের জন্য:</b>\n"
    "/addadmin 123456789 — অ্যাডমিন যোগ\n"
    "/removeadmin 123456789 — অ্যাডমিন বাদ\n"
    "/admins — অ্যাডমিন তালিকা"
)


def handle_commands(state):
    """টেলিগ্রামে জমে থাকা নতুন মেসেজ/কমান্ড পড়ে উত্তর দেয়।"""
    try:
        r = requests.get(f"{TG_API}/getUpdates",
                         params={"offset": state["last_update_id"] + 1, "timeout": 0},
                         timeout=20)
        updates = r.json().get("result", [])
    except (requests.RequestException, ValueError) as e:
        print(f"[telegram] updates পড়া যায়নি: {e}")
        return

    for up in updates:
        state["last_update_id"] = max(state["last_update_id"], up["update_id"])
        msg = up.get("message") or {}
        chat = msg.get("chat") or {}
        sender = msg.get("from") or {}
        text = (msg.get("text") or "").strip()
        if chat.get("type") != "private" or not text.startswith("/"):
            continue

        uid = sender.get("id")
        parts = text.split()
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1] if len(parts) > 1 else ""

        if cmd == "/id":
            tg_send(uid, f"🆔 আপনার আইডি: <code>{uid}</code>")
            continue

        if not is_admin(state, uid):
            tg_send(uid, "⛔ আপনার এই বট ব্যবহারের অনুমতি নেই।\n"
                         f"আপনার আইডি: <code>{uid}</code>\n"
                         "অনুমতি চাইলে আইডিটা বটের ওনারকে পাঠান।")
            continue

        if cmd in ("/start", "/help"):
            role = "👑 ওনার" if is_owner(uid) else "🛡 অ্যাডমিন"
            tg_send(uid, f"স্বাগতম! আপনি: {role}\n\n{HELP_TEXT}")

        elif cmd == "/status":
            tg_send(uid, "✅ বট চালু আছে\n"
                         f"🕒 শেষ রান (UTC): {state['last_run'] or 'এখনো না'}\n"
                         f"👥 অ্যাডমিন: {len(state['admins'])} জন\n"
                         f"🎯 ন্যূনতম স্কোর: {MIN_SCORE}/10")

        elif cmd == "/addadmin":
            if not is_owner(uid):
                tg_send(uid, "⛔ শুধু ওনার অ্যাডমিন যোগ করতে পারেন।")
            elif not arg.isdigit():
                tg_send(uid, "লিখুন এভাবে: <code>/addadmin 123456789</code>")
            elif int(arg) in state["admins"] or int(arg) == OWNER_ID:
                tg_send(uid, "ℹ️ এই আইডি আগে থেকেই আছে।")
            else:
                state["admins"].append(int(arg))
                tg_send(uid, f"✅ অ্যাডমিন যোগ হয়েছে: <code>{arg}</code>\n"
                             "⚠️ উনি যেন একবার বটে /start চাপেন, না হলে টেলিগ্রাম মেসেজ পাঠাতে দেয় না।")
                tg_send(int(arg), "🎉 আপনাকে Meme Radar Bot-এর অ্যাডমিন করা হয়েছে!")

        elif cmd == "/removeadmin":
            if not is_owner(uid):
                tg_send(uid, "⛔ শুধু ওনার অ্যাডমিন বাদ দিতে পারেন।")
            elif arg.isdigit() and int(arg) in state["admins"]:
                state["admins"].remove(int(arg))
                tg_send(uid, f"🗑 অ্যাডমিন বাদ দেওয়া হয়েছে: <code>{arg}</code>")
            else:
                tg_send(uid, "এই আইডি অ্যাডমিন তালিকায় নেই।")

        elif cmd == "/admins":
            if not is_owner(uid):
                tg_send(uid, "⛔ শুধু ওনার তালিকা দেখতে পারেন।")
            else:
                lines = "\n".join(f"• <code>{a}</code>" for a in state["admins"]) or "কেউ নেই"
                tg_send(uid, f"👑 ওনার: <code>{OWNER_ID}</code>\n\n🛡 অ্যাডমিন:\n{lines}")

        else:
            tg_send(uid, "❓ এই কমান্ড চিনি না। /help লিখুন।")


# ---------------- ভাইরাল জিনিস খোঁজা ----------------
def _child_text(el, name):
    """XML এ namespace থাকলেও নাম দিয়ে খুঁজে বের করে।"""
    for c in el.iter():
        if c.tag.split("}")[-1] == name and c.text:
            return c.text.strip()
    return ""


def fetch_google_trends():
    items = []
    for geo in TRENDS_COUNTRIES:
        try:
            r = requests.get("https://trends.google.com/trending/rss",
                             params={"geo": geo}, headers=HEADERS, timeout=20)
            root = ET.fromstring(r.content)
        except (requests.RequestException, ET.ParseError) as e:
            print(f"[trends {geo}] পড়া যায়নি: {e}")
            continue
        for it in root.iter("item"):
            title = _child_text(it, "title")
            if not title:
                continue
            link = _child_text(it, "news_item_url") or \
                f"https://www.google.com/search?q={requests.utils.quote(title)}"
            items.append({
                "id": f"gt:{title.lower()}",
                "source": f"Google Trends ({geo})",
                "title": title,
                "extra": f"সার্চ: {_child_text(it, 'approx_traffic')}; খবর: {_child_text(it, 'news_item_title')}",
                "link": link,
            })
    return items


def fetch_reddit():
    items = []
    for sub in SUBREDDITS:
        try:
            r = requests.get(f"https://www.reddit.com/r/{sub}/top.json",
                             params={"t": "day", "limit": 8}, headers=HEADERS, timeout=20)
            posts = r.json()["data"]["children"]
        except (requests.RequestException, ValueError, KeyError) as e:
            print(f"[reddit {sub}] পড়া যায়নি: {e}")
            continue
        for p in posts:
            d = p.get("data", {})
            if d.get("over_18") or d.get("stickied"):
                continue
            items.append({
                "id": f"rd:{d.get('id')}",
                "source": f"Reddit r/{sub}",
                "title": d.get("title", "")[:200],
                "extra": f"আপভোট: {d.get('ups', 0)}; কমেন্ট: {d.get('num_comments', 0)}",
                "link": "https://www.reddit.com" + d.get("permalink", ""),
            })
        time.sleep(1)  # Reddit যেন ব্লক না করে
    return items


# ---------------- AI বিশ্লেষণ ----------------
PROMPT = """You are a meme-culture analyst. Below is a list of things trending right now.
Judge each one: could it be presented well as a Solana meme token that people would enjoy and share on X?

Score high (8-10) for: cute or funny animals, relatable everyday-life humor, wholesome viral moments,
fresh internet trends, funny AI/tech moments — things already spreading fast.
Score LOW (0-3) for: deaths, tragedies, disasters, war, crime, illness, politics that could cause hate,
private ordinary people who did not choose fame, minors, and anything sexual.
If the meme is someone's original drawing/character or a brand, mention copyright risk.

Return ONLY a JSON array. One object per item, with these keys:
"id" (copy exactly), "score" (0-10 integer), "category" (dog/cat/animal/trend/AI/other),
"why_bn" (1-2 sentences in Bengali: why it can go viral),
"token_name" (English), "ticker" (like $WORD, max 8 letters),
"description_en" (1-2 funny English sentences for the token),
"x_post_en" (a short funny first X post in English, max 240 chars),
"image_idea_bn" (Bengali: idea for an ORIGINAL image, not copying the real photo),
"risk_bn" (Bengali: risks like copyright or sensitivity; empty string if none).

Items:
"""


def ask_gemini(items):
    listing = "\n".join(
        f'- id: {it["id"]} | source: {it["source"]} | title: {it["title"]} | {it["extra"]}'
        for it in items
    )
    body = {
        "contents": [{"role": "user", "parts": [{"text": PROMPT + listing}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            r = requests.post(url, json=body, timeout=120,
                              headers={"x-goog-api-key": GEMINI_API_KEY})
        except requests.RequestException as e:
            print(f"[gemini {model}] error: {e}")
            continue
        if not r.ok:
            print(f"[gemini {model}] {r.status_code}: {r.text[:200]}")
            continue  # অন্য মডেল চেষ্টা করি
        try:
            parts = r.json()["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
            result = json.loads(text)
            print(f"[gemini] মডেল কাজ করেছে: {model}")
            return result if isinstance(result, list) else None
        except (KeyError, IndexError, ValueError) as e:
            print(f"[gemini {model}] উত্তর বোঝা যায়নি: {e}")
    return None


def score_of(a):
    try:
        return int(float(str(a.get("score", 0)).split("/")[0]))
    except (ValueError, TypeError):
        return 0


# ---------------- মেসেজ সাজানো ----------------
def format_alert(item, a):
    e = html.escape
    lines = [
        f"🔥 <b>ভাইরাল অ্যালার্ট</b> — স্কোর <b>{score_of(a)}/10</b>",
        "",
        f"📌 <b>কী:</b> {e(item['title'])}",
        f"📊 {e(item['source'])} — {e(item['extra'])}",
        f"🏷 ক্যাটাগরি: {e(str(a.get('category', '')))}",
        f"🔗 <a href=\"{e(item['link'])}\">লিংক খুলুন</a>",
        "",
        f"💡 <b>কেন ভাইরাল হতে পারে:</b> {e(a.get('why_bn', ''))}",
        "",
        "🪙 <b>Token Idea</b>",
        f"Name: <b>{e(a.get('token_name', ''))}</b>  |  Ticker: <b>{e(a.get('ticker', ''))}</b>",
        f"📝 Description: {e(a.get('description_en', ''))}",
        "",
        f"🐦 <b>First X post:</b>\n<code>{e(a.get('x_post_en', ''))}</code>",
        "",
        f"🎨 <b>ছবির আইডিয়া:</b> {e(a.get('image_idea_bn', ''))}",
    ]
    if a.get("risk_bn"):
        lines += ["", f"⚠️ <b>ঝুঁকি:</b> {e(a['risk_bn'])}"]
    lines += ["", "<i>AI-এর অনুমান মাত্র, গ্যারান্টি না। নিজে যাচাই করে সিদ্ধান্ত নিন।</i>"]
    return "\n".join(lines)


# ---------------- মূল কাজ ----------------
def main():
    if not BOT_TOKEN or not OWNER_ID or not GEMINI_API_KEY:
        raise SystemExit("❌ BOT_TOKEN, OWNER_ID বা GEMINI_API_KEY পাওয়া যায়নি। GitHub Secrets চেক করুন।")

    state = load_state()
    now = datetime.now(timezone.utc)

    # ১. কমান্ড
    handle_commands(state)

    # ২. ভাইরাল জিনিস সংগ্রহ (আগে দেখা জিনিস বাদ)
    seen = set(state["seen"])
    candidates = [it for it in fetch_google_trends() + fetch_reddit() if it["id"] not in seen]
    unique = {it["id"]: it for it in candidates}
    candidates = list(unique.values())[:30]
    print(f"নতুন জিনিস পাওয়া গেছে: {len(candidates)}")

    # ৩. AI বিশ্লেষণ আর অ্যালার্ট
    if candidates:
        results = ask_gemini(candidates)
        if results is not None:
            by_id = {it["id"]: it for it in candidates}
            good = [a for a in results
                    if isinstance(a, dict) and a.get("id") in by_id
                    and score_of(a) >= MIN_SCORE]
            good.sort(key=score_of, reverse=True)

            for a in good[:MAX_ALERTS_PER_RUN]:
                text = format_alert(by_id[a["id"]], a)
                for chat_id in all_receivers(state):
                    tg_send(chat_id, text)
                    time.sleep(0.5)

            # AI যেগুলো দেখেছে সেগুলো আর দেখবে না
            state["seen"].extend(it["id"] for it in candidates)
            print(f"অ্যালার্ট পাঠানো হয়েছে: {min(len(good), MAX_ALERTS_PER_RUN)}")
        else:
            print("AI উত্তর দেয়নি, পরের রানে আবার চেষ্টা হবে।")

    # ৪. সেভ (দিনে অন্তত একবার ফাইল বদলায়, তাই GitHub workflow বন্ধ হবে না)
    state["last_run"] = now.strftime("%Y-%m-%d %H:%M")
    state["heartbeat_day"] = now.strftime("%Y-%m-%d")
    save_state(state)


if __name__ == "__main__":
    main()

import asyncio
try:
    asyncio.get_event_loop()
except RuntimeError:
    asyncio.set_event_loop(asyncio.new_event_loop())

import logging
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus, ParseMode
from pyrogram.errors import FloodWait
from pyrogram.types import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)


# --- Render Keep-Alive Web Server ---
class SimpleHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Anime Auto Caption & Post Bot is alive!")

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()

    def log_message(self, format, *args):
        return


def run_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), SimpleHandler)
    server.serve_forever()


threading.Thread(target=run_server, daemon=True).start()

# --- CONFIGURATION ---
API_ID = 33048137
API_HASH = "94a4d1f437612096d1a5e5128e46b0d8"
BOT_TOKEN = "8935859436:AAHLiwmj-8x5-U43bVpnJw8638tzGyo1BMs"

CHANNEL_URL = "https://t.me/AsianAnimeZone"

app = Client(
    "AnimeCaptionBot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    in_memory=True,
)

user_sessions = {}
saved_target_channels = {}

VIDEO_EXTENSIONS = (".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".m4v")


def format_num(val: str) -> str:
    nums = re.findall(r"\d+", val)
    if nums:
        return nums[0].zfill(2)
    return val.strip()


def normalize_url(text: str) -> str:
    text = text.strip()
    if text.startswith("@"):
        return f"https://t.me/{text[1:]}"
    if text.startswith("t.me/"):
        return f"https://{text}"
    return text


def is_video_document(message: Message) -> bool:
    if not message.document:
        return False
    mime = (message.document.mime_type or "").lower()
    fname = (message.document.file_name or "").lower()
    return mime.startswith("video/") or fname.endswith(VIDEO_EXTENSIONS)


def detect_quality(media_obj, caption_text: str = "") -> str:
    file_name = getattr(media_obj, "file_name", "") or ""
    search_text = f"{file_name} {caption_text or ''}".lower()

    if "4k" in search_text or "2160p" in search_text or "2160" in search_text:
        return "4k"
    if "1080p" in search_text or "1080" in search_text:
        return "1080p"
    if "720p" in search_text or "720" in search_text:
        return "720p"
    if "480p" in search_text or "480" in search_text:
        return "480p"

    w = getattr(media_obj, "width", 0) or 0
    h = getattr(media_obj, "height", 0) or 0
    max_side = max(w, h)
    min_side = min(w, h)

    if max_side >= 2560 or min_side >= 1440:
        return "4k"
    elif max_side >= 1900 or min_side >= 1000:
        return "1080p"
    elif max_side >= 1200 or min_side >= 700:
        return "720p"
    else:
        return "480p"


def build_caption(anime_name: str, season: str, episode: str, quality: str) -> str:
    return (
        f"<blockquote><b>{anime_name}</b>\n"
        f"──────────────────────\n"
        f"<b>» SEASON : S{season}</b>\n"
        f"<b>» EPISODE : {episode}</b>\n"
        f"<b>» QUALITY : {quality}</b>\n"
        f"<b>♫ AUDIO : HINDI #Official</b>\n"
        f"──────────────────────\n"
        f"<b>➽ POWERED BY : <a href=\"{CHANNEL_URL}\">[Asian Anime Zone]</a></b></blockquote>"
    )


def format_post_caption(message: Message) -> str:
    if not message.caption:
        return ""
    raw_html = message.caption.html
    has_quote = "<blockquote" in raw_html.lower()
    has_bold = "<b>" in raw_html.lower() or "<strong>" in raw_html.lower()

    if has_quote and has_bold:
        return raw_html
    elif has_quote and not has_bold:
        updated = re.sub(
            r"(<blockquote[^>]*>)",
            r"\1<b>",
            raw_html,
            flags=re.IGNORECASE,
        )
        updated = re.sub(
            r"(</blockquote>)",
            r"</b>\1",
            updated,
            flags=re.IGNORECASE,
        )
        return updated
    elif not has_quote and has_bold:
        return f"<blockquote>{raw_html}</blockquote>"
    else:
        return f"<blockquote><b>{raw_html}</b></blockquote>"


async def update_status(message: Message, session: dict):
    videos = [x for x in session["current_batch"] if x["type"] in ("video", "document")]
    s_count = sum(1 for x in session["current_batch"] if x["type"] == "sticker")
    detected_list = ", ".join(v["quality"] for v in videos) if videos else "নেই"
    batch_no = len(session["batches"]) + 1

    text = (
        f"📥 <b>Batch {batch_no} জমা হচ্ছে...</b>\n"
        f"🎬 ভিডিও: <b>{len(videos)}টি</b> ({detected_list})\n"
        f"🎨 স্টিকার: <b>{s_count}টি</b>\n\n"
        f"👉 এই ব্যাচ শেষ হলে /next -এ ক্লিক করুন।\n"
        f"↩️ ভুল হলে /undo অথবা বাতিল করতে /cancel -এ ক্লিক করুন।"
    )
    try:
        if session.get("status_msg"):
            await session["status_msg"].edit_text(text, parse_mode=ParseMode.HTML)
        else:
            session["status_msg"] = await message.reply_text(text, parse_mode=ParseMode.HTML)
    except Exception:
        session["status_msg"] = await message.reply_text(text, parse_mode=ParseMode.HTML)


@app.on_message(filters.command(["start", "help"]) & filters.private)
async def start_cmd(client: Client, message: Message):
    try:
        await client.set_bot_commands([
            BotCommand("capson", "অটো ক্যাপশন ব্যাচ শুরু করুন"),
            BotCommand("next", "ব্যাচ লক করে Season ও Episode দিন"),
            BotCommand("done", "সব ব্যাচ একসাথে ডেলিভারি নিন"),
            BotCommand("undo", "সর্বশেষ ব্যাচ মুছে ফেলুন"),
            BotCommand("post", "১০০+ চ্যানেলে একসাথে পোস্ট করুন"),
            BotCommand("setch", "টার্গেট চ্যানেল লিস্ট লক করুন"),
            BotCommand("samech", "আগের সেভ করা চ্যানেলগুলো নিন"),
            BotCommand("cancel", "চলমান কাজ বাতিল করুন"),
        ])
    except Exception:
        pass

    await message.reply_text(
        "👋 <b>Anime Auto Caption & Multi-Channel Post Bot রেডি!</b>\n\n"
        "🎬 <b>১. অটো ক্যাপশন ব্যাচ (ভিডিও + স্টিকার):</b>\n"
        "• শুরু করতে /capson লিখে অ্যানিমের নাম দিন (যেমন: <code>/capson Naruto</code>)\n"
        "• ভিডিও ও স্টিকার পাঠিয়ে /next -এ ক্লিক করুন → Season ও Episode দিন\n"
        "• সব ব্যাচ শেষে /done -এ ক্লিক করুন (ভুল হলে /undo)\n\n"
        "📢 <b>২. মাল্টি-চ্যানেল পোস্ট (১০০+ চ্যানেলে একসাথে):</b>\n"
        "• শুরু করতে /post -এ ক্লিক করুন\n"
        "• Link 1 ও Link 2 দিন\n"
        "• চ্যানেলের লিংক দিয়ে শেষ হলে /setch -এ ক্লিক করুন (আগের চ্যানেল নিতে /samech)\n"
        "• শেষে Photo + Caption পাঠান\n\n"
        "❌ যেকোনো কাজ বাতিল করতে /cancel -এ ক্লিক করুন।",
        parse_mode=ParseMode.HTML,
    )


@app.on_message(filters.command("cancel") & filters.private)
async def cancel_cmd(client: Client, message: Message):
    if message.from_user.id in user_sessions:
        del user_sessions[message.from_user.id]
        await message.reply_text("❌ বর্তমান সেশন বাতিল করা হয়েছে। নতুন করে শুরু করতে /capson বা /post -এ ক্লিক করুন।")
    else:
        await message.reply_text("কোনো চালু সেশন নেই। শুরু করতে /capson বা /post -এ ক্লিক করুন।")


# =====================================================================
#                       MULTI-CHANNEL POST SYSTEM
# =====================================================================

@app.on_message(filters.command("post") & filters.private)
async def post_cmd(client: Client, message: Message):
    parts = message.text.split(maxsplit=1)
    title = parts[1].strip() if len(parts) > 1 else "New Episode Post"

    user_sessions[message.from_user.id] = {
        "mode": "POST",
        "title": title,
        "state": "POST_WAIT_LINK1",
        "link1": "",
        "link2": "",
        "channels": [],
    }

    await message.reply_text(
        f"🎬 <b>Post Mode:</b> {title}\n\n"
        f"🔗 <b>SEND LINK 1</b>\n"
        f"এপিসোড আপডেট / মেইন চ্যানেলের লিংক দিন (✨ NEW EPISODE ADDED ↗️ বাটনের জন্য):\n\n"
        f"❌ বাতিল করতে /cancel -এ ক্লিক করুন।",
        parse_mode=ParseMode.HTML,
    )


@app.on_message(filters.command("samech") & filters.private)
async def samech_cmd(client: Client, message: Message):
    uid = message.from_user.id
    session = user_sessions.get(uid)
    if not session or session.get("mode") != "POST" or session.get("state") != "POST_WAIT_CHANNELS":
        return await message.reply_text("⚠️ এই কমান্ডটি শুধুমাত্র /post -এ চ্যানেল সিলেক্ট করার সময় কাজ করবে।")

    prev = saved_target_channels.get(uid)
    if not prev:
        return await message.reply_text("⚠️ আগে থেকে কোনো চ্যানেল লিস্ট সেভ করা নেই। চ্যানেলের লিংক দিন।")

    session["channels"] = list(prev)
    session["state"] = "POST_WAIT_MEDIA"
    await message.reply_text(
        f"✅ আগের সেভ করা <b>{len(session['channels'])}টি চ্যানেল</b> লোড হয়েছে!\n\n"
        f"📸 <b>SEND PHOTO + CAPTION</b>\n"
        f"এখন আপনার পোস্টের ফটো ও ক্যাপশন পাঠান বা ফরোয়ার্ড করুন (অটোমেটিক Bold + Quote বক্স বসবে)।\n\n"
        f"❌ বাতিল করতে /cancel -এ ক্লিক করুন।",
        parse_mode=ParseMode.HTML,
    )


@app.on_message(filters.command("setch") & filters.private)
async def setch_cmd(client: Client, message: Message):
    uid = message.from_user.id
    session = user_sessions.get(uid)
    if not session or session.get("mode") != "POST":
        return await message.reply_text("⚠️ আগে /post -এ ক্লিক করে শুরু করুন।")

    if session.get("state") != "POST_WAIT_CHANNELS":
        return await message.reply_text("⚠️ আগে Link 1 ও Link 2 সেট করুন।")

    if not session["channels"]:
        return await message.reply_text("⚠️ এখনো কোনো টার্গেট চ্যানেল যোগ করেননি! অন্তত ১টি চ্যানেলের লিংক দিন বা ওই চ্যানেল থেকে ১টি মেসেজ ফরোয়ার্ড করুন।")

    saved_target_channels[uid] = list(session["channels"])
    session["state"] = "POST_WAIT_MEDIA"

    await message.reply_text(
        f"🎯 মোট <b>{len(session['channels'])}টি চ্যানেল</b> লক হয়েছে!\n\n"
        f"📸 <b>SEND PHOTO + CAPTION</b>\n"
        f"এখন আপনার পোস্টের ফটো ও ক্যাপশন পাঠান বা ফরোয়ার্ড করুন (অটোমেটিক Bold + Quote বক্স বসবে)।\n\n"
        f"❌ বাতিল করতে /cancel -এ ক্লিক করুন।",
        parse_mode=ParseMode.HTML,
    )


# =====================================================================
#                       AUTO CAPTION BATCH SYSTEM
# =====================================================================

@app.on_message(filters.command("capson") & filters.private)
async def capson_cmd(client: Client, message: Message):
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        return await message.reply_text(
            "⚠️ অ্যানিমের নাম দিন!\nউদাহরণ: <code>/capson Naruto</code>",
            parse_mode=ParseMode.HTML,
        )

    anime_name = parts[1].strip()
    user_sessions[message.from_user.id] = {
        "mode": "CAPSON",
        "anime_name": anime_name,
        "state": "COLLECTING",
        "current_batch": [],
        "batches": [],
        "temp_season": "01",
        "status_msg": None,
    }

    await message.reply_text(
        f"🎬 <b>Anime Set:</b> {anime_name}\n\n"
        f"এখন <b>Batch 1</b>-এর ভিডিও এবং স্টিকারগুলো আপনার পছন্দের সিরিয়ালে পাঠান।\n"
        f"📌 পাঠানো শেষ হলে /next -এ ক্লিক করুন।\n"
        f"❌ বাতিল করতে /cancel -এ ক্লিক করুন।",
        parse_mode=ParseMode.HTML,
    )


@app.on_message(filters.command("undo") & filters.private)
async def undo_cmd(client: Client, message: Message):
    session = user_sessions.get(message.from_user.id)
    if not session or session.get("mode") != "CAPSON":
        return await message.reply_text("⚠️ কোনো সক্রিয় /capson সেশন নেই।")

    if session["current_batch"] or session["state"] in ("WAITING_SEASON", "WAITING_EPISODE"):
        session["current_batch"] = []
        session["state"] = "COLLECTING"
        session["status_msg"] = None
        batch_no = len(session["batches"]) + 1
        return await message.reply_text(
            f"↩️ বর্তমান অসম্পূর্ণ <b>Batch {batch_no}</b> মুছে ফেলা হয়েছে।\n"
            f"আবার <b>Batch {batch_no}</b>-এর ভিডিও ও স্টিকার পাঠান।\n"
            f"🚀 সব ব্যাচ শেষ হয়ে থাকলে /done -এ ক্লিক করুন।",
            parse_mode=ParseMode.HTML,
        )

    if session["batches"]:
        removed = session["batches"].pop()
        batch_no = len(session["batches"]) + 1
        return await message.reply_text(
            f"↩️ সর্বশেষ সেভ করা <b>Batch {batch_no} (S{removed['season']} - EP {removed['episode']})</b> মুছে ফেলা হয়েছে।\n"
            f"📊 এখন মোট জমা আছে: <b>{len(session['batches'])}টি ব্যাচ</b>।\n\n"
            f"➕ নতুন ভিডিও দিন অথবা সব শেষ হলে /done -এ ক্লিক করুন।",
            parse_mode=ParseMode.HTML,
        )

    await message.reply_text("⚠️ মোছার মতো কোনো ব্যাচ নেই।")


@app.on_message(filters.command("next") & filters.private)
async def next_cmd(client: Client, message: Message):
    session = user_sessions.get(message.from_user.id)
    if not session or session.get("mode") != "CAPSON":
        return await message.reply_text("⚠️ আগে /capson লিখে অ্যানিমের নাম দিয়ে শুরু করুন।")

    v_count = sum(1 for x in session["current_batch"] if x["type"] in ("video", "document"))
    s_count = sum(1 for x in session["current_batch"] if x["type"] == "sticker")

    if v_count == 0:
        return await message.reply_text("⚠️ এই ব্যাচে এখনো কোনো ভিডিও দেননি! আগে ভিডিও দিন তারপর /next -এ ক্লিক করুন।")

    session["state"] = "WAITING_SEASON"
    batch_no = len(session["batches"]) + 1
    await message.reply_text(
        f"📦 <b>Batch {batch_no} লক হয়েছে!</b> (ভিডিও: {v_count}টি, স্টিকার: {s_count}টি)\n\n"
        f"📌 এখন এই ব্যাচের <b>Season নাম্বার</b> দিন (যেমন: 01):\n"
        f"↩️ ভুল হলে /undo -এ ক্লিক করুন।",
        parse_mode=ParseMode.HTML,
    )


@app.on_message(filters.command("done") & filters.private)
async def done_cmd(client: Client, message: Message):
    uid = message.from_user.id
    session = user_sessions.get(uid)
    if not session or session.get("mode") != "CAPSON":
        return await message.reply_text("⚠️ কোনো সক্রিয় /capson সেশন নেই।")

    if session["current_batch"]:
        return await message.reply_text(
            "⚠️ আপনার শেষ ব্যাচের Season ও Episode এখনো সেট করা হয়নি!\n"
            "আগে /next -এ ক্লিক করে Season ও Episode দিন, তারপর /done -এ ক্লিক করুন।"
        )

    if not session["batches"]:
        return await message.reply_text("⚠️ কোনো ব্যাচ সেভ করা নেই!")

    anime_name = session["anime_name"]
    batches = session["batches"]
    total_videos = sum(
        sum(1 for x in b["items"] if x["type"] in ("video", "document"))
        for b in batches
    )

    await message.reply_text(
        f"🚀 <b>ডেলিভারি শুরু হচ্ছে...</b>\n"
        f"মোট ব্যাচ: <b>{len(batches)}টি</b> | মোট ভিডিও: <b>{total_videos}টি</b>\n"
        f"আপনার দেওয়া সিরিয়াল অনুযায়ী পাঠানো হচ্ছে...",
        parse_mode=ParseMode.HTML,
    )

    for batch in batches:
        season = batch["season"]
        episode = batch["episode"]

        for item in batch["items"]:
            while True:
                try:
                    if item["type"] == "sticker":
                        await client.send_sticker(
                            chat_id=message.chat.id,
                            sticker=item["file_id"],
                        )
                    elif item["type"] == "video":
                        caption = build_caption(anime_name, season, episode, item["quality"])
                        await client.send_video(
                            chat_id=message.chat.id,
                            video=item["file_id"],
                            caption=caption,
                            parse_mode=ParseMode.HTML,
                        )
                    elif item["type"] == "document":
                        caption = build_caption(anime_name, season, episode, item["quality"])
                        await client.send_document(
                            chat_id=message.chat.id,
                            document=item["file_id"],
                            caption=caption,
                            parse_mode=ParseMode.HTML,
                        )
                    await asyncio.sleep(1.3)
                    break
                except FloodWait as e:
                    await asyncio.sleep(e.value + 1)
                except Exception as err:
                    logging.error(f"Send error: {err}")
                    break

    del user_sessions[uid]
    await message.reply_text(
        "✅ <b>সবগুলো ব্যাচ সফলভাবে পাঠানো শেষ!</b>\n\n"
        "📢 চ্যানেলে পোস্ট করতে চাইলে এখন /post -এ ক্লিক করুন।",
        parse_mode=ParseMode.HTML,
    )


# =====================================================================
#                   UNIFIED MESSAGE & MEDIA ROUTER
# =====================================================================

@app.on_message(
    filters.private
    & ~filters.command([
        "start", "help", "capson", "next", "undo",
        "done", "cancel", "post", "setch", "samech",
    ])
)
async def unified_router(client: Client, message: Message):
    uid = message.from_user.id
    session = user_sessions.get(uid)
    if not session:
        return

    mode = session.get("mode")
    state = session.get("state")

    # ---------------- POST MODE FLOW ----------------
    if mode == "POST":
        if state == "POST_WAIT_LINK1":
            if not message.text:
                return await message.reply_text("⚠️ মেইন চ্যানেলের টেক্সট লিংক দিন (যেমন: https://t.me/AsianAnimeZone)।")
            url = normalize_url(message.text)
            if not url.startswith(("http://", "https://", "tg://")):
                return await message.reply_text("⚠️ সঠিক লিংক দিন (https://t.me/...)।")

            session["link1"] = url
            session["state"] = "POST_WAIT_LINK2"
            return await message.reply_text(
                "✅ <b>LINK 1 SAVED!</b>\n\n"
                "🔗 <b>SEND LINK 2</b>\n"
                "এখন Backup চ্যানেলের লিংক দিন (♻️ BACKUP বাটনের জন্য):\n\n"
                "❌ বাতিল করতে /cancel -এ ক্লিক করুন।",
                parse_mode=ParseMode.HTML,
            )

        if state == "POST_WAIT_LINK2":
            if not message.text:
                return await message.reply_text("⚠️ Backup চ্যানেলের টেক্সট লিংক দিন।")
            url = normalize_url(message.text)
            if not url.startswith(("http://", "https://", "tg://")):
                return await message.reply_text("⚠️ সঠিক লিংক দিন (https://t.me/...)।")

            session["link2"] = url
            session["state"] = "POST_WAIT_CHANNELS"

            extra_tip = ""
            if saved_target_channels.get(uid):
                extra_tip = f"\n💡 আগের সেভ করা <b>{len(saved_target_channels[uid])}টি চ্যানেল</b> সরাসরি নিতে /samech -এ ক্লিক করুন।\n"

            return await message.reply_text(
                "✅ <b>LINK 2 SAVED!</b>\n\n"
                "📢 <b>এখন যে চ্যানেলে পোস্ট করতে চান সেই চ্যানেলের লিংক দিন:</b>\n"
                "• পাবলিক চ্যানেল হলে লিংক (https://t.me/username) বা @username দিন\n"
                "• প্রাইভেট চ্যানেল হলে ওই চ্যানেল থেকে <b>যেকোনো ১টি মেসেজ এখানে ফরোয়ার্ড করুন</b>\n"
                f"{extra_tip}\n"
                "👉 চ্যানেল দেওয়া শেষ হলে /setch -এ ক্লিক করুন।\n"
                "❌ বাতিল করতে /cancel -এ ক্লিক করুন।",
                parse_mode=ParseMode.HTML,
            )

        if state == "POST_WAIT_CHANNELS":
            target_chat = None

            if message.forward_from_chat:
                target_chat = message.forward_from_chat
            elif message.text:
                raw = message.text.strip()
                private_post_match = re.search(r"t\.me/c/(\d+)", raw)

                if ("t.me/+" in raw or "joinchat/" in raw) and not private_post_match:
                    return await message.reply_text(
                        "⚠️ প্রাইভেট ইনভাইট লিংক (t.me/+...) থেকে টেলিগ্রাম বট চ্যানেল আইডি ধরতে পারে না।\n"
                        "👉 প্রাইভেট চ্যানেল যোগ করতে ওই চ্যানেল থেকে <b>যেকোনো ১টি মেসেজ এখানে ফরোয়ার্ড করুন</b> অথবা -100... আইডি দিন।",
                        parse_mode=ParseMode.HTML,
                    )

                if private_post_match:
                    identifier = int(f"-100{private_post_match.group(1)}")
                elif "t.me/" in raw:
                    identifier = raw.split("t.me/")[-1].split("/")[0].split("?")[0]
                elif raw.lstrip("-").isdigit():
                    identifier = int(raw)
                else:
                    identifier = raw

                try:
                    target_chat = await client.get_chat(identifier)
                except Exception as e:
                    return await message.reply_text(
                        f"❌ চ্যানেলটি খুঁজে পাওয়া যায়নি বা বট ওই চ্যানেলে অ্যাডমিন নেই!\n"
                        f"আগে বটকে চ্যানেলে Admin বানিয়ে আবার চেষ্টা করুন।\n<code>{e}</code>",
                        parse_mode=ParseMode.HTML,
                    )
            else:
                return await message.reply_text("⚠️ চ্যানেলের লিংক দিন অথবা চ্যানেল থেকে ১টি পোস্ট ফরোয়ার্ড করুন।")

            safe_title = (target_chat.title or str(target_chat.id)).replace("<", "&lt;").replace(">", "&gt;")

            try:
                me = await client.get_me()
                member = await client.get_chat_member(target_chat.id, me.id)
                if member.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
                    return await message.reply_text(
                        f"⚠️ বটটি <b>{safe_title}</b> চ্যানেলে অ্যাডমিন নেই!\n"
                        f"আগে বটকে চ্যানেলে Admin বানিয়ে তারপর আবার লিংক দিন।",
                        parse_mode=ParseMode.HTML,
                    )
            except Exception:
                return await message.reply_text(
                    f"⚠️ বটটি <b>{safe_title}</b> চ্যানেলে অ্যাডমিন নেই বা অ্যাক্সেস পাচ্ছে না!\n"
                    f"আগে বটকে চ্যানেলে Admin বানিয়ে তারপর আবার লিংক দিন।",
                    parse_mode=ParseMode.HTML,
                )

            if any(c["id"] == target_chat.id for c in session["channels"]):
                return await message.reply_text(
                    f"⚠️ <b>{safe_title}</b> আগেই লিস্টে যুক্ত আছে! (মোট: <b>{len(session['channels'])}টি</b>)\n"
                    f"➕ আরও কোনো চ্যানেলে পোস্ট করতে চাইলে সেই চ্যানেলের লিংক দিন, অথবা শেষ করতে /setch -এ ক্লিক করুন।",
                    parse_mode=ParseMode.HTML,
                )

            session["channels"].append({
                "id": target_chat.id,
                "title": safe_title,
            })
            total_ch = len(session["channels"])

            return await message.reply_text(
                f"✅ <b>চ্যানেল যুক্ত হয়েছে:</b> {safe_title}\n"
                f"📊 মোট চ্যানেল: <b>{total_ch}টি</b>\n\n"
                f"➕ আরও কোনো চ্যানেলে পোস্ট করতে চাইলে সেই চ্যানেলের লিংক দিন (বা পোস্ট ফরোয়ার্ড করুন)।\n"
                f"👉 আর চ্যানেল না থাকলে /setch -এ ক্লিক করুন।\n"
                f"❌ বাতিল করতে /cancel -এ ক্লিক করুন।",
                parse_mode=ParseMode.HTML,
            )

        if state == "POST_WAIT_MEDIA":
            if not (message.photo or message.video or is_video_document(message)):
                return await message.reply_text("⚠️ ফটো + ক্যাপশন (বা ভিডিও + ক্যাপশন) পাঠান বা ফরোয়ার্ড করুন!")

            final_caption = format_post_caption(message)
            buttons = InlineKeyboardMarkup([
                [InlineKeyboardButton("✨ NEW EPISODE ADDED ↗️", url=session["link1"])],
                [InlineKeyboardButton("♻️ BACKUP", url=session["link2"])],
            ])

            channels = session["channels"]
            status_msg = await message.reply_text(
                f"🚀 <b>{len(channels)}টি চ্যানেলে পোস্ট পাঠানো শুরু হচ্ছে...</b>",
                parse_mode=ParseMode.HTML,
            )

            success_count = 0
            failed_list = []

            for idx, ch in enumerate(channels, start=1):
                while True:
                    try:
                        if message.photo:
                            await client.send_photo(
                                chat_id=ch["id"],
                                photo=message.photo.file_id,
                                caption=final_caption,
                                parse_mode=ParseMode.HTML,
                                reply_markup=buttons,
                            )
                        elif message.video:
                            await client.send_video(
                                chat_id=ch["id"],
                                video=message.video.file_id,
                                caption=final_caption,
                                parse_mode=ParseMode.HTML,
                                reply_markup=buttons,
                            )
                        elif is_video_document(message):
                            await client.send_document(
                                chat_id=ch["id"],
                                document=message.document.file_id,
                                caption=final_caption,
                                parse_mode=ParseMode.HTML,
                                reply_markup=buttons,
                            )
                        success_count += 1
                        await asyncio.sleep(0.5)
                        break
                    except FloodWait as e:
                        await asyncio.sleep(e.value + 1)
                    except Exception as err:
                        logging.error(f"Post failed in {ch['title']}: {err}")
                        failed_list.append(ch["title"])
                        break

                if idx % 25 == 0 and idx < len(channels):
                    try:
                        await status_msg.edit_text(
                            f"⏳ পোস্ট চলছে... (<b>{idx}/{len(channels)}</b> চ্যানেল সম্পন্ন)",
                            parse_mode=ParseMode.HTML,
                        )
                    except Exception:
                        pass

            del user_sessions[uid]

            report = (
                f"✅ <b>POSTED SUCCESSFULLY!</b>\n\n"
                f"🎬 <b>পোস্ট:</b> {session['title']}\n"
                f"📢 <b>সফল হয়েছে:</b> {success_count}টি চ্যানেলে\n"
                f"✨ <b>ফরম্যাট:</b> Bold + Quote Box যুক্ত হয়েছে\n\n"
                f"📢 আরেকটি পোস্ট করতে /post -এ ক্লিক করুন।"
            )
            if failed_list:
                failed_preview = ", ".join(failed_list[:10])
                report += f"\n\n⚠️ <b>ব্যর্থ হয়েছে ({len(failed_list)}টি — বট অ্যাডমিন নেই):</b>\n{failed_preview}"

            return await message.reply_text(report, parse_mode=ParseMode.HTML)
    # ---------------- CAPSON MODE FLOW ----------------
    if mode == "CAPSON":
        if message.video or is_video_document(message) or message.sticker:
            if state == "WAITING_SEASON":
                return await message.reply_text("⚠️ আগে বর্তমান ব্যাচের <b>Season নাম্বার</b> দিন (যেমন: 01)!", parse_mode=ParseMode.HTML)
            if state == "WAITING_EPISODE":
                return await message.reply_text("⚠️ আগে বর্তমান ব্যাচের <b>Episode নাম্বার</b> দিন (যেমন: 01)!", parse_mode=ParseMode.HTML)

            if message.video:
                quality = detect_quality(message.video, message.caption or "")
                session["current_batch"].append({
                    "type": "video",
                    "file_id": message.video.file_id,
                    "quality": quality,
                })
            elif is_video_document(message):
                quality = detect_quality(message.document, message.caption or "")
                session["current_batch"].append({
                    "type": "document",
                    "file_id": message.document.file_id,
                    "quality": quality,
                })
            elif message.sticker:
                session["current_batch"].append({
                    "type": "sticker",
                    "file_id": message.sticker.file_id,
                })
            return await update_status(message, session)

        if message.text:
            if state == "WAITING_SEASON":
                if not re.search(r"\d+", message.text):
                    return await message.reply_text("⚠️ সঠিক Season নাম্বার দিন! যেমন: 01")

                session["temp_season"] = format_num(message.text)
                session["state"] = "WAITING_EPISODE"
                batch_no = len(session["batches"]) + 1
                return await message.reply_text(
                    f"✅ Season সেট হয়েছে: <b>S{session['temp_season']}</b>\n\n"
                    f"📌 এখন <b>Batch {batch_no}</b>-এর <b>Episode নাম্বার</b> দিন (যেমন: 01):\n"
                    f"↩️ ভুল হলে /undo -এ ক্লিক করুন।",
                    parse_mode=ParseMode.HTML,
                )

            if state == "WAITING_EPISODE":
                if not re.search(r"\d+", message.text):
                    return await message.reply_text("⚠️ সঠিক Episode নাম্বার দিন! যেমন: 01")

                season_str = session["temp_season"]
                episode_str = format_num(message.text)

                session["batches"].append({
                    "season": season_str,
                    "episode": episode_str,
                    "items": list(session["current_batch"]),
                })
                session["current_batch"] = []
                session["state"] = "COLLECTING"
                session["status_msg"] = None

                total_batches = len(session["batches"])
                total_vids = sum(
                    sum(1 for x in b["items"] if x["type"] in ("video", "document"))
                    for b in session["batches"]
                )
                next_batch = total_batches + 1

                return await message.reply_text(
                    f"✅ <b>Batch {total_batches} সেভ হয়েছে!</b> (<b>S{season_str} - EP {episode_str}</b>)\n"
                    f"📊 মোট জমা হয়েছে: <b>{total_batches}টি ব্যাচ ({total_vids}টি ভিডিও)</b>\n\n"
                    f"➕ এখন <b>Batch {next_batch}</b>-এর ভিডিও ও স্টিকার পাঠান।\n"
                    f"🚀 সব ব্যাচ শেষ হলে /done -এ ক্লিক করুন।\n"
                    f"↩️ ভুল হলে /undo -এ ক্লিক করুন।\n"
                    f"❌ বাতিল করতে /cancel -এ ক্লিক করুন।",
                    parse_mode=ParseMode.HTML,
                )


print("Anime Auto Caption & Multi-Channel Post Bot is running...")
app.run()

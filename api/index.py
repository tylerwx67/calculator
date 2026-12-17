import ast
import asyncio
import html
import operator
import os
import random
import re
import time
from typing import List

import psycopg2
from fastapi import FastAPI, Request
from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ================= CONFIG =================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))

# Neon ချိတ်ရင် Vercel Environment Variables ထဲ အလိုအလျောက် ဝင်ပါမယ်
DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL", "")

# ကိုယ်သုံးချင်တဲ့ Premium Emoji ID တွေနဲ့ Fallback Emoji တွေ ထည့်ပါ
PREMIUM_EMOJIS = [
    ("5368324170671202286", "🔥"),
    ("5440660757194744323", "⚡"),
    ("5258011929993026890", "✨"),
    ("5334882760735598374", "🎯"),
    ("5465665476971471368", "🚀"),
]
# ==========================================

app = FastAPI()
_db_initialized = False


# --- DATABASE (Neon PostgreSQL) ---
def get_conn():
    return psycopg2.connect(DATABASE_URL)


def init_db() -> None:
    global _db_initialized
    if _db_initialized or not DATABASE_URL:
        return
    conn = get_conn()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        user_id BIGINT PRIMARY KEY,
                        username TEXT,
                        first_name TEXT,
                        joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
        _db_initialized = True
    finally:
        conn.close()


def save_user(user_id: int, username: str | None, first_name: str | None) -> None:
    if not DATABASE_URL:
        return
    init_db()
    conn = get_conn()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO users (user_id, username, first_name)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET
                        username = EXCLUDED.username,
                        first_name = EXCLUDED.first_name
                    """,
                    (user_id, username or "", first_name or ""),
                )
    finally:
        conn.close()


def get_all_users() -> List[int]:
    if not DATABASE_URL:
        return []
    init_db()
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id FROM users")
            return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()


def get_user_count() -> int:
    if not DATABASE_URL:
        return 0
    init_db()
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM users")
            return int(cur.fetchone()[0])
    finally:
        conn.close()


# --- CALCULATOR ENGINE ---
OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

UNARY_OPERATORS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

MATH_PATTERN = re.compile(r"^[\d\s\+\-\*\/×÷%\^\(\)\.]+$")


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent too large")
        return OPERATORS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPERATORS:
        return UNARY_OPERATORS[type(node.op)](_eval_node(node.operand))
    raise ValueError("Invalid expression")


def calculate(text: str) -> tuple[str, str] | None:
    cleaned = text.strip()
    if not cleaned or not MATH_PATTERN.match(cleaned):
        return None
    if not any(op in cleaned for op in "+-*/×÷%^"):
        return None

    expr = cleaned.replace("×", "*").replace("÷", "/").replace("^", "**")

    try:
        tree = ast.parse(expr, mode="eval")
        result = _eval_node(tree.body)
    except ZeroDivisionError:
        return cleaned.replace(" ", ""), "Error (0 နှင့် စား၍မရပါ)"
    except Exception:
        return None

    if isinstance(result, float):
        formatted = (
            str(int(result))
            if result.is_integer()
            else f"{result:.6f}".rstrip("0").rstrip(".")
        )
    else:
        formatted = str(result)

    return cleaned.replace(" ", ""), formatted


def get_random_premium_emoji() -> str:
    emoji_id, fallback = random.choice(PREMIUM_EMOJIS)
    return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>'


# --- BOT HANDLERS ---
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user:
        save_user(user.id, user.username, user.first_name)

    emoji = get_random_premium_emoji()
    await update.message.reply_text(
        f"{emoji} <b>Calculator Bot</b> မှ ကြိုဆိုပါတယ်။\n\n"
        "တွက်ချက်လိုသော ပုစ္ဆာကို တိုက်ရိုက်ရိုက်ပို့ပါ။\n"
        "ဥပမာ: <code>1+1</code>, <code>25*4</code>, <code>(10+5)/3</code>",
        parse_mode=ParseMode.HTML,
    )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or update.effective_user.id != OWNER_ID:
        return
    total = get_user_count()
    await update.message.reply_text(
        f"📊 <b>Bot Statistics</b>\n👥 စုစုပေါင်း User: <b>{total}</b> ဦး",
        parse_mode=ParseMode.HTML,
    )


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or update.effective_user.id != OWNER_ID:
        await update.message.reply_text("⛔ ဤ Command ကို Bot Owner တစ်ဦးတည်းသာ သုံးခွင့်ရှိပါသည်။")
        return

    reply_msg = update.message.reply_to_message
    if not reply_msg:
        await update.message.reply_text(
            "📢 <b>Broadcast ပို့နည်း</b>\n\n"
            "ပို့ချင်တဲ့ Message (စာ၊ ပုံ၊ ဗီဒီယို၊ Premium Emoji၊ Sticker စသည်) ကို Bot ဆီ အရင်ပို့ပါ။\n"
            "ပြီးရင် အဲ့ဒီ Message ကို <b>Reply ပြန်ပြီး</b> <code>/broadcast</code> လို့ ရိုက်ပါ။",
            parse_mode=ParseMode.HTML,
        )
        return

    users = get_all_users()
    total = len(users)
    if total == 0:
        await update.message.reply_text("Database ထဲမှာ User မရှိသေးပါ။")
        return

    status_msg = await update.message.reply_text(
        f"⏳ Broadcast စတင်နေပါပြီ... (စုစုပေါင်း: {total} ဦး)"
    )

    success = 0
    blocked = 0
    failed = 0
    start_time = time.time()

    for user_id in users:
        try:
            await context.bot.copy_message(
                chat_id=user_id,
                from_chat_id=reply_msg.chat_id,
                message_id=reply_msg.message_id,
            )
            success += 1
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after)
            try:
                await context.bot.copy_message(
                    chat_id=user_id,
                    from_chat_id=reply_msg.chat_id,
                    message_id=reply_msg.message_id,
                )
                success += 1
            except Exception:
                failed += 1
        except Forbidden:
            blocked += 1
        except (BadRequest, Exception):
            failed += 1

        await asyncio.sleep(0.03)

    elapsed = round(time.time() - start_time, 1)
    report = (
        "✅ <b>Broadcast ပြီးဆုံးပါပြီ</b>\n\n"
        f"👥 စုစုပေါင်း User: <b>{total}</b>\n"
        f"📨 အောင်မြင်စွာ ပို့ပြီး: <b>{success}</b>\n"
        f"🚫 Bot ကို Block ထားသူ: <b>{blocked}</b>\n"
        f"⚠️ မအောင်မြင်သူ: <b>{failed}</b>\n"
        f"⏱ ကြာချိန်: <b>{elapsed}s</b>"
    )
    await status_msg.edit_text(report, parse_mode=ParseMode.HTML)


async def calc_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return

    user = update.effective_user
    if user:
        save_user(user.id, user.username, user.first_name)

    calc_result = calculate(update.message.text)
    if not calc_result:
        return

    expression, answer = calc_result
    emoji = get_random_premium_emoji()
    safe_expr = html.escape(expression)
    safe_ans = html.escape(answer)

    await update.message.reply_text(
        f"{emoji} {safe_expr}={safe_ans}",
        parse_mode=ParseMode.HTML,
    )


def create_bot_app() -> Application:
    ptb_app = Application.builder().token(BOT_TOKEN).build()
    ptb_app.add_handler(CommandHandler("start", start_command))
    ptb_app.add_handler(CommandHandler("stats", stats_command))
    ptb_app.add_handler(CommandHandler("broadcast", broadcast_command))
    ptb_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, calc_handler))
    return ptb_app


# --- FASTAPI ROUTES (VERCEL) ---
@app.get("/")
@app.get("/{path:path}")
async def handle_get(request: Request, path: str = ""):
    if "set_webhook" in path or request.query_params.get("set") == "1":
        if not BOT_TOKEN:
            return {"ok": False, "error": "BOT_TOKEN not set"}
        host = request.headers.get("x-forwarded-host") or request.headers.get("host")
        webhook_url = f"https://{host}/webhook"
        ptb_app = create_bot_app()
        async with ptb_app:
            await ptb_app.bot.set_webhook(url=webhook_url)
        return {"ok": True, "webhook_url": webhook_url}

    return {"status": "ok", "message": "Calculator Bot is running on Vercel with Neon!"}


@app.post("/")
@app.post("/{path:path}")
async def telegram_webhook(request: Request, path: str = ""):
    if not BOT_TOKEN:
        return {"ok": False, "error": "BOT_TOKEN not set"}
    data = await request.json()
    ptb_app = create_bot_app()
    async with ptb_app:
        update = Update.de_json(data, ptb_app.bot)
        await ptb_app.process_update(update)
    return {"ok": True}

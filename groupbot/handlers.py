"""aiogram handlers. Bot-facing texts are Uzbek (Latin script)."""
import asyncio
import logging
import re
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from . import config
from .detect import normalize
from .assist import Assistant
from .media import find_links, handle_link
from .stt import transcribe
from .tips import Brain

router = Router()
in_group = F.chat.id == config.GROUP_ID
_tasks: set = set()

INTRO = "Salom! Men guruh yordamchisiman. Matn va ovozli xabarlarni tushunaman. Tafsilot: /about"
ABOUT = (
    "Men Choyxonachi, guruhimiz yordamchisiman.\n\n"
    "/savol - savolingizga javob beraman (yoki meni belgilang)\n"
    "/tafsir - xabarga javob qilib yozing, ma'nosini tushuntiraman\n"
    "/ovoz - xabardan so'rovnoma tuzaman\n"
    "Instagram va X havolalaridagi rasm va videoni yuklab beraman.\n"
    "Har kuni kechqurun do'stlik haqida bitta maslahat beraman.\n\n"
    "Xabarlaringiz matnini saqlamayman."
)


def spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_done)


def _done(task: asyncio.Task) -> None:
    _tasks.discard(task)
    if not task.cancelled() and task.exception():
        logging.error("Background task failed (%s)", type(task.exception()).__name__)  # type only: may hold a link


def kb(prefix: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Foydali", callback_data=f"{prefix}:1"),
        InlineKeyboardButton(text="O'rinsiz", callback_data=f"{prefix}:0"),
    ]])


async def post(bot: Bot, text: str | None, prefix: str) -> None:
    """prefix: bt = basic tip, cx = context tip, fb = compromise nudge."""
    if text:
        await bot.send_message(config.GROUP_ID, text, reply_markup=kb(prefix))


async def is_admin(m: Message) -> bool:
    if m.sender_chat and m.sender_chat.id == m.chat.id:  # anonymous admin
        return True
    if not m.from_user:
        return False
    try:
        member = await m.bot.get_chat_member(m.chat.id, m.from_user.id)
        return member.status in ("creator", "administrator")
    except Exception:
        logging.exception("Admin check failed")
        return False


@router.message(Command("about"), in_group)
async def about(m: Message):
    await m.answer(ABOUT)


@router.message(Command("kuzatuv"), in_group)
async def cmd_observe(m: Message, command: CommandObject, brain: Brain):
    if not await is_admin(m):
        return
    try:
        days = float(command.args or "")
    except ValueError:
        days = -1
    if not 0 <= days <= 365:
        await m.answer("Foydalanish: /kuzatuv N (0-365 kun)")
        return
    brain.store.set_observation(days)
    await m.answer(f"Kuzatuv: {days:g} kun, hisob hozirdan boshlandi.")


@router.message(Command("tavsiya"), in_group)
async def cmd_tip(m: Message, brain: Brain):
    """Admin: post a basic tip now."""
    if not await is_admin(m):
        return
    text = await brain.basic_tip()
    if text:
        await post(m.bot, text, "bt")
    else:
        await m.answer("Hozircha maslahat tuzib bo'lmadi.")


LIMIT_TEXT = f"Bugungi limit tugadi ({config.ASSIST_DAILY_LIMIT} ta). Ertaga yana so'rang."
FAIL_LLM = "Hozir javob bera olmadim, keyinroq urinib ko'ring."


def replied_text(m: Message) -> str:
    """Text the command points at: a quoted fragment, else the replied message (text or caption)."""
    if m.quote and m.quote.text:
        return m.quote.text
    rp = m.reply_to_message
    return (rp.text or rp.caption or "") if rp else ""


async def can_use(m: Message, assistant: Assistant, brain: Brain) -> bool:
    if not m.from_user or assistant.allow(brain.store.hid(m.from_user.id)):
        return True
    await m.reply(LIMIT_TEXT)
    return False


async def answer_question(m: Message, question: str, assistant: Assistant, brain: Brain) -> None:
    if not question.strip():
        await m.reply("Savolingizni yozing: /savol matn")
        return
    if not await can_use(m, assistant, brain):
        return
    try:
        text = await assistant.answer(question, replied_text(m))
    except Exception as e:
        logging.warning("Question failed (%s)", type(e).__name__)
        text = ""
    sent = await m.reply(text or FAIL_LLM)
    brain.store.add_answer(sent.message_id)


@router.message(Command("savol"), in_group)
async def cmd_question(m: Message, command: CommandObject, assistant: Assistant, brain: Brain):
    await answer_question(m, command.args or "", assistant, brain)


@router.message(Command("tafsir"), in_group)
async def cmd_explain(m: Message, command: CommandObject, assistant: Assistant, brain: Brain):
    text = command.args or replied_text(m)
    if not text.strip():
        await m.reply("Xabarga javob tariqasida /tafsir yozing yoki: /tafsir matn")
        return
    if not await can_use(m, assistant, brain):
        return
    try:
        out = await assistant.explain(text)
    except Exception as e:
        logging.warning("Explain failed (%s)", type(e).__name__)
        out = ""
    await m.reply(out or FAIL_LLM)


@router.message(Command("ovoz"), in_group)
async def cmd_poll(m: Message, command: CommandObject, assistant: Assistant, brain: Brain):
    text = command.args or replied_text(m)
    if not text.strip():
        await m.reply("Xabarga javob tariqasida /ovoz yozing yoki: /ovoz matn")
        return
    if not await can_use(m, assistant, brain):
        return
    try:
        poll = await assistant.poll(text)
    except Exception as e:
        logging.warning("Poll failed (%s)", type(e).__name__)
        poll = None
    if not poll:
        await m.reply("Bu matndan so'rovnoma tuzib bo'lmadi.")
        return
    await m.answer_poll(question=poll[0], options=poll[1], is_anonymous=False)


@router.message(in_group, F.voice | F.video_note)
async def on_speech(m: Message, brain: Brain, assistant: Assistant):
    """Voice and video notes are transcribed and then handled like text."""
    media = m.voice or m.video_note
    if (not config.OPENAI_API_KEY or not m.from_user or m.from_user.is_bot
            or (media.duration or 0) > config.STT_MAX_SECONDS
            or not assistant.allow(brain.store.hid(m.from_user.id), kind="stt", limit=config.STT_DAILY_LIMIT)):
        return
    try:
        text = await transcribe(m.bot, media.file_id, "voice.ogg" if m.voice else "note.mp4")
    except Exception as e:
        logging.warning("Transcription failed (%s)", type(e).__name__)
        return
    logging.info("Transcribed %s: %d chars", "voice" if m.voice else "video note", len(text))
    if text:
        await process_text(m, text, brain, assistant)


@router.message(in_group, F.text, ~F.text.startswith("/"))
async def on_text(m: Message, brain: Brain, assistant: Assistant):
    if not m.from_user or m.from_user.is_bot:
        return
    await process_text(m, m.text, brain, assistant)


async def process_text(m: Message, text: str, brain: Brain, assistant: Assistant) -> None:
    me = await m.bot.me()
    mention = f"@{me.username}"
    # Replies count as questions only when they answer one of the bot's answers, not a tip or a poll.
    follow_up = m.reply_to_message and brain.store.is_answer(m.reply_to_message.message_id)
    if follow_up or mention.lower() in text.lower():
        spawn(answer_question(m, re.sub(re.escape(mention), "", text, flags=re.I).strip(), assistant, brain))
    for link in find_links(text):
        if assistant.allow(brain.store.hid(m.from_user.id), kind="media", limit=config.MEDIA_DAILY_LIMIT):
            spawn(handle_link(m, link))

    s = brain.store
    u = s.hid(m.from_user.id)
    rp = m.reply_to_message
    target = ""
    if rp and rp.from_user and not rp.from_user.is_bot and rp.from_user.id != m.from_user.id:
        target = s.hid(rp.from_user.id)
        s.touch_pair(u, target, sent_by=u)

    now = time.time()
    brain.add({"ts": now, "u": u, "r": target, "t": normalize(text)})
    if brain.context_due(now):
        spawn(update_and_post(m.bot, brain))
    nudge = await brain.check_conflict(now)
    if nudge:
        logging.info("Compromise nudge sent")
        await m.answer(nudge, reply_markup=kb("fb"))


async def update_and_post(bot: Bot, brain: Brain, force: bool = False) -> None:
    await post(bot, await brain.update_context(force=force), "cx")


@router.callback_query(F.data.regexp(r"^(fb|bt|cx|rc):[01]$"))
async def on_feedback(cb: CallbackQuery, brain: Brain):
    kind, val = cb.data.split(":")
    try:  # fails for a second press or a message too old to edit: then the vote is not counted
        await cb.message.edit_reply_markup(reply_markup=None)
        brain.store.inc(f"{kind}_{'ok' if val == '1' else 'off'}")
    except (TelegramBadRequest, AttributeError):
        pass
    await cb.answer("Rahmat!")


_seen_other: set[int] = set()


@router.message()
async def log_other(m: Message):
    """A message from another chat shows up here when GROUP_ID is wrong."""
    if m.chat.id != config.GROUP_ID and m.chat.id not in _seen_other:
        _seen_other.add(m.chat.id)
        logging.warning("Message from another chat: chat_id=%s (%s), GROUP_ID=%s; ignored.",
                        m.chat.id, m.chat.type, config.GROUP_ID)

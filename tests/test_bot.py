import sqlite3
import time

from types import SimpleNamespace as NS

import pytest

from groupbot import config, handlers
from groupbot.assist import Assistant
from groupbot.detect import clean_tag, heuristic_hit, label_messages, parse_json
from groupbot.storage import Store
from groupbot.tips import Brain


def msg(u, ts, t="salom", r=""):
    return {"ts": ts, "u": u, "r": r, "t": t}


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "state.db"), "salt")
    s.set_observation(0)
    return s


class FakeLLM:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    async def __call__(self, system, user, max_tokens):
        self.prompts.append(user)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


# ---------------------------------------------------------------- detect
def test_heuristic_flood_and_burst():
    flood = [msg("b", 0)] + [msg("a", i) for i in range(1, 6)]
    assert heuristic_hit(flood)
    calm = [msg("a" if i % 2 else "b", i * 100) for i in range(8)]
    assert not heuristic_hit(calm)
    burst = [msg("a" if i % 2 else "b", i) for i in range(8)]
    assert heuristic_hit(burst)


def test_labels_and_tags():
    text, inv = label_messages([msg("h1", 0, "hi"), msg("h2", 1, "ok", r="h1")])
    assert text == "U1: hi\nU2 (javob: U1): ok"
    assert inv == {"U1": "h1", "U2": "h2"}
    assert clean_tag("Futbol O‘yini kechqurun ertaga") == "futbol o'yini kechqurun"
    assert clean_tag("x") == ""
    assert parse_json('sure: {"a": 1}') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json("no json")


# ---------------------------------------------------------------- storage
def test_old_db_is_upgraded_without_data_loss(tmp_path):
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v REAL)")
    db.execute("INSERT INTO meta VALUES ('started_at', 123)")
    db.execute("CREATE TABLE pair (a TEXT, b TEXT, tension REAL DEFAULT 0, last_contact REAL, PRIMARY KEY (a, b))")
    db.execute("INSERT INTO pair (a, b, tension, last_contact) VALUES ('x', 'y', 0.5, 1)")
    db.commit()
    s = Store(path, "salt")
    assert s.get("started_at") == 123
    assert s.counts()["pairs"] == 1
    assert s.context() == "" and s.recent_themes("basic", 5) == []


def test_hid_matches_old_bot(store):
    import hashlib
    import hmac
    assert store.hid(42) == hmac.new(b"salt", b"42", hashlib.sha256).hexdigest()[:12]


def test_observation(store):
    store.set_observation(7)
    assert store.observing()
    store.set_observation(0)
    assert not store.observing()


# ---------------------------------------------------------------- context
async def test_context_waits_for_min_messages_and_posts_only_on_change(store):
    llm = FakeLLM(
        {"context": "group talks football", "changed": True, "topics": ["futbol"], "plans": ["sayohat"],
         "pairs": [["U1", "U2", "warm", "futbol"]], "message": "Futbolga birga boramizmi?"},
        {"context": "same", "changed": False, "message": "ignored"},
    )
    b = Brain(store, llm)
    for i in range(config.CONTEXT_MIN_MESSAGES - 1):
        b.add(msg("a" if i % 2 else "b", i))
    assert await b.update_context() is None and llm.prompts == []  # below minimum: no call

    b.add(msg("a", 99))
    assert await b.update_context() == "Futbolga birga boramizmi?"
    assert store.context() == "group talks football"
    assert store.tags("topic") == ["futbol"] and store.tags("plan") == ["sayohat"]
    assert b.buffer == []

    for i in range(config.CONTEXT_MIN_MESSAGES):
        b.add(msg("a", 200 + i))
    assert await b.update_context() is None  # context unchanged: no tip
    assert "group talks football" in llm.prompts[1] and "sayohat" in llm.prompts[1]


async def test_context_failure_keeps_buffer_and_delays_retry(store):
    b = Brain(store, FakeLLM(RuntimeError("down"), {"context": "c", "changed": False}))
    for i in range(config.CONTEXT_MIN_MESSAGES):
        b.add(msg("a", i))
    assert await b.update_context() is None
    assert len(b.buffer) == config.CONTEXT_MIN_MESSAGES and store.get("ctx_fail") == 1
    assert not b.context_due(time.time())  # waiting for the retry delay
    b.retry_at = 0
    await b.update_context()
    assert b.buffer == [] and store.get("ctx_ok") == 1


async def test_shutdown_flush_runs_on_small_buffer(store):
    b = Brain(store, FakeLLM({"context": "c", "changed": False}))
    b.add(msg("a", 1))
    assert await b.update_context(force=True) is None
    assert b.buffer == [] and store.context() == "c"


async def test_settled_plan_is_removed(store):
    store.add_topic("plan", "sayohat")
    b = Brain(store, FakeLLM({"context": "c", "changed": True, "settled_plans": ["sayohat"]}))
    b.add(msg("a", 1))
    await b.update_context(force=True)
    assert store.tags("plan") == []


async def test_pair_notes_hidden_during_observation(store):
    store.touch_pair("h1", "h2", tension_add=0.9)
    store.set_observation(7)
    llm = FakeLLM({"context": "c", "changed": False})
    b = Brain(store, llm)
    b.add(msg("a", 1))
    await b.update_context(force=True)
    assert "PAIR NOTES:\nnone" in llm.prompts[0]


# ---------------------------------------------------------------- compromise
async def test_compromise_needs_two_confirmations_and_respects_observation(store):
    esc = {"escalation": 2, "pairs": [["U1", "U2"]], "nudge": "Ikkala fikr ham to'g'ri, o'rtada kelishaylik."}
    b = Brain(store, FakeLLM(esc, esc))
    for i in range(6):
        b.add(msg("a", i))
    b.add(msg("b", 6))
    assert await b.check_conflict(10_000) is None  # first confirmation
    b.last_llm = 0
    assert await b.check_conflict(10_100) == esc["nudge"]
    assert store.get("last_iv") == 10_100

    store.set_observation(7)
    b2 = Brain(store, FakeLLM(esc, esc))
    b2.window = b.window
    store.put("last_iv", 0)
    assert await b2.check_conflict(20_000) is None
    b2.last_llm = 0
    assert await b2.check_conflict(20_100) is None  # observing: record only
    assert store.counts()["pairs"] == 1  # tension still recorded


# ---------------------------------------------------------------- basic
async def test_basic_tip_passes_recent_themes(store):
    store.log_tip("basic", "listening")
    llm = FakeLLM({"theme": "keeping promises", "message": "Va'dalarimizga sodiq bo'laylik."})
    b = Brain(store, llm)
    assert await b.basic_tip() == "Va'dalarimizga sodiq bo'laylik."
    assert "listening" in llm.prompts[0]
    assert store.recent_themes("basic", 5) == ["keeping promises", "listening"]


# ---------------------------------------------------------------- on-demand commands

def test_daily_limit_per_user_and_reset_next_day(store):
    a = Assistant(store, FakeLLM())
    day1 = 1_765_000_000  # fixed timestamp
    assert all(a.allow("u1", day1) for _ in range(config.ASSIST_DAILY_LIMIT))
    assert not a.allow("u1", day1)
    assert a.allow("u2", day1)  # other people unaffected
    assert a.allow("u1", day1 + config.DAY)  # next day resets


def test_limits_and_answers_survive_restart(tmp_path):
    path = str(tmp_path / "s.db")
    now = 1_765_000_000
    a = Assistant(Store(path, "salt"), FakeLLM())
    assert all(a.allow("u", now, kind="media", limit=2) for _ in range(2))
    a.store.add_answer(77)
    s2 = Store(path, "salt")  # restart
    assert not Assistant(s2, FakeLLM()).allow("u", now, kind="media", limit=2)
    assert s2.is_answer(77) and not s2.is_answer(78)


async def test_poll_is_cleaned_to_telegram_limits(store):
    opts = ["Shanba", "shanba", "Yakshanba"] + [f"v{i}" for i in range(20)]
    a = Assistant(store, FakeLLM({"question": "Qachon uchrashamiz?", "options": opts}, {"question": "Q", "options": ["one"]}))
    q, options = await a.poll("shanba yoki yakshanba?")
    assert q == "Qachon uchrashamiz?"
    assert options[:2] == ["Shanba", "Yakshanba"] and len(options) == config.POLL_MAX_OPTIONS
    assert await a.poll("x") is None  # fewer than 2 options: no poll


async def test_answer_includes_replied_message(store):
    llm = FakeLLM({"answer": "Javob"})
    a = Assistant(store, llm)
    assert await a.answer("bu nima?", "asl xabar") == "Javob"
    assert "asl xabar" in llm.prompts[0] and "bu nima?" in llm.prompts[0]


def test_every_group_facing_prompt_has_the_style():
    from groupbot import llm
    for p in (llm.ESC_SYSTEM, llm.CONTEXT_SYSTEM, llm.BASIC_SYSTEM, llm.SAVOL_SYSTEM, llm.TAFSIR_SYSTEM, llm.OVOZ_SYSTEM):
        assert p.endswith(llm.STYLE)


# ---------------------------------------------------------------- audit fixes
def test_reply_text_skips_thinking_and_refusals():
    from anthropic.types import Message, TextBlock, ThinkingBlock, Usage
    from groupbot.llm import reply_text

    def msg(content, stop="end_turn"):
        return Message(id="m", type="message", role="assistant", model="x", content=content,
                       stop_reason=stop, usage=Usage(input_tokens=1, output_tokens=1))
    thinking = ThinkingBlock(type="thinking", thinking="", signature="s")
    assert parse_json(reply_text(msg([thinking, TextBlock(type="text", text='{"answer": "ok"}')]))) == {"answer": "ok"}
    with pytest.raises(RuntimeError):
        reply_text(msg([], stop="refusal"))
    with pytest.raises(ValueError):  # truncated before any text: a clear error, not AttributeError
        parse_json(reply_text(msg([thinking], stop="max_tokens")))


async def test_x_media_only_from_twitter_hosts():
    from pathlib import Path
    from groupbot.media import fetch_to

    class NoNetwork:
        def get(self, *a, **k):
            raise AssertionError("must not request this URL")
    for url in ("http://pbs.twimg.com/a.jpg", "https://127.0.0.1/x", "https://evil.example/pbs.twimg.com"):
        assert await fetch_to(NoNetwork(), url, Path("unused")) == 0


def test_media_and_llm_limits_are_separate(store):
    a = Assistant(store, FakeLLM())
    now = 1_765_000_000
    assert all(a.allow("u", now, kind="media", limit=2) for _ in range(2))
    assert not a.allow("u", now, kind="media", limit=2)
    assert a.allow("u", now)  # LLM uses are counted separately


async def test_background_task_errors_are_logged(caplog):
    import asyncio
    from groupbot.handlers import spawn

    async def boom():
        raise ValueError("x")
    spawn(boom())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert "Background task failed (ValueError)" in caplog.text


async def test_media_is_sent_from_disk_and_temp_dir_removed(monkeypatch):
    from aiogram.types import FSInputFile
    from groupbot import media
    seen = {}

    async def fake_x(user, tid, outdir):
        p = media.Path(outdir) / "x_0.jpg"
        p.write_bytes(b"jpg")
        seen["dir"] = media.Path(outdir)
        return [("photo", p)]

    class Bot:
        async def send_chat_action(self, *a): pass

    class Msg:
        chat = type("C", (), {"id": 1})
        bot = Bot()
        async def reply_photo(self, f):
            seen["file"] = f
            assert f.path.read_bytes() == b"jpg"  # still on disk while sending
    monkeypatch.setattr(media, "get_x_media", fake_x)
    await media.handle_link(Msg(), ("x", "u", "1"))
    assert isinstance(seen["file"], FSInputFile)
    assert not seen["dir"].exists()


async def test_failed_daily_tip_is_retried_once():
    from groupbot import main

    class FakeBrain:
        def __init__(self, *tips):
            self.tips = list(tips)
        async def basic_tip(self):
            return self.tips.pop(0)

    class Sched:
        jobs = []
        def add_job(self, fn, trigger, run_date, args):
            self.jobs.append(args)

    class Bot:
        sent = []
        async def send_message(self, chat, text, reply_markup=None):
            self.sent.append(text)

    sched, bot = Sched(), Bot()
    await main.basic(bot, FakeBrain(None), sched)
    assert len(sched.jobs) == 1 and bot.sent == []
    await main.basic(*sched.jobs[0][:1], FakeBrain(None), sched, retry=False)  # second failure: no more retries
    assert len(sched.jobs) == 1
    await main.basic(bot, FakeBrain("Maslahat"), sched)
    assert bot.sent == ["Maslahat"]


# ---------------------------------------------------------------- handlers

def user(uid, is_bot=False):
    return NS(id=uid, is_bot=is_bot)


class FakeTgBot:
    async def me(self):
        return NS(username="Chayxanachi_bot")


def tg_msg(text, uid=1, reply_to=None, quote=None):
    async def answer(*a, **k):
        pass
    return NS(text=text, from_user=user(uid), reply_to_message=reply_to, quote=quote,
              bot=FakeTgBot(), answer=answer)


@pytest.fixture
def spawned(monkeypatch):
    calls = []

    def fake_spawn(coro):
        calls.append((coro.cr_code.co_name, coro.cr_frame.f_locals))
        coro.close()
    monkeypatch.setattr(handlers, "spawn", fake_spawn)
    return calls


async def run_on_text(m, store):
    brain = Brain(store, FakeLLM())
    await handlers.on_text(m, brain, Assistant(store, FakeLLM()))
    return brain


async def test_mention_is_a_question_without_the_mention(store, spawned):
    await run_on_text(tg_msg("@chayxanachi_bot qalaysiz?"), store)
    assert [(name, local["question"]) for name, local in spawned] == [("answer_question", "qalaysiz?")]


async def test_reply_to_bot_answer_is_a_follow_up_but_reply_to_a_person_is_not(store, spawned):
    store.add_answer(10)
    await run_on_text(tg_msg("va keyin?", reply_to=NS(message_id=10, from_user=user(99, is_bot=True))), store)
    assert [n for n, _ in spawned] == ["answer_question"]
    spawned.clear()
    await run_on_text(tg_msg("ha", uid=1, reply_to=NS(message_id=11, from_user=user(2))), store)
    assert spawned == [] and store.counts()["pairs"] == 1


async def test_links_respect_the_media_limit(store, spawned, monkeypatch):
    monkeypatch.setattr(config, "MEDIA_DAILY_LIMIT", 1)
    for _ in range(2):
        await run_on_text(tg_msg("https://x.com/a/status/1"), store)
    assert [n for n, _ in spawned] == ["handle_link"]


def test_replied_text_prefers_the_quote():
    assert handlers.replied_text(NS(quote=NS(text="part"), reply_to_message=NS(text="all"))) == "part"
    assert handlers.replied_text(NS(quote=None, reply_to_message=NS(text=None, caption="cap"))) == "cap"
    assert handlers.replied_text(NS(quote=None, reply_to_message=None)) == ""


async def test_feedback_counts_one_vote_per_message(store):
    from aiogram.exceptions import TelegramBadRequest
    pressed = []

    async def edit(reply_markup=None):
        if pressed:
            raise TelegramBadRequest(method=None, message="not modified")
        pressed.append(1)

    async def cb_answer(text):
        pass
    cb = NS(data="bt:1", message=NS(edit_reply_markup=edit), answer=cb_answer)
    brain = Brain(store, FakeLLM())
    await handlers.on_feedback(cb, brain)
    await handlers.on_feedback(cb, brain)
    assert store.get("bt_ok") == 1


async def test_voice_is_transcribed_and_handled_like_text(store, spawned, monkeypatch):
    calls = []

    async def fake_transcribe(bot, file_id, filename):
        calls.append(filename)
        return "Ertaga futbolga boramizmi?"
    monkeypatch.setattr(handlers, "transcribe", fake_transcribe)
    monkeypatch.setattr(config, "OPENAI_API_KEY", "k")
    m = tg_msg(None)
    m.voice, m.video_note = NS(file_id="f", duration=5), None
    brain = Brain(store, FakeLLM())
    await handlers.on_speech(m, brain, Assistant(store, FakeLLM()))
    assert calls == ["voice.ogg"] and brain.buffer[0]["t"] == "ertaga futbolga boramizmi?"

    m.voice = NS(file_id="f", duration=config.STT_MAX_SECONDS + 1)  # too long: skipped
    await handlers.on_speech(m, brain, Assistant(store, FakeLLM()))
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")  # no key: voice ignored as before
    m.voice = NS(file_id="f", duration=5)
    await handlers.on_speech(m, brain, Assistant(store, FakeLLM()))
    assert calls == ["voice.ogg"]

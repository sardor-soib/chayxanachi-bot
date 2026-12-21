"""The three tip types: basic (daily, no chat data), context (rolling memory), compromise (conflict)."""
import asyncio
import logging
import random
import time
from collections import deque
from typing import Awaitable, Callable

from . import config, llm
from .detect import clean_tag, heuristic_hit, label_messages
from .storage import Store

Ask = Callable[[str, str, int], Awaitable[dict]]

FALLBACK_NUDGES = [
    "Bir nafas olaylik.",
    "Sekinroq, do'stlar.",
    "Qisqa pauza qilamizmi?",
    "Keling, biroz sekinlashaylik.",
    "Bir oz tinchlanib olaylik.",
    "Bir-birimizga quloq solaylik.",
    "Bir-bir yozaylik, hamma eshitsin.",
    "Har kim gapini tugatib olsin, keyin javob beramiz.",
    "Xabarlar ko'payib ketdi, jamlab yozsak-chi?",
    "Choy ichib, keyin davom etamizmi?",
    "Jonli uchrashib gaplashsak, osonroq bo'ladi.",
    "Mavzu qizib ketdi, birozdan keyin davom etamiz.",
    "Biz do'stmiz-ku, sekinroq.",
    "Mayli, bir daqiqa to'xtab turaylik.",
]

MOOD_TENSION = {"tense": 0.1, "cold": 0.08, "warm": -0.1}


class Brain:
    def __init__(self, store: Store, ask: Ask = llm.ask):
        self.store = store
        self.ask = ask
        self.window: deque = deque(maxlen=config.WINDOW_SIZE)  # RAM only: conflict detection
        self.buffer: list[dict] = []  # RAM only: messages not yet folded into the context
        self.lock = asyncio.Lock()
        self.retry_at = 0.0
        self.streak = 0
        self.last_llm = 0.0
        self.pending_nudge = ""

    def add(self, item: dict) -> None:
        self.window.append(item)
        self.buffer.append(item)
        del self.buffer[:-config.BUFFER_MAX]

    def context_due(self, now: float) -> bool:
        return len(self.buffer) >= config.CONTEXT_MIN_MESSAGES and now >= self.retry_at

    # ---------------------------------------------------------------- context
    async def update_context(self, force: bool = False) -> str | None:
        """Fold buffered messages into the rolling context. Returns a tip to post, or None.

        force=True (shutdown) runs on any non-empty buffer and ignores the retry delay.
        """
        async with self.lock:
            now = time.time()
            if not self.buffer or (not force and not self.context_due(now)):
                return None
            batch, self.buffer = self.buffer, []
            text, inv = label_messages(batch)
            observing = self.store.observing()
            notes = [] if observing else self.store.pair_notes()
            known = self.store.tags("plan")
            prompt = (
                f"PREVIOUS CONTEXT:\n{self.store.context() or '(empty)'}\n\n"
                f"KNOWN PLANS: {', '.join(known) or 'none'}\n"
                f"PAIR NOTES:\n{chr(10).join(notes) or 'none'}\n\n"
                f"NEW MESSAGES:\n{text}"
            )
            try:
                data = await self.ask(llm.CONTEXT_SYSTEM, prompt, config.MAX_TOKENS_CONTEXT)
            except Exception as e:
                self.buffer = (batch + self.buffer)[-config.BUFFER_MAX:]  # keep messages for the retry
                self.retry_at = now + config.RETRY_MINUTES * 60
                self.store.inc("ctx_fail")
                logging.warning("Context update failed (%s), retry in %d min", type(e).__name__, config.RETRY_MINUTES)
                return None

            self._apply(data, inv)
            self.store.inc("ctx_ok")
            self.store.put("last_ctx", now)
            changed = bool(data.get("changed"))
            msg = str(data.get("message") or "").strip()
            logging.info("Context: messages=%d, changed=%s, tip=%s", len(batch), changed, bool(msg))
            if not (changed and msg):
                return None
            self.store.inc("ctx_tips")
            return msg

    def _apply(self, data: dict, inv: dict[str, str]) -> None:
        if summary := str(data.get("context") or "").strip():
            self.store.set_context(summary)
        for t in list(data.get("topics") or [])[:5]:
            if tag := clean_tag(t):
                self.store.add_topic("topic", tag)
        for p in list(data.get("plans") or [])[:3]:
            if tag := clean_tag(p):
                self.store.add_topic("plan", tag)
        for p in list(data.get("settled_plans") or []):
            if tag := clean_tag(p):
                self.store.drop_topic("plan", tag)
        for item in list(data.get("pairs") or [])[:6]:
            try:
                l1, l2, mood, tag = item
            except (ValueError, TypeError):
                continue
            if l1 not in inv or l2 not in inv or l1 == l2 or mood not in MOOD_TENSION:
                continue
            x, y = inv[l1], inv[l2]
            self.store.touch_pair(x, y, tension_add=MOOD_TENSION[mood], contact=mood == "warm")
            if tag := clean_tag(tag):
                self.store.add_pair_topic(x, y, tag)

    # ---------------------------------------------------------------- compromise
    def needed_level(self) -> int:
        strict = self.store.get("fb_off") - self.store.get("fb_ok") >= config.FEEDBACK_STRICT_DIFF
        return config.ESCALATION_MIN + 1 if strict else config.ESCALATION_MIN

    async def check_conflict(self, now: float) -> str | None:
        """Called after each message. Returns a compromise nudge to post, or None."""
        if now - self.store.get("last_iv") < config.NUDGE_PAUSE:
            return None
        if not heuristic_hit(self.window):
            self.streak = 0
            return None
        if now - self.last_llm < config.LLM_MIN_GAP:
            return None
        self.last_llm = now
        text, inv = label_messages(self.window)
        try:
            data = await self.ask(llm.ESC_SYSTEM, text, config.MAX_TOKENS_ESCALATION)
            level = int(data.get("escalation", 0))
        except Exception as e:
            logging.warning("Escalation check failed (%s)", type(e).__name__)
            return None
        logging.info("Escalation: level=%d", level)
        if level < self.needed_level():
            self.streak = 0
            return None
        for pair in list(data.get("pairs") or []):
            if len(pair) == 2 and pair[0] in inv and pair[1] in inv and pair[0] != pair[1]:
                self.store.touch_pair(inv[pair[0]], inv[pair[1]], tension_add=0.1 * level, contact=False)
        if self.store.observing():
            return None  # relationship study: record, never post
        self.streak += 1
        if nudge := str(data.get("nudge") or "").strip():
            self.pending_nudge = nudge
        if self.streak < config.CONFIRMATIONS:
            return None
        text = self.pending_nudge or random.choice(FALLBACK_NUDGES)
        self.streak, self.pending_nudge = 0, ""
        self.store.put("last_iv", now)
        return text

    # ---------------------------------------------------------------- basic
    async def basic_tip(self) -> str | None:
        recent = self.store.recent_themes("basic", config.BASIC_NO_REPEAT)
        try:
            data = await self.ask(llm.BASIC_SYSTEM, f"Recent themes: {', '.join(recent) or 'none'}",
                                  config.MAX_TOKENS_BASIC)
        except Exception as e:
            logging.warning("Basic tip failed (%s)", type(e).__name__)
            return None
        msg = str(data.get("message") or "").strip()
        if not msg:
            return None
        self.store.log_tip("basic", str(data.get("theme") or "").strip()[:40])
        self.store.inc("basic_tips")
        return msg

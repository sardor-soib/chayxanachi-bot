"""On-demand LLM commands: /savol (and mentions), /tafsir, /ovoz. Per-user daily limit."""
import time
from datetime import datetime
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from . import config, llm

Ask = Callable[[str, str, int], Awaitable[dict]]


class Assistant:
    def __init__(self, ask: Ask = llm.ask):
        self.ask = ask
        # shortcut: counts live in RAM and reset on restart; persist them if people abuse restarts.
        self.used: dict[tuple[str, str, str], int] = {}

    def allow(self, user: str, now: float | None = None, kind: str = "llm",
              limit: int = config.ASSIST_DAILY_LIMIT) -> bool:
        """Count one use of `kind` for this user today; False once the daily limit is reached."""
        day = datetime.fromtimestamp(now or time.time(), ZoneInfo(config.TIMEZONE)).date().isoformat()
        self.used = {k: v for k, v in self.used.items() if k[1] == day}
        key = (user, day, kind)
        if self.used.get(key, 0) >= limit:
            return False
        self.used[key] = self.used.get(key, 0) + 1
        return True

    async def answer(self, question: str, context: str = "") -> str:
        prompt = f"REPLIED MESSAGE:\n{context}\n\nQUESTION:\n{question}" if context else question
        data = await self.ask(llm.SAVOL_SYSTEM, prompt[:4000], config.MAX_TOKENS_ASSIST)
        return str(data.get("answer") or "").strip()

    async def explain(self, text: str) -> str:
        data = await self.ask(llm.TAFSIR_SYSTEM, text[:4000], config.MAX_TOKENS_ASSIST)
        return str(data.get("answer") or "").strip()

    async def poll(self, text: str) -> tuple[str, list[str]] | None:
        """Returns (question, options) within Telegram limits, or None if no usable poll."""
        data = await self.ask(llm.OVOZ_SYSTEM, text[:4000], config.MAX_TOKENS_ASSIST)
        question = str(data.get("question") or "").strip()[:300]
        options, seen = [], set()
        for o in data.get("options") or []:
            o = str(o).strip()[:100]
            if o and o.lower() not in seen:
                seen.add(o.lower())
                options.append(o)
        options = options[:config.POLL_MAX_OPTIONS]
        return (question, options) if question and len(options) >= 2 else None

"""Speech-to-text for voice messages and video notes (OpenAI transcription API).

The Telegram Bot API has no transcription method and Claude takes no audio, so this is a separate provider.
Audio is downloaded into RAM (voice and video notes are small), sent once and dropped; nothing touches disk.
"""
import aiohttp
from aiogram import Bot

from . import config

URL = "https://api.openai.com/v1/audio/transcriptions"


async def transcribe(bot: Bot, file_id: str, filename: str) -> str:
    """The spoken text, or '' when nothing usable came back. Raises on network or API errors."""
    audio = await bot.download(file_id)
    form = aiohttp.FormData()
    form.add_field("file", audio, filename=filename)
    form.add_field("model", config.STT_MODEL)
    form.add_field("language", config.STT_LANGUAGE)
    form.add_field("prompt", config.STT_PROMPT)
    form.add_field("response_format", "json")
    headers = {"Authorization": f"Bearer {config.OPENAI_API_KEY}"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s:
        async with s.post(URL, data=form, headers=headers) as r:
            if r.status != 200:
                raise RuntimeError(f"STT HTTP {r.status}")
            return str((await r.json()).get("text") or "").strip()

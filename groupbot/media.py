"""Instagram / X media download. Nothing is stored: temp files are deleted after sending.
Files stay on disk and are streamed to Telegram, so a 50 MB video never sits in RAM.

X goes through api.fxtwitter.com (third party); Instagram through yt-dlp with gallery-dl as fallback.
"""
import asyncio
import logging
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, InputMediaPhoto, InputMediaVideo, Message

from . import config

X_RE = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(\w+)/status/(\d+)", re.I)
IG_RE = re.compile(r"https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?(?:p|reel|reels|tv)/[\w-]+\S*", re.I)
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}
FAIL_TEXT = "Bu havoladan yuklab bo'lmadi. Akkaunt yopiq yoki havola eskirgan bo'lishi mumkin."
dl_sem = asyncio.Semaphore(2)


def find_links(text: str) -> list[tuple]:
    links: list[tuple] = [("x", m.group(1), m.group(2)) for m in X_RE.finditer(text)]
    links += [("ig", m.group(0).rstrip(").,")) for m in IG_RE.finditer(text)]
    return links[:2]


X_MEDIA_HOSTS = {"pbs.twimg.com", "video.twimg.com"}


async def fetch_to(session: aiohttp.ClientSession, url: str, dest: Path) -> int:
    """Stream url into dest; returns its size, or 0 if refused or too large."""
    # URLs come from a third party (fxtwitter): fetch only Twitter's media hosts, never follow redirects.
    u = urlsplit(url)
    if u.scheme != "https" or u.hostname not in X_MEDIA_HOSTS:
        return 0
    async with session.get(url, allow_redirects=False) as r:
        if r.status != 200 or (r.content_length and r.content_length > config.MAX_BYTES):
            return 0
        size = 0
        with dest.open("wb") as f:
            async for chunk in r.content.iter_chunked(1 << 16):
                size += len(chunk)
                if size > config.MAX_BYTES:
                    return 0
                f.write(chunk)
        return size


async def get_x_media(user: str, tid: str, outdir: str) -> list | None:
    """None = error; [] = the post has no media. Items are (kind, path)."""
    out: list = []
    total = 0
    try:
        timeout = aiohttp.ClientTimeout(total=90)
        async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "Mozilla/5.0"}) as s:
            async with s.get(f"https://api.fxtwitter.com/{user}/status/{tid}") as r:
                if r.status != 200:
                    return None
                data = await r.json()
            media = (data.get("tweet") or {}).get("media") or {}
            items = [("photo", p.get("url")) for p in media.get("photos") or []]
            items += [("video", v.get("url")) for v in media.get("videos") or []]
            for kind, url in items[:10]:
                if not url or total > config.TOTAL_CAP:
                    continue
                dest = Path(outdir) / f"x_{len(out)}.{'mp4' if kind == 'video' else 'jpg'}"
                if size := await fetch_to(s, url, dest):
                    total += size
                    out.append((kind, dest))
    except Exception as e:  # type only: the traceback can contain the link
        logging.warning("X media error (%s)", type(e).__name__)
        return None
    return out


class _SilentLogger:
    """Keep yt-dlp output (it may contain the link) out of the journal."""

    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def _ytdlp_sync(url: str, outdir: str) -> None:
    import yt_dlp

    opts = {
        "outtmpl": f"{outdir}/%(id)s.%(ext)s",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "format": "bv*[height<=720]+ba/b[height<=720]/b",
        "merge_output_format": "mp4",
        "max_filesize": config.MAX_BYTES,
        "socket_timeout": 30,
        "logger": _SilentLogger(),
    }
    if config.IG_COOKIES:
        opts["cookiefile"] = config.IG_COOKIES
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Exception as e:  # log the type only, so the link never reaches the journal
        logging.info("yt-dlp failed: %s", type(e).__name__)


async def _gallery_dl(url: str, outdir: str) -> None:
    """Fallback for photo posts, if gallery-dl is installed."""
    cmd = ["gallery-dl", "-q", "-D", outdir]
    if config.IG_COOKIES:
        cmd += ["--cookies", config.IG_COOKIES]
    cmd.append(url)
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.wait_for(proc.wait(), 90)
        except asyncio.TimeoutError:
            proc.kill()
    except FileNotFoundError:
        logging.info("gallery-dl not installed, photo fallback skipped")


async def get_ig_media(url: str, tmp: str) -> list:
    """Items are (kind, path) inside tmp."""
    await asyncio.to_thread(_ytdlp_sync, url, tmp)
    files = [f for f in sorted(Path(tmp).iterdir()) if f.suffix.lower() in VIDEO_EXT | PHOTO_EXT]
    if not files:
        await _gallery_dl(url, tmp)
        files = [f for f in sorted(Path(tmp).iterdir()) if f.suffix.lower() in VIDEO_EXT | PHOTO_EXT]
    out: list = []
    total = 0
    for f in files[:10]:
        size = f.stat().st_size
        if size > config.MAX_BYTES or total + size > config.TOTAL_CAP:
            continue
        total += size
        kind = "video" if f.suffix.lower() in VIDEO_EXT else "photo"
        out.append((kind, f))
    return out


async def send_media(m: Message, items: list) -> None:
    if len(items) == 1:
        kind, path = items[0]
        try:
            if kind == "video":
                await m.reply_video(FSInputFile(path), supports_streaming=True)
            else:
                await m.reply_photo(FSInputFile(path))
        except TelegramBadRequest:  # e.g. photo too large: send as a file
            await m.reply_document(FSInputFile(path))
        return
    group = [
        (InputMediaVideo if k == "video" else InputMediaPhoto)(media=FSInputFile(p))
        for k, p in items
    ]
    try:
        await m.reply_media_group(group)
    except TelegramBadRequest:
        for _, p in items:
            await m.reply_document(FSInputFile(p))


async def handle_link(m: Message, link: tuple) -> None:
    async with dl_sem:
        tmp = tempfile.TemporaryDirectory()
        try:
            await m.bot.send_chat_action(m.chat.id, "upload_video")
            if link[0] == "x":
                items = await get_x_media(link[1], link[2], tmp.name)
                if items == []:
                    return  # text-only post: stay silent
            else:
                items = await get_ig_media(link[1], tmp.name)
            if not items:
                logging.info("Download (%s): no result", link[0])
                await m.reply(FAIL_TEXT)
                return
            await send_media(m, items)
            logging.info("Download (%s): sent %d file(s)", link[0], len(items))
        except Exception as e:  # type only: the traceback can contain the link
            logging.warning("Download error (%s: %s)", link[0], type(e).__name__)
            try:
                await m.reply(FAIL_TEXT)
            except Exception:
                pass
        finally:
            tmp.cleanup()

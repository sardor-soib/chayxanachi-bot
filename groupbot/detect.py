"""Pure helpers: text normalisation, anonymous labelling, flow heuristic, JSON parsing."""
import json
import re

from . import config

APOS = re.compile(r"[ʻʼ‘’`´]")


def normalize(text: str) -> str:
    return APOS.sub("'", text).lower().strip()


def clean_tag(s) -> str:
    """1-3 Latin words, 2-30 chars; anything else becomes ''."""
    s = re.sub(r"[^a-z0-9' ]", "", normalize(str(s)))
    s = " ".join(s.split()[:3])
    return s if 2 <= len(s) <= 30 else ""


def parse_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("no JSON object in LLM reply")
    return json.loads(match.group())


def label_messages(msgs) -> tuple[str, dict[str, str]]:
    """Render messages with U1, U2... instead of people. Returns (text, label -> user hash)."""
    labels: dict[str, str] = {}

    def lab(u: str) -> str:
        return labels.setdefault(u, f"U{len(labels) + 1}")

    lines = []
    for x in msgs:
        who = lab(x["u"])
        to = f" (javob: {lab(x['r'])})" if x.get("r") else ""
        lines.append(f"{who}{to}: {x['t'][:300]}")
    return "\n".join(lines), {v: k for k, v in labels.items()}


def heuristic_hit(window) -> bool:
    """Message flow only, no word lists: a flood by one person or a fast burst from several."""
    if len(window) < 6:
        return False
    now = window[-1]["ts"]
    recent = [x for x in window if now - x["ts"] <= config.BURST_SECONDS]
    run = best = 1
    for p, q in zip(recent, recent[1:]):
        run = run + 1 if p["u"] == q["u"] else 1
        best = max(best, run)
    burst = len(recent) >= config.BURST_COUNT and len({x["u"] for x in recent}) >= 2
    return best >= config.FLOOD_RUN or burst

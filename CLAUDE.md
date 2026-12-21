# Çayxanaçi — Telegram companion bot for a group of friends

## Language rules (owner's decision)
- **Everything Claude writes is in English**: replies, code comments, docstrings, log messages added by Claude, commit messages, PR descriptions, docs — even when the owner writes in Russian or another language.
- **Exception: bot-facing texts stay in Uzbek (Latin script)** — anything the bot sends to the group (tips, nudges, `/about`, admin command replies, command menu, button labels). LLM system prompts may be English or Uzbek, but must ask for Uzbek output.

## Goal
A companion bot for one Telegram group of friends that improves relationships in the group and between individual pairs:
- notices conflict escalation and, rarely and neutrally, nudges;
- posts tips: a daily universal tip, a context tip grounded in the group's real topics and plans (not generic "let's go fishing") when they change, and a neutral compromise when tension rises;
- stays objective: never judges who is right, never names people.

Conflicts in this group look like ignoring and message floods, not swearing. There is no list of harsh words in the code, and there must not be one.

## Principles (owner's decisions — do not change without asking)
- Text, Uzbek Latin. Voice messages and video notes are transcribed (OpenAI speech-to-text, only when `OPENAI_API_KEY` is set) and then handled like text; the audio is never stored. Videos are ignored. (Owner's decision 2026-12-21.)
- Minimal storage. Message texts never touch disk: the 20-message window and the context buffer (max 80) live in RAM only. On disk: tags, pair scores, counters and a short anonymised context summary.
- No DMs to the bot, no public `/status`: the overall picture is for the bot only.
- In the group the bot never names people or pairs. For the LLM, people are labelled U1, U2, …
- Observation period (default 7 days, `/kuzatuv N`): relationship study only. Pair states are recorded, compromise nudges are not posted. Basic and context tips are not gated.
- Compromise nudges at most once per 30 minutes. Basic tip once a day; context tips only when the context changed.
- Never read or print `.env` (bot token, API key, SALT).

## Stack and environment
- Python (3.14 on the server), aiogram 3, SQLite (`state.db`), APScheduler 3.x, anthropic (`AsyncAnthropic`, default model `claude-haiku-5-5`), aiohttp, yt-dlp, gallery-dl, ffmpeg.
- Server: Hetzner VPS, Ubuntu, 1 GB RAM — keep memory use low. Code in `/opt/groupbot`, venv `/opt/groupbot/venv`, systemd service `groupbot` (runs as root), logs via `journalctl -u groupbot`.
- Bot `@Chayxanachi_bot`, works only in `GROUP_ID` (filter `F.chat.id == GROUP_ID`). Group Privacy is disabled in @BotFather.
- `.env`: `BOT_TOKEN`, `ANTHROPIC_API_KEY`, `GROUP_ID`, `SALT`; optional `OPENAI_API_KEY` (voice and video notes), `STT_MODEL`, `OBSERVE_DAYS`, `IG_COOKIES`, `MODEL`, `DB_PATH`.
- Claude has no access to the server. Server commands are given to the owner to run.

## How the bot works (see docs/design.md)
Code is the `groupbot/` package; `bot.py` is only the entry point, so the systemd unit is unchanged.

| Module | Role |
|---|---|
| `config.py` | Every constant and default; secrets from `.env`. Change values here, nowhere else. |
| `storage.py` | SQLite `state.db`: `meta`, `pair`, `topic`, `pair_topic` (old) + `tip_log`, `context`, `usage` (daily limits), `answer` (bot answer ids) (new). Opens old databases without losing data. |
| `detect.py` | Pure helpers: normalisation, U1/U2 labelling, flow heuristic, JSON parsing. |
| `llm.py` | Stateless Anthropic call + all system prompts. `STYLE` (writing style: calm choyxona friend, always "siz", short and plain, no AI-isms) is appended to every prompt that writes to the group; change the bot's tone there. |
| `tips.py` | `Brain`: RAM buffer and window, the three tip types. |
| `assist.py` | `/savol`, mentions, `/tafsir`, `/ovoz`, per-user daily limit. |
| `media.py` | Instagram / X download, streamed from a temp folder. |
| `stt.py` | Speech-to-text for voice messages and video notes (OpenAI transcription API, Uzbek). |
| `handlers.py` | aiogram handlers and admin commands. |
| `main.py` | Startup, scheduler, buffer flush on shutdown. |

Three tip types:
- **Basic** — daily at 18:00 Asia/Tashkent, no chat data, LLM-written, avoids the last 30 themes (`tip_log`). Not gated by observation.
- **Context** — every 20 messages the LLM gets the stored context summary (memory, ≤1500 chars, anonymised) + the new messages, returns the updated summary, topics/plans/settled plans/pair states and a tip; the tip is posted only if the context changed. Failure keeps the buffer and retries after 10 min. Not gated by observation (pair notes are withheld while observing).
- **Compromise** — flow heuristic (≥5 in a row, or ≥8 in 180 s from ≥2 people) → LLM escalation 0–3; at ≥2 (≥3 if O'rinsiz outnumbers Foydali), confirmed twice, posts a neutral middle-ground nudge; ≥30 min between nudges. Observation period: records pair tension, posts nothing.

Observation (relationship study only) defaults to 7 days; admins set it with `/kuzatuv N` (0 = off) and post a basic tip now with `/tavsiya`.

On-demand commands for everyone (module `assist.py`, 10 LLM uses, 20 media links and 30 transcriptions per person per day, stored in `state.db`):
- `/savol <text>`, a mention of `@Chayxanachi_bot`, or a reply to one of the bot's answers (not to tips or polls): the LLM answers; a replied message is passed as context.
- `/tafsir`: explains the quoted fragment, the replied message, or `/tafsir <text>`.
- `/ovoz`: turns the replied message (or `/ovoz <text>`) into a non-anonymous Telegram poll (2–10 options).
- `/about`.

Restarts: messages sent while the bot is down (≤24 h) arrive as pending updates; on SIGTERM the RAM buffer is folded into the context before exit. Only a hard crash loses up to 19 messages.

## Previous problem (solved by the redesign)
The old `bot.py` only called the LLM digest after 30 messages, or at 18:00 with ≥8 buffered messages, and lost the buffer on every restart. At ~13 messages a week the LLM was never called, so `topic` stayed empty and no recommendation was sent.

## Debug checklist (owner runs on the server)
1. Write 20+ messages in the group, then check the logs: `journalctl -u groupbot --since "10 minutes ago" --no-pager | grep -E "Context|Escalation|Basic|Question|Explain|Poll"`. Expect `Context: messages=20, changed=...`.
2. `/tavsiya` (admin) must post a basic tip within seconds; `/savol salom` must get an answer.
3. `... failed (<Error>)`: `AuthenticationError` (key), `NotFoundError` (model name), `BadRequestError` (often credit balance), `APIConnectionError` (network).
4. Context runs but never posts: the LLM judged nothing changed; tune `CONTEXT_SYSTEM` in `groupbot/llm.py` with real examples.

## How to work
- Answer briefly. Before editing, show exactly what changes.
- Branches: work on `dev` (or a feature branch from it); the owner merges to `main` themselves. Never push to `main`.
- After edits: `ruff check .` and `python -m pytest` (both need `requirements-dev.txt`). CI runs the same tests on every push.
- Deploy is automatic: merging to `main` deploys to the server via GitHub Actions (`.github/workflows/ci.yml`, `deploy/deploy.sh`, setup in `docs/deploy.md`). Never change the deploy to touch `.env`, `state.db` or `venv/`.
- LLM replies can start with a thinking block: read text through `llm.reply_text()`, never `resp.content[0]`.
- `requirements.txt` is pinned to the versions CI tested; upgrade them on purpose in their own commit (yt-dlp and gallery-dl float and are upgraded on every deploy).
- All tunable values live in `groupbot/config.py`. Keep the 1 GB RAM limit in mind; no new heavy dependencies without asking.

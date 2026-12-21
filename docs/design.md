# Design: Çayxanaçi reimplementation

Status: implemented on `dev` (package `groupbot/`, tests in `tests/`).

## Why
The current bot never sends recommendations: the LLM digest only runs after 30 messages, or at 18:00 with ≥ 8 buffered messages, and the in-memory buffer is lost on every restart. At ~13 messages a week the LLM is never called (see CLAUDE.md, "Finding").

## Three tip types

| Type | Trigger | Uses chat data | Observation week | Output |
|---|---|---|---|---|
| Basic | Daily at `BASIC_TIP_TIME` (18:00 Asia/Tashkent), no conditions | No | Not applied | One universal tip for improving relationships in the group and between people. LLM-written, never repeats a recent theme. |
| Context | Every `CONTEXT_MIN_MESSAGES` (20) new messages, any time | Yes: those messages + stored context summary | Not applied | Updates the rolling context; posts one message only if the context changed. |
| Compromise | Conflict detected (flow heuristic + LLM escalation ≥ `ESCALATION_MIN`, confirmed twice) | Yes: last 20 messages | Applied (relationship study) | One neutral middle-ground suggestion: no names, no verdict. Replaces the generic "let's pause" nudge. |

All tips are in Uzbek (Latin script) and carry the Foydali / O'rinsiz buttons.

### Basic
- Prompt has no chat data. Input: the theme tags of the last `BASIC_NO_REPEAT` (30) basic tips, so the LLM picks a new theme.
- LLM returns `{"theme": "short tag", "message": "..."}`. Only the theme tag is stored (table `tip_log`).
- On LLM failure: no post that day, logged; no retry spam.

### Context (rolling memory)
- The Anthropic API is stateless, so the bot keeps the memory: a short anonymised **context summary** of the group (current topics, open plans, mood, what changed recently), at most `CONTEXT_MAX_CHARS` (1500). Stored in `meta`-like table `context` (one row). No quotes, names, user ids or message text.
- Each text message goes into the RAM buffer. Every `CONTEXT_MIN_MESSAGES` (20) messages, one LLM call gets the stored summary + the new messages and returns:
  `{"context": "<updated summary>", "changed": true|false, "topics": [...], "plans": [...], "settled_plans": [...], "pairs": [...], "message": "..." | null}`
- The bot saves the new summary and the extracted topics/plans/pairs. It posts `message` only when `changed` is true and `message` is not null. No separate time gap: "context changed" is the limiter.
- The buffer is cleared after a successful call; on failure it is kept and retried after `RETRY_MINUTES` (10).
- Pair states are collected from day 1, but pair-related wording is used only after the observation week.
- The compromise and basic prompts do not use this summary (basic is context-free by design).

### Compromise
- Detection stays flow-based (no word lists): one person ≥ 5 messages in a row, or ≥ 8 messages in 180 s from ≥ 2 people → LLM rates escalation 0–3.
- If escalation ≥ 2 (≥ 3 when O'rinsiz clearly outnumbers Foydali), twice in a row: the same LLM call returns a neutral middle-ground suggestion, posted once.
- Limits: ≥ `LLM_MIN_GAP` (60 s) between LLM calls, ≥ `NUDGE_PAUSE_MINUTES` (30) between posts.
- During the observation week: pair tension is recorded, nothing is posted.

## Observation week
- Applies only to relationship study (pair states, compromise posts).
- Default `OBSERVE_DAYS = 7`; admins change it by command: `/kuzatuv N` (N days from now; 0 = off).

## Buffer and restarts
- Buffer content per message: time, sender hash, reply-target hash, lower-cased text. RAM only.
- The Bot API cannot read chat history. What it can do:
  - **Downtime:** Telegram keeps undelivered updates for up to 24 h; on start the bot receives them (polling without `drop_pending_updates`). Messages sent while the bot was down are processed normally.
  - **Shutdown:** on SIGTERM (systemctl restart/stop, deploy) the bot runs the context update on whatever is buffered (even < 20), then exits. Nothing is written to disk.
- Result: planned restarts lose nothing; a hard crash loses at most 19 unprocessed messages. Downtime longer than 24 h loses the older messages (Telegram limit).
- Reading full history would need a user account (userbot); out of scope.

## Commands
Admins: `/kuzatuv N`, `/tavsiya` (post a basic tip now).

Everyone (10 LLM uses, 20 media links and 30 transcriptions per person per day, stored in `state.db`):
- `/savol <text>`, a mention of the bot, or a reply to the bot — direct question to the LLM; a replied message is passed as context.
- `/tafsir` — explains a quoted fragment, the replied message, or `/tafsir <text>`.
- `/ovoz` — turns the replied message or `/ovoz <text>` into a non-anonymous Telegram poll (2–10 options).
- `/about`.

Decision 2026-12-01: `/test`, `/real` and `/tekshir` removed by the owner.

## Code layout
```
groupbot/
  config.py      all constants and defaults (env overrides where needed)
  storage.py     SQLite: meta, pair, topic, pair_topic, tip_log, context, usage, answer
  llm.py         Anthropic calls + JSON parsing
  detect.py      flow heuristic, labelling (pure, tested)
  tips.py        basic / context / compromise logic
  assist.py      /savol, mentions, /tafsir, /ovoz, daily limit
  media.py       Instagram / X download, streamed from a temp folder
  stt.py         voice / video note transcription (OpenAI)
  handlers.py    aiogram handlers and commands
  main.py        startup, scheduler, SIGTERM flush
tests/           pytest for detect, tips, storage, config
```
Same `.env`, same systemd service (`python -m groupbot.main`). Existing `state.db` stays compatible: new tables `tip_log` and `context` are added, nothing dropped.

## Decisions log
- 2026-12-01: restarts handled by pending updates + flush on shutdown; no on-disk buffer.
- 2026-12-01: context tips are sent whenever the rolling context changes (checked every 20 messages); no fixed time gap.
- 2026-12-01: basic tip is posted daily, even in quiet weeks (overrides the old "silence by default" for basic tips only).

- 2026-12-01: the context summary is stored on disk (derived, anonymised, ≤ 1500 chars) — approved by the owner.
- 2026-12-01: `bot.py` stays as the entry point so the systemd unit does not change.
- 2026-12-21: voice messages and video notes are transcribed (OpenAI `gpt-4o-transcribe`, Uzbek) and handled like text; off without `OPENAI_API_KEY`. The Bot API has no transcription method and Claude takes no audio.
- 2026-12-21: daily limits and bot answer ids moved from RAM to `state.db`; a failed daily tip is retried once after 15 min.

# Intent — Çayxanaçi (GroupBot)

> Source: the owner's project notes (see CLAUDE.md for how the bot works).

## Problem
In the friends' group, conflicts show up as ignoring and message floods, and shared plans and topics get lost.

## Users
One Telegram group of friends (`GROUP_ID`); group admins control the bot's mode.

## Outcomes (how we know it works)
- The digest actually calls the LLM: `digest_ok` grows in `meta`, and `topic` gets topics and plans.
- Once a week the group gets a recommendation based on its real topics and plans (currently it never does).
- Nudges are rare (at most once per 30 min), and "Foydali" is pressed more often than "O'rinsiz".

## In scope
- Escalation detection and neutral nudges.
- Digest of topics, plans and pair states; weekly recommendation.
- Media download for Instagram and X links.

## Out of scope
- DMs to the bot, public `/status`, naming people or pairs in the group.
- Voice messages, videos, video notes; harsh-word lists.
- Storing message texts on disk.

## Constraints
- Hetzner VPS, 1 GB RAM, single process under systemd.
- Bot texts in Uzbek (Latin script); everything else in English.

## Open questions
- Is the newer `bot.py` (with digest counters, retry, `/tekshir`) available? The repo has the old version.

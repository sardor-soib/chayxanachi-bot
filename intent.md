# Intent — Çayxanaçi (GroupBot)

> How the bot works: CLAUDE.md and docs/design.md.

## Problem
In the friends' group, conflicts show up as ignoring and message floods, and shared plans and topics get lost.

## Users
One Telegram group of friends (`GROUP_ID`); group admins control the bot's mode.

## Outcomes (how we know it works)
- The rolling context is updated every 20 messages: `ctx_ok` grows in `meta`, and `topic` gets topics and plans.
- The group gets a daily tip and context tips grounded in its real topics and plans.
- Nudges are rare (at most once per 30 min), and "Foydali" is pressed more often than "O'rinsiz".

## In scope
- Escalation detection and neutral compromise nudges.
- Basic, context and compromise tips.
- On-demand `/savol`, `/tafsir`, `/ovoz`.
- Voice messages and video notes, transcribed and handled like text.
- Media download for Instagram and X links.

## Out of scope
- DMs to the bot, public `/status`, naming people or pairs in the group.
- Videos; harsh-word lists; TikTok; Instagram private accounts.
- Storing message texts or audio on disk.

## Constraints
- Hetzner VPS, 1 GB RAM, single process under systemd.
- Bot texts in Uzbek (Latin script); everything else in English.

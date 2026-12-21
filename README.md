# GroupBot

GroupBot project, developed with Claude Code following Anthropic's AI-native SDLC playbook.

| Stage | Where |
|---|---|
| Plan | `intent.md`, `docs/intent/` |
| Design | Claude Code plan mode |
| Build | `CLAUDE.md` (team rules, commands) |
| Test | Test/lint commands in `CLAUDE.md` |
| Deploy | `.github/workflows/ci.yml`, `.claude/hooks/require-approval.sh`, `.github/CODEOWNERS` |
| Maintain | New issues → new intent files |

## Getting started
1. Fill in `intent.md` (Claude can draft it with you).
2. Pick the stack and fill the TODOs in `CLAUDE.md`.
3. Build features one intent at a time.

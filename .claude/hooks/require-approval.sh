#!/usr/bin/env bash
# Deploy gate (AI-native SDLC playbook, Deploy stage).
# Forces a human approval prompt before Claude runs a deploy/release/destructive command.
input=$(cat)

if printf '%s' "$input" | grep -Eiq '(deploy|kubectl (apply|delete|rollout)|helm (install|upgrade)|terraform (apply|destroy)|docker push|git push[^"]*(--force|origin (main|master))|npm publish|release)'; then
  cat <<'JSON'
{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"Deploy/release gate: a human must approve this command (see CLAUDE.md, Deploy stage)."}}
JSON
fi
exit 0

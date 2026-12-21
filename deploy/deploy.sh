#!/usr/bin/env bash
# Runs on the server as the deploy user. The new code was uploaded to $APP/.release by CI.
# Only bot.py, groupbot/ and requirements.txt are replaced; .env, state.db, venv and other files stay.
set -euo pipefail
APP="${APP:-/opt/groupbot}"
NEW="$APP/.release"
OLD="$APP/.previous"
cd "$APP"

"$APP/venv/bin/pip" install -q --disable-pip-version-check -r "$NEW/requirements.txt"
"$APP/venv/bin/pip" install -q --disable-pip-version-check -U yt-dlp gallery-dl  # sites change often
"$APP/venv/bin/python" -m compileall -q "$NEW/bot.py" "$NEW/groupbot"

if [ -f state.db ]; then  # consistent copy even while the bot is writing
  "$APP/venv/bin/python" -c "import sqlite3; sqlite3.connect('state.db').backup(sqlite3.connect('state.db.bak'))"
fi

rm -rf "$OLD" && mkdir -p "$OLD"
for f in bot.py groupbot requirements.txt; do
  [ -e "$f" ] && cp -a "$f" "$OLD/"
done

swap_in() {  # replace the app files with those from $1
  rm -rf groupbot
  for f in bot.py groupbot requirements.txt; do
    [ -e "$1/$f" ] && cp -a "$1/$f" .
  done
  return 0
}

swap_in "$NEW"
sudo systemctl restart groupbot
sleep "${HEALTH_WAIT:-15}"
if systemctl is-active --quiet groupbot; then
  echo "Deploy OK"
  exit 0
fi

echo "groupbot failed to start; rolling back" >&2
journalctl -u groupbot -n 30 --no-pager >&2 || true
swap_in "$OLD"
sudo systemctl restart groupbot
exit 1

#!/usr/bin/env bash
# One-time setup of a fresh Red Hat family VM (RHEL / Rocky / Alma 9 or 10) for groupbot.
# Run as root:  bash setup-rhel.sh
# Optional env:  CI_PUBKEY="ssh-ed25519 AAAA... gitlab-ci"   public key GitLab CI deploys with
#                PYTHON_VERSION=3.14  APP=/opt/groupbot  DEPLOY_USER=deploy
# Safe to re-run. Never reads or overwrites .env, state.db or an existing venv's packages.
# If run from a repo checkout (deploy/setup-rhel.sh), the code is installed too; otherwise the
# first GitLab CI deploy (merge to main) puts it in place.
set -euo pipefail
APP="${APP:-/opt/groupbot}"
DEPLOY_USER="${DEPLOY_USER:-deploy}"
PYTHON_VERSION="${PYTHON_VERSION:-3.14}"
PY_DIR=/opt/python  # uv-managed interpreter, readable by the service user
SRC="$(cd "$(dirname "$0")/.." && pwd)"

[ "$(id -u)" -eq 0 ] || { echo "Run as root" >&2; exit 1; }
. /etc/os-release
MAJOR="${VERSION_ID%%.*}"
case "$MAJOR" in 9|10) ;; *) echo "Unsupported: $PRETTY_NAME (need 9 or 10)" >&2; exit 1 ;; esac
echo "== $PRETTY_NAME"

# --- Packages. ffmpeg (yt-dlp merges video+audio) is ffmpeg-free from EPEL, which needs CRB.
dnf -y install dnf-plugins-core rsync sudo tar curl
if [ "$ID" = rhel ]; then  # needs an active subscription (subscription-manager register)
  subscription-manager repos --enable "codeready-builder-for-rhel-$MAJOR-$(uname -m)-rpms"
else
  dnf config-manager --set-enabled crb
fi
rpm -q epel-release >/dev/null ||
  dnf -y install "https://dl.fedoraproject.org/pub/epel/epel-release-latest-$MAJOR.noarch.rpm"
dnf -y install ffmpeg-free

# --- Python: RHEL has no 3.14 package, so use uv's standalone build (matches CI's python:3.14).
if ! command -v uv >/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
fi
export UV_PYTHON_INSTALL_DIR="$PY_DIR"
uv python install "$PYTHON_VERSION"

# --- Service user. CI logs in as this user; it can only restart the bot (docs/deploy.md).
id "$DEPLOY_USER" >/dev/null 2>&1 ||
  useradd --system --create-home --shell /bin/bash "$DEPLOY_USER"
HOME_DIR="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)"
install -d -m 700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$HOME_DIR/.ssh"
if [ -n "${CI_PUBKEY:-}" ]; then
  AK="$HOME_DIR/.ssh/authorized_keys"
  touch "$AK"
  grep -qxF "$CI_PUBKEY" "$AK" || echo "$CI_PUBKEY" >> "$AK"
  chown "$DEPLOY_USER:$DEPLOY_USER" "$AK" && chmod 600 "$AK"
fi
command -v restorecon >/dev/null && restorecon -R "$HOME_DIR/.ssh"  # SELinux labels for sshd
usermod -aG systemd-journal "$DEPLOY_USER"  # a failed deploy prints the service log
echo "$DEPLOY_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart groupbot" > /etc/sudoers.d/groupbot-deploy
chmod 440 /etc/sudoers.d/groupbot-deploy
visudo -cf /etc/sudoers.d/groupbot-deploy >/dev/null

# --- App dir, venv (with pip: deploy.sh uses venv/bin/pip), .env template.
install -d "$APP"
[ -x "$APP/venv/bin/python" ] || uv venv --seed --python "$PYTHON_VERSION" "$APP/venv"
if [ ! -e "$APP/.env" ]; then
  NEW_ENV=1
  printf '%s\n' 'BOT_TOKEN=' 'ANTHROPIC_API_KEY=' 'GROUP_ID=' 'SALT=' \
    '# Optional: OBSERVE_DAYS=7  MODEL=claude-haiku-5-5  IG_COOKIES=/opt/groupbot/cookies.txt' > "$APP/.env"
fi
if [ -f "$SRC/bot.py" ] && [ -d "$SRC/groupbot" ] && [ "$SRC" != "$APP" ]; then
  echo "== Installing code from $SRC"
  rm -rf "$APP/groupbot"
  cp -a "$SRC/bot.py" "$SRC/groupbot" "$SRC/requirements.txt" "$APP/"
fi
if [ -f "$APP/requirements.txt" ]; then
  "$APP/venv/bin/pip" install -q --disable-pip-version-check -r "$APP/requirements.txt"
fi
chown -R "$DEPLOY_USER:$DEPLOY_USER" "$APP"
chmod 600 "$APP/.env"

# --- systemd unit. Long polling: no inbound ports besides SSH.
cat > /etc/systemd/system/groupbot.service <<EOF
[Unit]
Description=Chayxanachi Telegram group bot
Wants=network-online.target
After=network-online.target

[Service]
User=$DEPLOY_USER
Group=$DEPLOY_USER
WorkingDirectory=$APP
EnvironmentFile=$APP/.env
Environment=PYTHONUNBUFFERED=1
ExecStart=$APP/venv/bin/python bot.py
Restart=on-failure
RestartSec=10
# Let SIGTERM flush the RAM buffer into the context before exit.
TimeoutStopSec=60

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable groupbot

if [ -n "${NEW_ENV:-}" ] || [ ! -f "$APP/bot.py" ]; then
  echo
  echo "== Done. Next:"
  [ -n "${NEW_ENV:-}" ] && echo "  - Fill in secrets: nano $APP/.env"
  [ -f "$APP/bot.py" ] || echo "  - Deploy the code: merge to main (GitLab CI) or re-run this script from a repo checkout"
  echo "  - Start: systemctl start groupbot && journalctl -u groupbot -f"
else
  systemctl restart groupbot
  sleep 5
  systemctl is-active groupbot && echo "== Done. groupbot is running."
fi

# Deploy (GitLab CI → Hetzner)

- **Every push / merge request:** `test` job runs `pytest` on Python 3.14.
- **Merge to `main`:** after tests pass, `deploy` uploads `bot.py`, `groupbot/`, `requirements.txt` to
  `/opt/groupbot/.release/` and runs `deploy/deploy.sh` on the server:
  1. `pip install -r requirements.txt` into the existing venv, compile check;
  2. consistent backup `state.db` → `state.db.bak`;
  3. keep the current code in `.previous/`, swap in the new code;
  4. `systemctl restart groupbot`, wait 15 s; if the service is not active, roll back to `.previous/`,
     restart and fail the pipeline (last 30 log lines are in the job output).
- Never touched: `.env`, `state.db`, `venv/`, cookies or any other file in `/opt/groupbot`.
- Pushes to `dev` never deploy; protected variables are only visible to `main`.

## New Red Hat VM (RHEL / Rocky / Alma 9 or 10)
`deploy/setup-rhel.sh` does step 2 below in one go on a fresh VM: EPEL + `ffmpeg-free`, Python 3.14
via uv (RHEL has no 3.14 package), the `deploy` user, sudoers and journal access, `/opt/groupbot/venv`,
an empty `.env` template (mode 600, never overwritten) and the `groupbot` systemd unit running as `deploy`.
On RHEL itself the VM must be registered (`subscription-manager register`) so CRB can be enabled.
```bash
# as root, from a checkout of this repo on the VM (also installs the code), or copy the script alone
CI_PUBKEY="$(cat groupbot_ci.pub)" bash deploy/setup-rhel.sh
nano /opt/groupbot/.env && systemctl start groupbot && journalctl -u groupbot -f
```
Then set `DEPLOY_HOST` / `SSH_KNOWN_HOSTS` in GitLab (step 3) for the new IP. To move the bot, stop the
old service and copy `state.db` (and `.env`) across, so pairs, tags and the context summary are kept.

## One-time setup

### 1. Key pair (on your computer)
```bash
ssh-keygen -t ed25519 -N "" -C gitlab-ci -f groupbot_ci
```
`groupbot_ci.pub` goes to the server, `groupbot_ci` (private) goes to GitLab.

### 2. Server (as root)
```bash
useradd --system --create-home --shell /bin/bash deploy
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
nano /home/deploy/.ssh/authorized_keys   # paste the contents of groupbot_ci.pub
chown deploy:deploy /home/deploy/.ssh/authorized_keys && chmod 600 /home/deploy/.ssh/authorized_keys
chown -R deploy:deploy /opt/groupbot
chmod 600 /opt/groupbot/.env
echo 'deploy ALL=(root) NOPASSWD: /usr/bin/systemctl restart groupbot' > /etc/sudoers.d/groupbot-deploy
chmod 440 /etc/sudoers.d/groupbot-deploy && visudo -cf /etc/sudoers.d/groupbot-deploy
usermod -aG systemd-journal deploy   # lets a failed deploy print the service log
```
Then run the bot as `deploy` instead of root, so the CI key can never become root on the server:
```bash
mkdir -p /etc/systemd/system/groupbot.service.d
printf '[Service]\nUser=deploy\nGroup=deploy\n' > /etc/systemd/system/groupbot.service.d/user.conf
systemctl daemon-reload && systemctl restart groupbot && systemctl is-active groupbot
```
If `IG_COOKIES` points to a file outside `/opt/groupbot`, make it readable by `deploy` too.
The bot's own secrets (`.env`) stay reachable by the CI key: whoever can deploy code can read them.
That is unavoidable; the rest of the server is not.

### 3. GitLab → Settings → CI/CD → Variables (all **Protected**)
| Key | Type | Value |
|---|---|---|
| `SSH_PRIVATE_KEY` | File | contents of `groupbot_ci` |
| `SSH_KNOWN_HOSTS` | Variable | output of `ssh-keyscan -t ed25519 <server-ip>` (run it from your computer) |
| `DEPLOY_HOST` | Variable | server IP or hostname |

`main` must stay a protected branch (GitLab default), otherwise protected variables are not passed.

### 4. Runners
The jobs use GitLab.com shared runners. If the pipeline says the account needs validation, verify the
account once (GitLab asks for a phone or card) or register your own runner.

## Manual rollback
```bash
ssh deploy@<server> 'cd /opt/groupbot && rm -rf groupbot && cp -a .previous/. . && sudo systemctl restart groupbot'
```
Database: stop the service, `cp state.db.bak state.db`, start it.

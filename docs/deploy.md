# Deploy (GitHub Actions → Hetzner)

- **Every push / pull request:** `test` job (`.github/workflows/ci.yml`) runs `pytest` on Python 3.14.
- **Push or merge to `main`:** after tests pass, `deploy` uploads `bot.py`, `groupbot/`, `requirements.txt` to
  `/opt/groupbot/.release/` and runs `deploy/deploy.sh` on the server:
  1. `pip install -r requirements.txt` into the existing venv, compile check;
  2. consistent backup `state.db` → `state.db.bak`;
  3. keep the current code in `.previous/`, swap in the new code;
  4. `systemctl restart groupbot`, wait 15 s; if the service is not active, roll back to `.previous/`,
     restart and fail the pipeline (last 30 log lines are in the job output).
- Never touched: `.env`, `state.db`, `venv/`, cookies or any other file in `/opt/groupbot`.
- Pushes to `dev` never deploy; the secrets live in the `production` environment, which only `main` may use.

## One-time setup

### 1. Key pair (on your computer)
```bash
ssh-keygen -t ed25519 -N "" -C github-ci -f groupbot_ci
```
`groupbot_ci.pub` goes to the server, `groupbot_ci` (private) goes to GitHub.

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

### 3. GitHub → Settings → Environments → New environment `production`
Under **Deployment branches and tags** choose "Selected branches" and add `main`.
Then add these **environment secrets**:

| Name | Value |
|---|---|
| `SSH_PRIVATE_KEY` | contents of `groupbot_ci` |
| `SSH_KNOWN_HOSTS` | output of `ssh-keyscan -t ed25519 <server-ip>` (run it from your computer) |
| `DEPLOY_HOST` | server IP or hostname |

Optional environment variable `DEPLOY_USER` (default `deploy`).

### 4. Runners
The jobs use GitHub-hosted `ubuntu-latest` runners; nothing to set up.

## Manual rollback
```bash
ssh deploy@<server> 'cd /opt/groupbot && rm -rf groupbot && cp -a .previous/. . && sudo systemctl restart groupbot'
```
Database: stop the service, `cp state.db.bak state.db`, start it.

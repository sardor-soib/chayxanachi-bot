"""Entry point kept so the systemd unit (`python bot.py`) does not change. Code lives in groupbot/."""
from groupbot.main import run

if __name__ == "__main__":
    run()

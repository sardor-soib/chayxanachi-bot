"""All settings in one place. Secrets and deployment values come from .env; the rest are defaults."""
import os

# Secrets / deployment (.env). Read lazily-safe: empty when unset so tests can import this module.
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
GROUP_ID = int(os.getenv("GROUP_ID", "0"))
SALT = os.getenv("SALT", "")
MODEL = os.getenv("MODEL", "claude-haiku-5-5")
DB_PATH = os.getenv("DB_PATH", "state.db")
IG_COOKIES = os.getenv("IG_COOKIES")  # optional cookies.txt for Instagram
TIMEZONE = "Asia/Tashkent"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")  # optional: voice and video notes are ignored without it

# Observation period: relationship study only (pair states, compromise posts).
OBSERVE_DAYS = int(os.getenv("OBSERVE_DAYS", "7"))  # default; admins change it with /kuzatuv N

# Basic tip: daily, context-free.
BASIC_TIP_HOUR = 18
BASIC_TIP_MINUTE = 0
BASIC_NO_REPEAT = 30  # recent basic-tip themes the LLM must avoid
BASIC_RETRY_MINUTES = 15  # one retry when the daily tip fails

# Context tip: rolling memory updated every N messages.
CONTEXT_MIN_MESSAGES = 20
CONTEXT_MAX_CHARS = 1500
BUFFER_MAX = 80  # RAM buffer cap; oldest messages are dropped beyond this
RETRY_MINUTES = 10  # retry a failed context update after this
SHUTDOWN_FLUSH_SECONDS = 60  # stays below systemd's default 90 s stop timeout

# Compromise (conflict) detection.
WINDOW_SIZE = 20
BURST_SECONDS = 180
FLOOD_RUN = 5  # one person this many messages in a row
BURST_COUNT = 8  # this many messages within BURST_SECONDS from >= 2 people
ESCALATION_MIN = 2  # raised to 3 when "O'rinsiz" clearly outnumbers "Foydali"
FEEDBACK_STRICT_DIFF = 3
CONFIRMATIONS = 2  # escalation must be confirmed this many times in a row
LLM_MIN_GAP = 60  # seconds between escalation LLM calls
NUDGE_PAUSE = 30 * 60  # seconds between compromise posts

# Pair states.
STRAINED_TENSION = 0.4
DRIFT_DAYS = 21

# Storage decay (daily).
DECAY_TENSION = 0.92
DECAY_REPLIES = 0.95
DECAY_TOPIC = 0.97
TOPIC_TTL_DAYS = 60
PAIR_TTL_DAYS = 90

# On-demand commands (/savol, mentions, /tafsir, /ovoz).
ASSIST_DAILY_LIMIT = 10  # LLM uses per person per day
MEDIA_DAILY_LIMIT = 20  # media links per person per day
POLL_MAX_OPTIONS = 10

# Voice messages and video notes (speech-to-text).
STT_MODEL = os.getenv("STT_MODEL", "gpt-4o-transcribe")
STT_LANGUAGE = "uz"
STT_PROMPT = "O'zbekcha suhbat, lotin yozuvida."  # nudges the model to Uzbek Latin script
STT_MAX_SECONDS = 300  # longer recordings are skipped to cap cost
STT_DAILY_LIMIT = 30  # transcriptions per person per day

# Media download.
MAX_BYTES = 49_000_000  # Telegram bot upload limit is ~50 MB
TOTAL_CAP = 90_000_000  # per link, to protect the temp disk

# LLM token limits.
# Thinking counts toward these limits, so they are far above the length of the JSON itself.
MAX_TOKENS_ESCALATION = 2000
MAX_TOKENS_CONTEXT = 3000
MAX_TOKENS_BASIC = 2000
MAX_TOKENS_ASSIST = 3000
LLM_EFFORT = "low"  # short tasks; raise to "medium" if answers get worse

DAY = 86400

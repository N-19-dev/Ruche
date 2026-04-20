import os
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
_raw_user_id = os.getenv("TELEGRAM_ALLOWED_USER_ID", "0")
TELEGRAM_ALLOWED_USER_ID = int(_raw_user_id) if _raw_user_id.isdigit() else 0
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
DB_PATH = os.getenv("DB_PATH", "ruche.db")
APPROVAL_TIMEOUT_HOURS = int(os.getenv("APPROVAL_TIMEOUT_HOURS", "2"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
CLAUDE_MODEL = "claude-sonnet-4-6"
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
MONTHLY_BUDGET_USD = float(os.getenv("MONTHLY_BUDGET_USD", "50"))
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
NOTION_API_KEY = os.getenv("NOTION_API_KEY", "")
NOTION_PROJECTS_DB_ID = os.getenv("NOTION_PROJECTS_DB_ID", "7bb484ba3e1c459fbf89d4bf039e5a83")
# Bot + chat séparés pour le suivi des coûts en temps réel
TELEGRAM_COST_BOT_TOKEN = os.getenv("TELEGRAM_COST_BOT_TOKEN", "")
_raw_cost_chat = os.getenv("TELEGRAM_COST_CHAT_ID", "")
TELEGRAM_COST_CHAT_ID: int | None = int(_raw_cost_chat) if _raw_cost_chat.lstrip("-").isdigit() else None

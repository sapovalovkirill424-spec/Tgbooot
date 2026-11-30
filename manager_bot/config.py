import os
import tempfile
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _storage_dir() -> str:
    path = os.getenv("STORAGE_DIR", os.path.join(tempfile.gettempdir(), "tg_manager_bot"))
    os.makedirs(path, exist_ok=True)
    return path


@dataclass
class Config:
    bot_token: str = os.getenv("BOT_TOKEN", "")
    admin_ids: tuple = tuple(
        int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x
    )

    webhook_url: str = os.getenv("WEBHOOK_URL", "") or os.getenv("RENDER_EXTERNAL_URL", "")
    webhook_secret: str = os.getenv("WEBHOOK_SECRET", "")

    openrouter_api_key: str = os.getenv("OPENROUTER_API_KEY", "")
    openrouter_base_url: str = "https://openrouter.ai/api/v1/chat/completions"
    ai_model: str = os.getenv("AI_MODEL", "deepseek/deepseek-chat-v3-0324:free")
    fallback_models: tuple = (
        "meta-llama/llama-3.3-70b-instruct:free",
        "google/gemma-3-27b-it:free",
        "mistralai/mistral-small-3.2-24b-instruct:free",
        "qwen/qwen-2.5-72b-instruct:free",
    )
    ai_system_prompt: str = (
        "Ты — дружелюбный ИИ-ассистент внутри Telegram-бота. "
        "Отвечай кратко и по делу на русском языке, если пользователь пишет на другом языке — "
        "отвечай на его языке. Не используй Markdown-разметку, кроме простого текста."
    )
    ai_context_limit: int = int(os.getenv("AI_CONTEXT_LIMIT", "10"))
    ai_max_tokens: int = int(os.getenv("AI_MAX_TOKENS", "700"))

    antiflood_messages: int = int(os.getenv("ANTIFLOOD_MESSAGES", "6"))
    antiflood_interval: int = int(os.getenv("ANTIFLOOD_INTERVAL", "10"))
    antiflood_mute_minutes: int = int(os.getenv("ANTIFLOOD_MUTE_MINUTES", "10"))

    max_warnings: int = int(os.getenv("MAX_WARNINGS", "3"))
    warn_mute_minutes: int = int(os.getenv("WARN_MUTE_MINUTES", "60"))

    storage_dir: str = field(default_factory=_storage_dir)

    @property
    def warnings_file(self) -> str:
        return os.path.join(self.storage_dir, "warnings.json")

    @property
    def settings_file(self) -> str:
        return os.path.join(self.storage_dir, "chat_settings.json")


config = Config()

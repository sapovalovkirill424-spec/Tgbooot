import json
import logging
import os
import time
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field

from aiogram.types import Message

from manager_bot.config import config

logger = logging.getLogger(__name__)

LINK_PATTERN = re.compile(
    r"(https?://|www\.|t\.me/|@[a-zA-Z][a-zA-Z0-9_]{4,})",
    re.IGNORECASE,
)

DEFAULT_SETTINGS = {
    "antiflood": True,
    "link_filter": True,
    "welcome": True,
}


@dataclass
class MuteState:
    until: float
    reason: str = ""


def _now() -> float:
    return time.time()


class ModerationStore:
    def __init__(self):
        self.warnings: dict = defaultdict(list)
        self.mutes: dict = defaultdict(MuteState)
        self.flood: dict = defaultdict(deque)
        self.settings: dict = {}
        self._load()

    def _load(self):
        for attr, path in (("warnings", config.warnings_file), ("settings", config.settings_file)):
            try:
                if os.path.exists(path):
                    with open(path, encoding="utf-8") as f:
                        data = json.load(f)
                    if attr == "warnings":
                        for chat_id, users in data.items():
                            for user_id, warns in users.items():
                                self.warnings[(int(chat_id), int(user_id))] = list(warns)
                    else:
                        self.settings = {int(k): v for k, v in data.items()}
            except (OSError, ValueError) as exc:
                logger.warning("Не удалось загрузить %s: %s", path, exc)

    def save(self):
        try:
            warnings_data = {
                str(chat_id): {str(user_id): warns for (c, user_id), warns in self.warnings.items() if c == chat_id}
                for chat_id in {c for c, _ in self.warnings}
            }
            with open(config.warnings_file, "w", encoding="utf-8") as f:
                json.dump(warnings_data, f, ensure_ascii=False, indent=2)
            with open(config.settings_file, "w", encoding="utf-8") as f:
                json.dump({str(k): v for k, v in self.settings.items()}, f, ensure_ascii=False, indent=2)
        except OSError as exc:
            logger.warning("Не удалось сохранить данные модерации: %s", exc)

    def chat_settings(self, chat_id: int) -> dict:
        return self.settings.setdefault(chat_id, dict(DEFAULT_SETTINGS))

    def toggle(self, chat_id: int, key: str) -> bool:
        settings = self.chat_settings(chat_id)
        settings[key] = not settings.get(key, DEFAULT_SETTINGS.get(key, True))
        self.save()
        return settings[key]

    def add_warning(self, chat_id: int, user_id: int, reason: str) -> int:
        warns = self.warnings[(chat_id, user_id)]
        warns.append({"reason": reason, "time": _now()})
        self.save()
        return len(warns)

    def reset_warnings(self, chat_id: int, user_id: int) -> int:
        count = len(self.warnings.pop((chat_id, user_id), []))
        self.save()
        return count

    def get_warnings(self, chat_id: int, user_id: int) -> list:
        return self.warnings.get((chat_id, user_id), [])

    def mute_user(self, chat_id: int, user_id: int, minutes: int, reason: str = ""):
        self.mutes[(chat_id, user_id)] = MuteState(until=_now() + minutes * 60, reason=reason)

    def is_muted(self, chat_id: int, user_id: int) -> bool:
        state = self.mutes.get((chat_id, user_id))
        if state and state.until > _now():
            return True
        if state:
            del self.mutes[(chat_id, user_id)]
        return False

    def check_flood(self, chat_id: int, user_id: int) -> bool:
        window = self.flood[(chat_id, user_id)]
        window.append(_now())
        while window and window[0] < _now() - config.antiflood_interval:
            window.popleft()
        return len(window) > config.antiflood_messages


store = ModerationStore()


def is_privileged(message: Message) -> bool:
    if message.chat.type == "private":
        return True
    if message.from_user and message.from_user.id in config.admin_ids:
        return True
    return bool(message.from_user and getattr(message.from_user, "is_chat_admin", lambda: False)())


def contains_link(text: str) -> bool:
    return bool(LINK_PATTERN.search(text or ""))

import logging

import aiohttp

from manager_bot.config import config

logger = logging.getLogger(__name__)

AI_TIMEOUT = aiohttp.ClientTimeout(total=60)


class AIError(Exception):
    pass


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {config.openrouter_api_key}",
        "Content-Type": "application/json",
    }


def _payload(model: str, messages: list) -> dict:
    return {
        "model": model,
        "messages": messages,
        "max_tokens": config.ai_max_tokens,
    }


async def ask_ai(messages: list) -> str:
    if not config.openrouter_api_key:
        raise AIError(
            "OPENROUTER_API_KEY не задан. Получите бесплатный ключ на https://openrouter.ai/keys "
            "и добавьте его в файл .env"
        )

    models = (config.ai_model,) + tuple(config.fallback_models)
    last_error = ""

    async with aiohttp.ClientSession(timeout=AI_TIMEOUT) as session:
        for model in models:
            try:
                async with session.post(
                    config.openrouter_base_url,
                    headers=_headers(),
                    json=_payload(model, messages),
                ) as resp:
                    data = await resp.json()
                    if resp.status == 200:
                        content = data["choices"][0]["message"]["content"]
                        return (content or "").strip()
                    detail = data.get("error", {})
                    last_error = f"{model}: {resp.status} {detail}"
                    logger.warning("Модель %s недоступна: %s", model, last_error)
            except (aiohttp.ClientError, KeyError, TypeError, ValueError) as exc:
                last_error = f"{model}: {exc}"
                logger.warning("Ошибка запроса к модели %s: %s", model, exc)

    raise AIError(f"Все бесплатные модели недоступны. Последняя ошибка: {last_error}")


class ChatHistory:
    def __init__(self, limit: int):
        self.limit = limit
        self._history: dict = {}

    def add(self, chat_id: int, role: str, text: str):
        history = self._history.setdefault(chat_id, [])
        history.append({"role": role, "content": text})
        if len(history) > self.limit * 2:
            del history[: len(history) - self.limit * 2]

    def get(self, chat_id: int, system_prompt: str, user_text: str) -> list:
        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(self._history.get(chat_id, []))
        messages.append({"role": "user", "content": user_text})
        return messages

    def clear(self, chat_id: int):
        self._history.pop(chat_id, None)

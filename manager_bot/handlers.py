import html
import logging
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatType, ChatMemberStatus
from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeAllGroupChats,
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from manager_bot.ai import AIError, ChatHistory, ask_ai
from manager_bot.config import config
from manager_bot.moderation import contains_link, is_privileged, store

logger = logging.getLogger(__name__)

router = Router()

history = ChatHistory(config.ai_context_limit)

_admin_cache: dict = {}
ADMIN_CACHE_TTL = 300


async def is_chat_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    cached = _admin_cache.get(chat_id)
    now = time.time()
    if cached and cached[1] > now:
        return user_id in cached[0]
    try:
        admins = await bot.get_chat_administrators(chat_id)
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        logger.warning("Не удалось получить админов чата %s: %s", chat_id, exc)
        return user_id in config.admin_ids
    ids = {a.user.id for a in admins} | set(config.admin_ids)
    _admin_cache[chat_id] = (ids, now + ADMIN_CACHE_TTL)
    return user_id in ids


def mention(user) -> str:
    name = user.first_name or "участник"
    return f'<a href="tg://user?id={user.id}">{html.escape(name)}</a>'


def safe_text(message: Message) -> str:
    return message.text or message.caption or ""


async def try_delete(message: Message) -> bool:
    try:
        await message.delete()
        return True
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        logger.warning("Не удалось удалить сообщение: %s", exc)
        return False


async def mute_member(bot: Bot, chat_id: int, user_id: int, minutes: int):
    try:
        await bot.restrict_chat_member(
            chat_id,
            user_id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=int(time.time()) + minutes * 60,
        )
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        logger.warning("Не удалось выдать мут в %s: %s", chat_id, exc)


async def send_ai_answer(message: Message, user_text: str):
    thinking = await message.answer("🤔 Думаю…")
    try:
        messages = history.get(message.chat.id, config.ai_system_prompt, user_text)
        answer = await ask_ai(messages)
    except AIError as exc:
        await thinking.edit_text(f"⚠️ Ошибка ИИ: {exc}")
        return
    history.add(message.chat.id, "user", user_text)
    history.add(message.chat.id, "assistant", answer)
    await thinking.edit_text(answer[:4000])


# ---------------------------------------------------------------- common


@router.message(CommandStart(), F.chat.type == ChatType.PRIVATE)
async def cmd_start_private(message: Message):
    await message.answer(
        "👋 Привет! Я бот-менеджер с ИИ.\n\n"
        "Просто напиши мне что угодно — я отвечу с помощью бесплатной нейросети.\n\n"
        "Ещё меня можно добавить в группу: я буду следить за порядком "
        "(антифлоод, ссылки, варны, мут, бан) и отвечать на вопросы, "
        "если написать /ask &lt;вопрос&gt; или ответить на моё сообщение."
    )


@router.message(Command("help"))
async def cmd_help(message: Message):
    if message.chat.type == ChatType.PRIVATE:
        await message.answer(
            "<b>Личный чат</b>\n"
            "• Просто пишите сообщения — ИИ отвечает.\n"
            "• /reset — очистить историю диалога.\n\n"
            "<b>В группе (нужны права администратора)</b>\n"
            "• /ask &lt;вопрос&gt; — спросить ИИ\n"
            "• /rules — правила чата\n"
            "• /settings — включить/выключить антифлоод, ссылки, приветствия\n"
            "• /warn — выдать варн (ответом на сообщение)\n"
            "• /warns — варны пользователя\n"
            "• /unwarn — снять последний варн\n"
            "• /mute &lt;минут&gt; — мут\n"
            "• /unmute — снять мут\n"
            "• /kick — исключить (может вернуться)\n"
            "• /ban — заблокировать навсегда\n"
            "• /unban — разблокировать"
        )
    else:
        await message.answer(
            "<b>Команды модерации</b> (только для админов)\n"
            "/warn, /warns, /unwarn, /mute &lt;минут&gt;, /unmute, /kick, /ban, /unban\n"
            "/settings — переключатели, /rules — правила\n\n"
            "<b>ИИ</b>\n"
            "/ask &lt;вопрос&gt; — ответ нейросети (бесплатные модели)"
        )


@router.message(Command("reset"), F.chat.type == ChatType.PRIVATE)
async def cmd_reset(message: Message):
    history.clear(message.chat.id)
    await message.answer("🧹 История диалога очищена.")


# ---------------------------------------------------------------- AI


@router.message(Command("ask", "gpt", "ai"), F.chat.type != ChatType.PRIVATE)
async def cmd_ask_group(message: Message):
    question = message.text.split(maxsplit=1)[1] if message.text and " " in message.text else ""
    if not question and message.reply_to_message:
        question = safe_text(message.reply_to_message)
    if not question:
        await message.reply("Напишите вопрос: /ask как дела?")
        return
    await send_ai_answer(message, question)


@router.message(F.chat.type == ChatType.PRIVATE, F.text)
async def private_ai_chat(message: Message):
    await send_ai_answer(message, message.text)


@router.message(F.chat.type != ChatType.PRIVATE, F.reply_to_message)
async def reply_to_bot_ai(message: Message):
    replied = message.reply_to_message
    if replied.from_user and replied.from_user.id == (await message.bot.me()).id:
        await send_ai_answer(message, safe_text(message) or "Ответь на предыдущее сообщение.")


# ---------------------------------------------------------------- moderation


@router.message(Command("rules"))
async def cmd_rules(message: Message):
    await message.answer(
        "<b>📜 Правила чата</b>\n"
        "1. Без спама и флуда\n"
        "2. Без рекламы и ссылок без разрешения\n"
        "3. Уважайте других участников\n"
        "4. Оскорбления = предупреждение, 3 варна = мут"
    )


def settings_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    settings = store.chat_settings(chat_id)
    rows = []
    for key, title in (
        ("antiflood", "🚦 Антифлоод"),
        ("link_filter", "🔗 Фильтр ссылок"),
        ("welcome", "👋 Приветствия"),
    ):
        state = "✅" if settings.get(key) else "❌"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{title}: {state}",
                    callback_data=f"toggle:{key}:{chat_id}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("settings"))
async def cmd_settings(message: Message):
    if not await is_chat_admin(message.bot, message.chat.id, message.from_user.id):
        return
    await message.answer("⚙️ Настройки чата:", reply_markup=settings_keyboard(message.chat.id))


@router.callback_query(F.data.startswith("toggle:"))
async def cb_toggle(callback: CallbackQuery):
    _, key, chat_id = callback.data.split(":")
    if not await is_chat_admin(callback.bot, int(chat_id), callback.from_user.id):
        await callback.answer("Только для админов", show_alert=True)
        return
    store.toggle(int(chat_id), key)
    await callback.message.edit_reply_markup(reply_markup=settings_keyboard(int(chat_id)))
    await callback.answer("Переключено")


@router.message(Command("warn"))
async def cmd_warn(message: Message):
    if message.chat.type == ChatType.PRIVATE or not await is_chat_admin(
        message.bot, message.chat.id, message.from_user.id
    ):
        return
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.reply("Использование: /warn ответом на сообщение нарушителя")
        return
    target = message.reply_to_message.from_user
    if await is_chat_admin(message.bot, message.chat.id, target.id):
        await message.reply("Администратора предупредить нельзя.")
        return
    reason = message.text.split(maxsplit=1)[1] if " " in (message.text or "") else "нарушение правил"
    count = store.add_warning(message.chat.id, target.id, reason)
    await message.reply(f"⚠️ {mention(target)} получил предупреждение {count}/{config.max_warnings} ({reason})")
    if count >= config.max_warnings:
        store.reset_warnings(message.chat.id, target.id)
        store.mute_user(message.chat.id, target.id, config.warn_mute_minutes, "превышен лимит варнов")
        await mute_member(message.bot, message.chat.id, target.id, config.warn_mute_minutes)
        await message.reply(
            f"🔇 {mention(target)} получил {config.max_warnings} варнов и отправлен в мут на "
            f"{config.warn_mute_minutes} минут."
        )


@router.message(Command("warns"))
async def cmd_warns(message: Message):
    if message.chat.type == ChatType.PRIVATE:
        return
    target = message.reply_to_message.from_user if message.reply_to_message else message.from_user
    warns = store.get_warnings(message.chat.id, target.id)
    if not warns:
        await message.reply(f"У {mention(target)} нет предупреждений ✅")
        return
    lines = [f"{i}. {w['reason']}" for i, w in enumerate(warns, 1)]
    await message.reply(f"⚠️ Предупреждения {mention(target)}:\n" + "\n".join(lines))


@router.message(Command("unwarn"))
async def cmd_unwarn(message: Message):
    if message.chat.type == ChatType.PRIVATE or not await is_chat_admin(
        message.bot, message.chat.id, message.from_user.id
    ):
        return
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.reply("Использование: /unwarn ответом на сообщение")
        return
    target = message.reply_to_message.from_user
    count = store.reset_warnings(message.chat.id, target.id)
    await message.reply(f"✅ Сняты предупреждения ({count}) у {mention(target)}")


@router.message(Command("mute"))
async def cmd_mute(message: Message):
    if message.chat.type == ChatType.PRIVATE or not await is_chat_admin(
        message.bot, message.chat.id, message.from_user.id
    ):
        return
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.reply("Использование: /mute 60 ответом на сообщение")
        return
    target = message.reply_to_message.from_user
    try:
        minutes = int(message.text.split()[1]) if len((message.text or "").split()) > 1 else 30
    except ValueError:
        minutes = 30
    store.mute_user(message.chat.id, target.id, minutes)
    await mute_member(message.bot, message.chat.id, target.id, minutes)
    await message.reply(f"🔇 {mention(target)} в муте на {minutes} минут.")


@router.message(Command("unmute"))
async def cmd_unmute(message: Message):
    if message.chat.type == ChatType.PRIVATE or not await is_chat_admin(
        message.bot, message.chat.id, message.from_user.id
    ):
        return
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return
    target = message.reply_to_message.from_user
    store.mute_user(message.chat.id, target.id, 0)
    try:
        await message.bot.restrict_chat_member(
            message.chat.id,
            target.id,
            permissions=ChatPermissions(
                can_send_messages=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            ),
        )
        await message.reply(f"🔊 {mention(target)} размучен.")
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        await message.reply(f"Не удалось размутить: {exc}")


@router.message(Command("kick"))
async def cmd_kick(message: Message):
    if message.chat.type == ChatType.PRIVATE or not await is_chat_admin(
        message.bot, message.chat.id, message.from_user.id
    ):
        return
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.reply("Использование: /kick ответом на сообщение")
        return
    target = message.reply_to_message.from_user
    try:
        await message.bot.ban_chat_member(message.chat.id, target.id, until_date=int(time.time()) + 40)
        await message.reply(f"👢 {mention(target)} исключён из чата.")
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        await message.reply(f"Не удалось исключить: {exc}")


@router.message(Command("ban"))
async def cmd_ban(message: Message):
    if message.chat.type == ChatType.PRIVATE or not await is_chat_admin(
        message.bot, message.chat.id, message.from_user.id
    ):
        return
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.reply("Использование: /ban ответом на сообщение")
        return
    target = message.reply_to_message.from_user
    try:
        await message.bot.ban_chat_member(message.chat.id, target.id)
        await message.reply(f"🔨 {mention(target)} заблокирован навсегда. /unban — разблокировать.")
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        await message.reply(f"Не удалось забанить: {exc}")


@router.message(Command("unban"))
async def cmd_unban(message: Message):
    if message.chat.type == ChatType.PRIVATE or not await is_chat_admin(
        message.bot, message.chat.id, message.from_user.id
    ):
        return
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return
    target = message.reply_to_message.from_user
    try:
        await message.bot.unban_chat_member(message.chat.id, target.id, only_if_banned=True)
        await message.reply(f"✅ {mention(target)} разблокирован.")
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        await message.reply(f"Не удалось разбанить: {exc}")


# ---------------------------------------------------------------- automatic moderation


@router.chat_member()
async def on_chat_member(event):
    if event.new_chat_member.status == ChatMemberStatus.MEMBER and (
        not event.old_chat_member or event.old_chat_member.status == ChatMemberStatus.LEFT
    ):
        user = event.new_chat_member.user
        if store.chat_settings(event.chat.id).get("welcome", True):
            await event.bot.send_message(
                event.chat.id,
                f"👋 Добро пожаловать, {mention(user)}! Прочитайте правила: /rules",
            )


@router.message(F.new_chat_members)
async def on_new_members(message: Message):
    for user in message.new_chat_members:
        if user.is_bot:
            continue
        if store.chat_settings(message.chat.id).get("welcome", True):
            await message.answer(f"👋 Добро пожаловать, {mention(user)}! Прочитайте правила: /rules")


@router.message(F.content_type.in_({"text", "caption"}))
async def auto_moderate(message: Message):
    if message.chat.type == ChatType.PRIVATE or not message.from_user or message.from_user.is_bot:
        return
    if await is_chat_admin(message.bot, message.chat.id, message.from_user.id):
        return
    chat_id, user_id = message.chat.id, message.from_user.id

    if store.is_muted(chat_id, user_id):
        await try_delete(message)
        return

    settings = store.chat_settings(chat_id)

    if settings.get("link_filter", True) and contains_link(safe_text(message)):
        await try_delete(message)
        await message.answer(
            f"🚫 {mention(message.from_user)}, ссылки и реклама запрещены. Предупреждение выдано."
        )
        count = store.add_warning(chat_id, user_id, "ссылка/реклама")
        if count >= config.max_warnings:
            store.reset_warnings(chat_id, user_id)
            store.mute_user(chat_id, user_id, config.warn_mute_minutes, "реклама")
            await mute_member(message.bot, chat_id, user_id, config.warn_mute_minutes)
            await message.answer(f"🔇 {mention(message.from_user)} отправлен в мут за рекламу.")
        return

    if settings.get("antiflood", True) and store.check_flood(chat_id, user_id):
        store.mute_user(chat_id, user_id, config.antiflood_mute_minutes, "флуд")
        await mute_member(message.bot, chat_id, user_id, config.antiflood_mute_minutes)
        await message.answer(
            f"🚦 {mention(message.from_user)}, слишком много сообщений — мут на "
            f"{config.antiflood_mute_minutes} минут."
        )


async def set_commands(bot: Bot):
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Запустить бота"),
            BotCommand(command="reset", description="Очистить историю диалога"),
            BotCommand(command="help", description="Помощь"),
        ],
        scope=BotCommandScopeAllPrivateChats(),
    )
    await bot.set_my_commands(
        [
            BotCommand(command="ask", description="Спросить ИИ"),
            BotCommand(command="rules", description="Правила чата"),
            BotCommand(command="settings", description="Настройки модерации"),
            BotCommand(command="warn", description="Предупреждение (ответом)"),
            BotCommand(command="warns", description="Список варнов"),
            BotCommand(command="unwarn", description="Снять варны"),
            BotCommand(command="mute", description="Мут (ответом)"),
            BotCommand(command="unmute", description="Размутить"),
            BotCommand(command="kick", description="Исключить (ответом)"),
            BotCommand(command="ban", description="Бан (ответом)"),
            BotCommand(command="unban", description="Разбан (ответом)"),
            BotCommand(command="help", description="Помощь"),
        ],
        scope=BotCommandScopeAllGroupChats(),
    )

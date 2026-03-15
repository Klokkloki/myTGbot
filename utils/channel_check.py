"""
Проверка подписки пользователя на обязательный Telegram-канал.
"""
import logging
from aiogram import Bot
from aiogram.enums import ChatMemberStatus

from config import REQUIRED_CHANNEL_ID, REQUIRED_CHANNEL_URL

logger = logging.getLogger(__name__)


async def is_user_subscribed(bot: Bot, user_id: int) -> bool:
    """
    Проверяет, подписан ли пользователь на обязательный канал.
    Возвращает True если подписан, False если нет.
    """
    if not REQUIRED_CHANNEL_ID:
        return True  # Проверка отключена

    try:
        member = await bot.get_chat_member(
            chat_id=REQUIRED_CHANNEL_ID,
            user_id=user_id,
        )
        # Подписан если статус: member, administrator, creator
        return member.status in (
            ChatMemberStatus.MEMBER,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.CREATOR,
        )
    except Exception as e:
        logger.warning(f"Ошибка проверки подписки на канал для {user_id}: {e}")
        # При ошибке — пропускаем (чтобы бот не ломался)
        return True


def get_channel_url() -> str:
    """Возвращает URL канала для кнопки подписки."""
    return REQUIRED_CHANNEL_URL

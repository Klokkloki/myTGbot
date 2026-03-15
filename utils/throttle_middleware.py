"""
Throttle Middleware — aiogram middleware для rate-limiting.
Автоматически ограничивает частоту запросов от каждого пользователя.
"""
import logging
from typing import Callable, Awaitable, Any, Dict

from aiogram import BaseMiddleware
from aiogram.types import Update, CallbackQuery, Message

from utils.rate_limiter import RateLimiter
from config import RATE_LIMIT_CALLBACKS, RATE_LIMIT_MESSAGES

logger = logging.getLogger(__name__)

# Глобальные лимитеры
callback_limiter = RateLimiter(max_requests=RATE_LIMIT_CALLBACKS, window_seconds=60)
message_limiter = RateLimiter(max_requests=RATE_LIMIT_MESSAGES, window_seconds=60)


class ThrottleMiddleware(BaseMiddleware):
    """
    Middleware для ограничения частоты запросов.

    - Callback-запросы: до 30 в минуту
    - Сообщения: до 5 в минуту
    """

    async def __call__(
        self,
        handler: Callable[[Any, Dict[str, Any]], Awaitable[Any]],
        event: Any,
        data: Dict[str, Any],
    ) -> Any:
        user_id = None

        if isinstance(event, CallbackQuery):
            user_id = event.from_user.id
            if not callback_limiter.is_allowed(user_id):
                logger.warning(f"⚠️ Rate limit callback: user {user_id}")
                try:
                    await event.answer(
                        "⚠️ Слишком много запросов!\n"
                        "Подождите несколько секунд.",
                        show_alert=True,
                    )
                except Exception:
                    pass
                return  # Блокируем обработку

        elif isinstance(event, Message):
            user_id = event.from_user.id if event.from_user else None
            if user_id and not message_limiter.is_allowed(user_id):
                logger.warning(f"⚠️ Rate limit message: user {user_id}")
                try:
                    msg = await event.answer(
                        "⚠️ <b>Подождите немного</b>\n\n"
                        "Вы отправляете сообщения слишком часто.\n"
                        "Попробуйте через несколько секунд.",
                    )
                    # Автоудаление через 3 секунды
                    import asyncio
                    await asyncio.sleep(3)
                    try:
                        await msg.delete()
                    except Exception:
                        pass
                except Exception:
                    pass
                return  # Блокируем обработку

        return await handler(event, data)

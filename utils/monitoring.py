"""
Мониторинг серверов — ping-проверка каждые 5 минут.
Уведомление админу при падении/восстановлении сервера.
"""
import logging
import asyncio
from typing import Optional

from aiogram import Bot
from aiogram.enums import ParseMode
from sqlalchemy import select

from config import ADMIN_ID, SERVER_PING_INTERVAL
from database.db import async_session
from database.models import Server
from api.server_manager import get_panel_client

logger = logging.getLogger(__name__)

# Трекинг состояния серверов: {server_id: is_online}
_server_status: dict[int, bool] = {}


async def _ping_server(server: Server) -> bool:
    """Пингует сервер через API панели (HTTP login)."""
    try:
        client = get_panel_client(server)
        return await client.login()
    except Exception as e:
        logger.debug(f"Ping failed for {server.name}: {e}")
        return False


async def check_servers_health(bot: Bot):
    """
    Проверяет доступность всех серверов.
    Уведомляет админа при падении или восстановлении.
    """
    async with async_session() as session:
        result = await session.execute(
            select(Server).where(Server.is_active == True)
        )
        servers = result.scalars().all()

    for server in servers:
        is_online = await _ping_server(server)
        was_online = _server_status.get(server.id)

        if was_online is not None:
            if was_online and not is_online:
                # ═══ Сервер упал ═══
                logger.warning(f"🔴 Сервер {server.name} НЕДОСТУПЕН!")
                try:
                    await bot.send_message(
                        ADMIN_ID,
                        f"🚨 <b>Сервер {server.name} недоступен!</b>\n\n"
                        f"📡 URL: <code>{server.api_url}</code>\n"
                        f"🌐 Домен: <code>{server.domain}</code>\n\n"
                        f"⚠️ Проверьте сервер вручную.\n"
                        f"Мониторинг продолжает проверку каждые "
                        f"{SERVER_PING_INTERVAL // 60} мин.",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception as e:
                    logger.error(f"Ошибка уведомления админа: {e}")

            elif not was_online and is_online:
                # ═══ Сервер восстановился ═══
                logger.info(f"🟢 Сервер {server.name} снова онлайн!")
                try:
                    await bot.send_message(
                        ADMIN_ID,
                        f"✅ <b>Сервер {server.name} восстановлен!</b>\n\n"
                        f"📡 Сервер снова доступен и работает.\n"
                        f"🌐 {server.domain}:{server.port}",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception as e:
                    logger.error(f"Ошибка уведомления админа: {e}")

        _server_status[server.id] = is_online

        status = "🟢" if is_online else "🔴"
        logger.info(f"📡 Ping {server.name}: {status}")


async def server_monitoring_task(bot: Bot):
    """Фоновая задача мониторинга серверов каждые 5 минут."""
    # Ждём 15 секунд после старта
    await asyncio.sleep(15)
    logger.info(f"📡 Мониторинг серверов запущен (интервал: {SERVER_PING_INTERVAL}с)")

    while True:
        try:
            await check_servers_health(bot)
        except Exception as e:
            logger.error(f"❌ Ошибка мониторинга: {e}")

        await asyncio.sleep(SERVER_PING_INTERVAL)

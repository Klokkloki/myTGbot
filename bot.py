"""
🚀 VLESS VPN Telegram Bot
Точка входа — инициализация бота, БД, серверов, периодических задач.
Поддержка: polling (разработка) и webhook (продакшен).
"""
import os
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import select, and_

from config import (
    BOT_TOKEN, ADMIN_ID,
    USE_WEBHOOK, WEBHOOK_HOST, WEBHOOK_PATH, WEBHOOK_PORT, WEBHOOK_SECRET,
)
from database.db import init_db, async_session
from database.models import Server, Subscription, User
from api.server_manager import sync_server_clients

# ─── Логирование ────────────────────────────────────────────
import logging
from logging.handlers import RotatingFileHandler
import os

os.makedirs("logs", exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        RotatingFileHandler("logs/bot.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf8"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Отдельный логгер для платежей
payments_logger = logging.getLogger("payments")
payments_handler = RotatingFileHandler("logs/payments.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf8")
payments_handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
payments_logger.addHandler(payments_handler)
payments_logger.propagate = False

async def init_servers_from_env():
    """Инициализация серверов из переменных окружения (.env)."""
    async with async_session() as session:
        # Проверяем, есть ли уже серверы
        result = await session.execute(select(Server))
        existing = result.scalars().all()
        if existing:
            logger.info(f"📡 Найдено {len(existing)} серверов в БД")
            return

        added = 0

        # ─── Marzban серверы ─────────────────────────────
        i = 1
        while True:
            url = os.getenv(f"MARZBAN_SERVER_{i}_URL")
            if not url:
                break

            server = Server(
                name=os.getenv(f"MARZBAN_SERVER_{i}_REMARK", f"Marzban-{i}"),
                api_url=url,
                username=os.getenv(f"MARZBAN_SERVER_{i}_USER", "admin"),
                password=os.getenv(f"MARZBAN_SERVER_{i}_PASS", "admin"),
                inbound_id=0,  # Marzban не использует inbound_id
                domain=os.getenv(f"MARZBAN_SERVER_{i}_DOMAIN", "localhost"),
                port=int(os.getenv(f"MARZBAN_SERVER_{i}_PORT", "443")),
                max_clients=int(os.getenv(f"MARZBAN_SERVER_{i}_MAX_CLIENTS", "100")),
                panel_type="marzban",
                is_active=True,
                priority=i + 100,  # Marzban серверы приоритетнее
            )
            session.add(server)
            logger.info(f"📡 Добавлен Marzban сервер: {server.name} ({url})")
            added += 1
            i += 1

        # ─── 3X-UI серверы ───────────────────────────────
        i = 1
        while True:
            url = os.getenv(f"XUI_SERVER_{i}_URL")
            if not url:
                break

            server = Server(
                name=os.getenv(f"XUI_SERVER_{i}_REMARK", f"Server-{i}"),
                api_url=url,
                username=os.getenv(f"XUI_SERVER_{i}_USER", "admin"),
                password=os.getenv(f"XUI_SERVER_{i}_PASS", "admin"),
                inbound_id=int(os.getenv(f"XUI_SERVER_{i}_INBOUND_ID", "1")),
                domain=os.getenv(f"XUI_SERVER_{i}_DOMAIN", "localhost"),
                port=int(os.getenv(f"XUI_SERVER_{i}_PORT", "443")),
                max_clients=int(os.getenv(f"XUI_SERVER_{i}_MAX_CLIENTS", "50")),
                panel_type="3xui",
                is_active=True,
                priority=i,
            )
            session.add(server)
            logger.info(f"📡 Добавлен 3X-UI сервер: {server.name} ({url})")
            added += 1
            i += 1

        await session.commit()
        logger.info(f"✅ Инициализировано {added} серверов из .env")


async def check_expiring_subscriptions(bot: Bot):
    """Проверяет истекающие подписки и уведомляет пользователей (каскадно)."""
    from keyboards.inline import buy_plans, back_to_menu
    from utils.messages import (
        notify_expire_3d, notify_expire_1d, 
        notify_expire_6h, notify_expire_3h, notify_expired
    )

    async with async_session() as session:
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        # Берем только активные подписки (ислючаем триал, для них отдельные уведомления)
        result = await session.execute(
            select(Subscription).where(
                and_(
                    Subscription.is_active == True,
                    Subscription.plan_type != "trial"
                )
            )
        )
        active_subs = result.scalars().all()

        for sub in active_subs:
            time_left = sub.expires_at - now
            time_left_hours = time_left.total_seconds() / 3600

            user = await _get_sub_user(session, sub)
            if not user:
                continue

            level = sub.notification_level
            is_trial = sub.plan_type == "trial"

            # 1. Если подписка УЖЕ ИСТЕКЛА
            if time_left_hours <= 0:
                sub.is_active = False
                
                # Если это не триал — сбрасываем скидку навсегда!
                if not is_trial:
                    # Проверяем, нет ли других активных не-триал подписок
                    other_active = await session.execute(
                        select(Subscription).where(
                            and_(
                                Subscription.user_id == user.id,
                                Subscription.is_active == True,
                                Subscription.plan_type != "trial",
                                Subscription.id != sub.id
                            )
                        )
                    )
                    if not other_active.scalars().first():
                        user.months_paid = 0
                        logger.info(f"📉 Скидка лояльности сброшена для пользователя {user.telegram_id}")

                try:
                    await bot.send_message(
                        user.telegram_id,
                        notify_expired(sub.id, is_trial),
                        parse_mode=ParseMode.HTML,
                        reply_markup=buy_plans(user.months_paid),
                    )
                except Exception:
                    pass
                logger.info(f"⏰ Подписка #{sub.id} деактивирована (истекла)")
                continue

            # 2. Если осталось <= 3 часов (и еще не отправляли level 4)
            if time_left_hours <= 3 and level < 4:
                sub.notification_level = 4
                try:
                    await bot.send_message(
                        user.telegram_id, 
                        notify_expire_3h(sub.id, sub.expires_at, is_trial),
                        parse_mode=ParseMode.HTML, 
                        reply_markup=buy_plans(user.months_paid)
                    )
                except Exception: pass
                continue

            # 3. Если осталось <= 6 часов (и еще не отправляли level 3)
            if time_left_hours <= 6 and level < 3:
                sub.notification_level = 3
                try:
                    await bot.send_message(
                        user.telegram_id, 
                        notify_expire_6h(sub.id, sub.expires_at, is_trial),
                        parse_mode=ParseMode.HTML, 
                        reply_markup=buy_plans(user.months_paid)
                    )
                except Exception: pass
                continue

            # 4. Если осталось <= 24 часов (1 день) (и еще не отправляли level 2)
            if time_left_hours <= 24 and level < 2:
                sub.notification_level = 2
                try:
                    await bot.send_message(
                        user.telegram_id, 
                        notify_expire_1d(sub.id, sub.expires_at),
                        parse_mode=ParseMode.HTML, 
                        reply_markup=buy_plans(user.months_paid)
                    )
                except Exception: pass
                continue

            # 5. Если осталось <= 72 часов (3 дня) (и еще не отправляли level 1)
            if time_left_hours <= 72 and level < 1:
                sub.notification_level = 1
                try:
                    await bot.send_message(
                        user.telegram_id, 
                        notify_expire_3d(sub.id, sub.expires_at),
                        parse_mode=ParseMode.HTML, 
                        reply_markup=buy_plans(user.months_paid)
                    )
                except Exception: pass
                continue

        await session.commit()

async def _get_sub_user(session, sub):
    """Получает пользователя подписки."""
    result = await session.execute(
        select(User).where(User.id == sub.user_id)
    )
    return result.scalar_one_or_none()


async def check_traffic_usage(bot: Bot):
    """Проверяет использование трафика и уведомляет при высоком потреблении."""
    from api.server_manager import get_panel_client
    from keyboards.inline import back_to_menu

    async with async_session() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.is_active == True)
        )
        subs = result.scalars().all()

        for sub in subs:
            try:
                server_result = await session.execute(
                    select(Server).where(Server.id == sub.server_id)
                )
                server = server_result.scalar_one_or_none()
                if not server:
                    continue

                client = get_panel_client(server)
                if not await client.login():
                    continue

                # Получаем трафик в зависимости от типа панели
                if server.panel_type == "marzban":
                    traffic = await client.get_user_usage(sub.client_email)
                else:
                    traffic = await client.get_client_traffic(sub.client_email)

                if not traffic:
                    continue

                up = traffic.get("up", 0)
                down = traffic.get("down", 0)
                total = up + down
                total_gb = total / (1024 ** 3)

                # Уведомляем если трафик > 100 ГБ за месяц
                if total_gb > 100:
                    user = await _get_sub_user(session, sub)
                    if user:
                        try:
                            await bot.send_message(
                                user.telegram_id,
                                f"📊 <b>Высокое использование трафика</b>\n\n"
                                f"🔑 Ключ #{sub.id}\n"
                                f"📈 Использовано: <b>{total_gb:.1f} ГБ</b>\n"
                                f"⬆️ Исходящий: {up / (1024**3):.1f} ГБ\n"
                                f"⬇️ Входящий: {down / (1024**3):.1f} ГБ\n\n"
                                f"💡 Совет: не оставляйте VPN включённым\n"
                                f"при скачивании больших файлов.",
                                parse_mode=ParseMode.HTML,
                                reply_markup=back_to_menu(),
                            )
                        except Exception:
                            pass

            except Exception as e:
                logger.debug(f"Ошибка проверки трафика: {e}")


async def check_pending_referral_bonuses(bot: Bot):
    """Проверяет и начисляет отложенные реферальные бонусы."""
    from database.models import Referral
    from api.server_manager import extend_subscription, create_free_referral_key
    from config import REFERRAL_BONUS_DAYS
    from keyboards.inline import back_to_menu, choose_os

    async with async_session() as session:
        # Находим оплаченные, но не начисленные бонусы
        result = await session.execute(
            select(Referral).where(
                and_(
                    Referral.referred_paid == True,
                    Referral.bonus_granted == False,
                )
            )
        )
        pending_referrals = result.scalars().all()

        for ref in pending_referrals:
            # Находим реферера
            referrer_result = await session.execute(
                select(User).where(User.id == ref.referrer_id)
            )
            referrer = referrer_result.scalar_one_or_none()
            if not referrer:
                continue

            # Есть ли у них подписка?
            sub_result = await session.execute(
                select(Subscription).where(
                    Subscription.user_id == referrer.id,
                    Subscription.is_active == True,
                ).order_by(Subscription.expires_at.desc())
            )
            referrer_sub = sub_result.scalar_one_or_none()

            if referrer_sub:
                # Продлить существующую
                success = await extend_subscription(session, referrer_sub, REFERRAL_BONUS_DAYS)
                if success:
                    ref.bonus_granted = True
                    await session.commit()
                    try:
                        await bot.send_message(
                            referrer.telegram_id,
                            f"🎉 <b>Реферальный бонус начислен!</b>\n\n"
                            f"Ваша подписка продлена на <b>{REFERRAL_BONUS_DAYS} дней</b> 🎁\n"
                            f"📅 Новая дата: <b>{referrer_sub.expires_at.strftime('%d.%m.%Y')}</b>",
                            parse_mode=ParseMode.HTML,
                            reply_markup=back_to_menu(),
                        )
                    except Exception:
                        pass
                    logger.info(f"🎁 Бонус +{REFERRAL_BONUS_DAYS} дней: {referrer.telegram_id}")
            else:
                # Создать бесплатный ключ
                new_sub = await create_free_referral_key(session, referrer, REFERRAL_BONUS_DAYS)
                if new_sub:
                    ref.bonus_granted = True
                    await session.commit()
                    try:
                        await bot.send_message(
                            referrer.telegram_id,
                            f"🎉 <b>Вы получили бесплатный VPN!</b>\n\n"
                            f"<b>{REFERRAL_BONUS_DAYS} дней</b> бесплатно! 🎁\n"
                            f"📅 До: <b>{new_sub.expires_at.strftime('%d.%m.%Y')}</b>\n\n"
                            f"Выберите систему для настройки 👇",
                            parse_mode=ParseMode.HTML,
                            reply_markup=choose_os(new_sub.id),
                        )
                    except Exception:
                        pass
                    logger.info(f"🎁 Бесплатный ключ: {referrer.telegram_id}")


async def check_expired_trials(bot: Bot):
    """
    Уведомляет пользователей с истекшим пробным периодом
    о скидке 5% на все тарифы. Отправляется один раз.
    """
    from keyboards.inline import trial_expired_plans
    from utils.messages import trial_expired_offer

    async with async_session() as session:
        # Находим неактивные подписки с plan_type = 'trial', где уведомление еще не отправлено
        result = await session.execute(
            select(Subscription).where(
                and_(
                    Subscription.plan_type == "trial",
                    Subscription.is_active == False,
                    Subscription.trial_notification_sent == False,
                )
            )
        )
        expired_trials = result.scalars().all()

        for sub in expired_trials:
            # Проверяем: нет ли у пользователя других подписок (платных)
            other_subs = await session.execute(
                select(Subscription).where(
                    Subscription.user_id == sub.user_id,
                    Subscription.plan_type != "trial",
                )
            )
            if other_subs.scalars().first() is not None:
                # Уже купил — не спамим
                sub.trial_notification_sent = True
                await session.commit()
                continue

            user = await _get_sub_user(session, sub)
            if not user:
                continue

            sub.trial_notification_sent = True
            await session.commit()

            try:
                await bot.send_message(
                    user.telegram_id,
                    trial_expired_offer(),
                    parse_mode=ParseMode.HTML,
                    reply_markup=trial_expired_plans(),
                )
                logger.info(f"📢 Уведомление триальному: {user.telegram_id}")
            except Exception as e:
                logger.warning(f"Не удалось уведомить {user.telegram_id}: {e}")


# Кэш для уведомлений на середине триала (сбрасывается при рестарте)
_midway_notified: set[int] = set()

async def check_trial_midway(bot: Bot):
    """
    Уведомление на середине триала (активна, осталось < 24 часов).
    Для упрощения используем тот же флаг trial_notification_sent, 
    чтобы не отправлять дважды (или если хотим оба — нужно добавить новое поле).
    Поскольку мы не добавляли отдельный флаг trial_midway_sent, 
    просто отправляем сообщение тем, у кого `expires_at` < сейчас + 24ч, 
    НО мы не можем отследить "отправлено ли", поэтому придется добавить кэш в памяти
    для этого конкретного midway уведомления.
    """
    async with async_session() as session:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        in_24h = now + timedelta(hours=24)

        result = await session.execute(
            select(Subscription).where(
                and_(
                    Subscription.plan_type == "trial",
                    Subscription.is_active == True,
                    Subscription.expires_at < in_24h,
                )
            )
        )
        midway_trials = result.scalars().all()

        for sub in midway_trials:
            if sub.user_id in _midway_notified:
                continue

            user = await _get_sub_user(session, sub)
            if not user:
                continue

            # Получаем трафик напрямую с сервера (если нужно) или просто отправляем общее
            text = (
                f"🚀 <b>{user.first_name or 'Друг'}</b>, ваш Бесплатный доступ заканчивается менее чем через 24 часа!\n\n"
                "Вы уже оценили скорость и стабильность? 🔥\n\n"
                "Оформите подписку сейчас, чтобы интернет не пропал в самый неподходящий момент 👇"
            )
            
            from keyboards.inline import trial_expired_plans
            
            _midway_notified.add(sub.user_id)
            
            try:
                await bot.send_message(
                    user.telegram_id,
                    text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=trial_expired_plans(),
                )
                logger.info(f"📢 Midway триал уведомление: {user.telegram_id}")
            except Exception as e:
                pass


async def write_heartbeat():
    """Записывает время последнего успешного цикла для health-check мониторинга."""
    try:
        with open("data/heartbeat.txt", "w") as f:
            f.write(datetime.now().isoformat())
    except Exception:
        pass


async def periodic_tasks(bot: Bot):
    """Фоновые периодические задачи."""
    # Ждём 10 секунд после старта, чтобы БД точно инициализировалась
    await asyncio.sleep(10)
    while True:
        try:
            # Синхронизация серверов каждые 30 минут
            async with async_session() as session:
                await sync_server_clients(session)

            # Проверка истекающих подписок + авто-продление напоминания
            await check_expiring_subscriptions(bot)

            # Проверка трафика
            await check_traffic_usage(bot)

            # Проверка отложенных реферальных бонусов
            await check_pending_referral_bonuses(bot)

            # Уведомления для пользователей с истекшим пробным периодом
            await check_expired_trials(bot)

            # Уведомления midway триал (активный, осталось < 24ч)
            await check_trial_midway(bot)

            # Health-check heartbeat
            await write_heartbeat()

        except Exception as e:
            logger.error(f"❌ Ошибка в периодических задачах: {e}")

        await asyncio.sleep(1800)  # 30 минут


async def on_startup(bot: Bot):
    """Действия при запуске бота."""
    logger.info("🚀 Бот запускается...")

    # Инициализация БД
    await init_db()
    logger.info("✅ База данных инициализирована")

    # Инициализация серверов из .env
    await init_servers_from_env()

    # ═══ Меню команд (/) ═══
    from aiogram.types import BotCommand, BotCommandScopeChat

    # Команды для всех пользователей
    user_commands = [
        BotCommand(command="start", description="🏠 Главное меню"),
        BotCommand(command="buy", description="🛒 Купить VPN"),
        BotCommand(command="mykey", description="🔑 Мой ключ"),
        BotCommand(command="instruction", description="📱 Инструкция по настройке"),
        BotCommand(command="referral", description="👥 Реферальная программа"),
        BotCommand(command="support", description="💬 Поддержка"),
        BotCommand(command="help", description="❓ Помощь"),
    ]
    await bot.set_my_commands(user_commands)

    # Дополнительные команды для админа
    admin_commands = user_commands + [
        BotCommand(command="admin", description="⚙️ Панель администратора"),
        BotCommand(command="stats", description="📊 Статистика"),
    ]
    try:
        await bot.set_my_commands(
            admin_commands,
            scope=BotCommandScopeChat(chat_id=ADMIN_ID),
        )
    except Exception:
        pass

    logger.info("✅ Меню команд установлено")

    # Уведомляем админа
    mode = "Webhook" if USE_WEBHOOK else "Polling"
    try:
        await bot.send_message(
            ADMIN_ID,
            f"🤖 <b>Бот запущен!</b>\n\n"
            f"⏰ {datetime.now(timezone.utc).strftime('%d.%m.%Y %H:%M UTC')}\n"
            f"📡 Режим: <b>{mode}</b>\n"
            "Используйте /admin для управления.",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass

    logger.info(f"✅ Бот готов к работе! (режим: {mode})")


async def on_shutdown(bot: Bot):
    """Корректное завершение работы бота."""
    logger.info("🛑 Бот останавливается...")

    # Закрываем все aiohttp-сессии серверов
    from api.server_manager import _panel_clients
    for client in _panel_clients.values():
        await client.close()
    _panel_clients.clear()

    # Закрываем сессию бота
    await bot.session.close()

    logger.info("✅ Бот остановлен корректно")


def _setup_dispatcher() -> Dispatcher:
    """Создаёт и настраивает Dispatcher с роутерами и middleware."""
    dp = Dispatcher(storage=MemoryStorage())

    # Подключаем роутеры (хендлеры)
    from handlers.start import router as start_router
    from handlers.buy import router as buy_router
    from handlers.my_keys import router as my_keys_router
    from handlers.referral import router as referral_router
    from handlers.support import router as support_router
    from handlers.admin import router as admin_router

    dp.include_router(start_router)
    dp.include_router(buy_router)
    dp.include_router(my_keys_router)
    dp.include_router(referral_router)
    dp.include_router(support_router)
    dp.include_router(admin_router)

    # Подключаем ThrottleMiddleware (rate limiting)
    from utils.throttle_middleware import ThrottleMiddleware
    dp.callback_query.middleware(ThrottleMiddleware())
    dp.message.middleware(ThrottleMiddleware())
    logger.info("🛡️ Rate-limiting middleware подключён")

    # Регистрируем startup / shutdown hooks
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    return dp


async def main_polling():
    """Запуск бота в режиме Long Polling (разработка)."""
    bot = Bot(token=BOT_TOKEN)
    dp = _setup_dispatcher()

    logger.info("🔄 Запуск Long Polling...")

    # Запускаем фоновые задачи
    asyncio.create_task(periodic_tasks(bot))

    # Запускаем мониторинг серверов
    from utils.monitoring import server_monitoring_task
    asyncio.create_task(server_monitoring_task(bot))

    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


async def main_webhook():
    """Запуск бота в режиме Webhook (продакшен)."""
    from aiohttp import web
    from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

    bot = Bot(token=BOT_TOKEN)
    dp = _setup_dispatcher()

    # Устанавливаем webhook
    webhook_url = f"{WEBHOOK_HOST}{WEBHOOK_PATH}"
    await bot.set_webhook(
        url=webhook_url,
        secret_token=WEBHOOK_SECRET or None,
        allowed_updates=dp.resolve_used_update_types(),
    )
    logger.info(f"🌐 Webhook установлен: {webhook_url}")

    # Создаём aiohttp приложение
    app = web.Application()
    handler = SimpleRequestHandler(
        dispatcher=dp,
        bot=bot,
        secret_token=WEBHOOK_SECRET or None,
    )
    handler.register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)

    # YooKassa webhook route
    from handlers.yookassa_webhook import yookassa_webhook_handler
    app.router.add_post("/webhook/yookassa", yookassa_webhook_handler)
    app["bot"] = bot  # Сохраняем бота для доступа из webhook handler

    # Запускаем фоновые задачи при старте приложения
    async def on_app_startup(_app):
        asyncio.create_task(periodic_tasks(bot))
        from utils.monitoring import server_monitoring_task
        asyncio.create_task(server_monitoring_task(bot))

    app.on_startup.append(on_app_startup)

    # Запускаем веб-сервер
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", WEBHOOK_PORT)
    logger.info(f"🚀 Webhook-сервер запущен на порту {WEBHOOK_PORT}")
    await site.start()

    # Держим сервер запущенным
    await asyncio.Event().wait()


async def main():
    """Главная функция — выбор режима запуска."""
    if USE_WEBHOOK and WEBHOOK_HOST:
        await main_webhook()
    else:
        await main_polling()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("👋 Бот остановлен (Ctrl+C)")

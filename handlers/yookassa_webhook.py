"""
Обработчик webhook-уведомлений от ЮKassa.
Покупка → новый ключ.
Продление → расширение существующего ключа.
"""
import logging
from datetime import datetime, timezone

from aiohttp import web
from sqlalchemy import select

from config import PLANS, ADMIN_ID
from database.db import async_session
from database.models import User, Payment, Subscription
from api.server_manager import create_client_for_user, extend_subscription_by_plan
from api.yookassa_client import get_payment_info

logger = logging.getLogger(__name__)


async def yookassa_webhook_handler(request: web.Request) -> web.Response:
    """POST /webhook/yookassa — обрабатывает уведомления от ЮKassa."""
    try:
        body = await request.json()
    except Exception:
        logger.error("❌ ЮKassa webhook: невалидный JSON")
        return web.Response(status=400)

    event_type = body.get("event")
    payment_object = body.get("object", {})
    yookassa_id = payment_object.get("id", "")

    logger.info(f"📥 ЮKassa webhook: event={event_type}, id={yookassa_id}")

    if event_type == "payment.succeeded" and yookassa_id:
        # Не доверяем содержимому webhook вслепую.
        # Используем только ID и перепроверяем платёж через API ЮKassa.
        await _handle_succeeded(yookassa_id, request)
    elif event_type == "payment.canceled":
        await _handle_canceled(payment_object)

    return web.Response(status=200)


async def _handle_succeeded(yookassa_id: str, request: web.Request):
    """Успешная оплата → выдаём ключ или продлеваем подписку.

    ВАЖНО: доверяем только данным, полученным по защищённому API ЮKassa.
    Webhook используется лишь как триггер по payment_id.
    """
    payment_object = await get_payment_info(yookassa_id)
    if not payment_object:
        logger.error(f"❌ ЮKassa: не удалось получить платёж {yookassa_id} по API")
        return

    if payment_object.get("status") != "succeeded":
        logger.error(f"❌ ЮKassa: платёж {yookassa_id} не в статусе succeeded")
        return

    metadata = payment_object.get("metadata", {}) or {}
    user_id_str = metadata.get("user_id")
    plan_type = metadata.get("plan_type")
    action = metadata.get("action", "buy")  # "buy" или "renew"
    sub_id_str = metadata.get("sub_id", "0")
    amount = int(float(payment_object.get("amount", {}).get("value", "0")))

    if not user_id_str or not plan_type:
        logger.error(f"❌ ЮKassa: нет metadata в платеже {yookassa_id}")
        return

    user_telegram_id = int(user_id_str)
    sub_id = int(sub_id_str) if sub_id_str else 0

    # Данные для уведомлений (сохраняем до закрытия сессии)
    result_key = None
    result_sub_id = None
    result_expires = None
    user_username = None
    user_first_name = None
    is_renew = (action == "renew")

    async with async_session() as session:
        # Дубликат?
        dup = await session.execute(
            select(Payment).where(
                Payment.yookassa_payment_id == yookassa_id,
                Payment.status == "confirmed",
            )
        )
        if dup.scalar_one_or_none():
            logger.info(f"⚠️ Платёж {yookassa_id} уже обработан")
            return

        # Пользователь
        user = (await session.execute(
            select(User).where(User.telegram_id == user_telegram_id)
        )).scalar_one_or_none()
        if not user:
            logger.error(f"❌ Пользователь {user_telegram_id} не найден")
            return

        user_username = user.username
        user_first_name = user.first_name

        # Платёж (найти или создать)
        payment = (await session.execute(
            select(Payment).where(Payment.yookassa_payment_id == yookassa_id)
        )).scalar_one_or_none()

        if not payment:
            payment = Payment(
                user_id=user.id,
                amount=amount,
                plan_type=plan_type,
                status="pending",
                yookassa_payment_id=yookassa_id,
            )
            session.add(payment)
            await session.flush()

        if payment.status == "confirmed":
            return

        # === ДЕЙСТВИЕ ===
        if is_renew and sub_id:
            # ПРОДЛЕНИЕ конкретной подписки
            sub = (await session.execute(
                select(Subscription).where(Subscription.id == sub_id)
            )).scalar_one_or_none()

            if sub and sub.user_id == user.id:
                success = await extend_subscription_by_plan(session, sub, plan_type)
                if success:
                    result_key = sub.vless_key
                    result_sub_id = sub.id
                    result_expires = sub.expires_at.strftime("%d.%m.%Y")
                    # months_paid для прогрессивной скидки
                    plan = PLANS.get(plan_type, {})
                    user.months_paid += plan.get("months", 1)
                    logger.info(f"🔄 Подписка #{sub.id} продлена (ЮKassa)")
                else:
                    logger.error(f"❌ Не удалось продлить подписку #{sub_id}")
            else:
                logger.error(f"❌ Подписка #{sub_id} не найдена для user={user_telegram_id}")
        else:
            # ПОКУПКА нового ключа
            subscription = await create_client_for_user(
                session=session, user=user, plan_type=plan_type,
            )
            if subscription:
                result_key = subscription.vless_key
                result_sub_id = subscription.id
                result_expires = subscription.expires_at.strftime("%d.%m.%Y")
                logger.info(f"🔑 Новый ключ #{subscription.id} создан (ЮKassa)")
            else:
                logger.error(f"❌ Не удалось создать ключ для user={user_telegram_id}")

        # Обновляем платёж
        if result_sub_id:
            payment.status = "confirmed"
            payment.confirmed_at = datetime.now(timezone.utc).replace(tzinfo=None)
            payment.subscription_id = result_sub_id
            user.total_paid += amount
            await session.commit()
        else:
            # Ошибка — уведомляем пользователя
            await session.commit()
            bot = request.app.get("bot")
            if bot:
                try:
                    from aiogram.enums import ParseMode
                    await bot.send_message(
                        user_telegram_id,
                        "❌ <b>Ошибка при обработке оплаты.</b>\n\n"
                        "Деньги получены, но ключ не создан.\n"
                        "Свяжитесь с поддержкой.",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception:
                    pass
            return

    # === УВЕДОМЛЕНИЯ ===
    bot = request.app.get("bot")
    if not bot or not result_key:
        return

    try:
        from aiogram.enums import ParseMode
        from utils.messages import payment_confirmed_text, renewal_confirmed_text
        from keyboards.inline import choose_os

        if is_renew:
            text = renewal_confirmed_text(result_key, result_expires)
        else:
            text = payment_confirmed_text(result_key)

        await bot.send_message(
            user_telegram_id, text,
            parse_mode=ParseMode.HTML,
            reply_markup=choose_os(result_sub_id),
        )
    except Exception as e:
        logger.error(f"❌ Ошибка уведомления пользователя: {e}")

    # Админу
    try:
        from aiogram.enums import ParseMode
        plan_label = PLANS.get(plan_type, {}).get("label", plan_type)
        uname = f"@{user_username}" if user_username else f"ID: {user_telegram_id}"
        action_label = "🔄 Продление" if is_renew else "🔑 Новый ключ"

        await bot.send_message(
            ADMIN_ID,
            f"💳 <b>Автоматический платёж ЮKassa</b>\n\n"
            f"👤 {uname} ({user_first_name or '—'})\n"
            f"💰 <b>{amount}₽</b> — {plan_label}\n"
            f"{action_label}\n"
            f"🆔 <code>{yookassa_id}</code>",
            parse_mode=ParseMode.HTML,
        )
    except Exception as e:
        logger.error(f"❌ Ошибка уведомления админа: {e}")

    # Реферральный бонус
    try:
        from handlers.buy import _check_referral_bonus
        async with async_session() as session:
            user = (await session.execute(
                select(User).where(User.telegram_id == user_telegram_id)
            )).scalar_one_or_none()
            if user:
                await _check_referral_bonus(session, user, bot)
    except Exception as e:
        logger.error(f"❌ Реферальный бонус: {e}")

    logger.info(f"✅ ЮKassa: {yookassa_id} — {action} — user={user_telegram_id}")


async def _handle_canceled(payment_object: dict):
    """Отменённый платёж."""
    yookassa_id = payment_object.get("id")
    async with async_session() as session:
        payment = (await session.execute(
            select(Payment).where(Payment.yookassa_payment_id == yookassa_id)
        )).scalar_one_or_none()
        if payment and payment.status == "pending":
            payment.status = "rejected"
            await session.commit()
            logger.info(f"❌ Платёж {yookassa_id} отменён")

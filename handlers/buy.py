"""
Обработчики покупки ключа.
Поток: выбор тарифа → оплата → скриншот → подтверждение админом → выдача ключа.
Продление: если есть активная подписка — продлить существующий ключ.
"""
import logging
from datetime import datetime, timezone

from aiogram import Router, F, Bot
from aiogram.types import CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command
from aiogram.enums import ParseMode
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from sqlalchemy import select

from config import PLANS, ADMIN_ID, INSTRUCTION_VIDEO
from database.db import async_session
from database.models import User, Payment, Subscription, Referral
from api.server_manager import (
    calculate_price, create_client_for_user,
    extend_subscription, extend_subscription_by_plan,
)
from keyboards.inline import (
    buy_plans, choose_os, back_to_menu,
    after_screenshot,
)
from utils.messages import (
    buy_plans_text, payment_instructions, PAYMENT_RECEIVED,
    payment_confirmed_text, renewal_confirmed_text,
    PAYMENT_REJECTED, os_instruction,
    admin_payment_notification, NO_SERVERS, REFERRAL_BONUS_EARNED,
)
from utils.media_cache import get_cached_video, cache_file_id
from handlers.start import safe_edit_or_send, safe_callback_answer

logger = logging.getLogger(__name__)
router = Router()


class PaymentStates(StatesGroup):
    """FSM-состояния для процесса оплаты."""
    waiting_screenshot = State()


@router.callback_query(F.data == "buy_trial")
async def cb_buy_trial(callback: CallbackQuery, state: FSMContext, bot: Bot):
    """Пользователь забрал пробный период."""
    await safe_callback_answer(callback)
    await state.clear()
    
    plan_type = "trial"

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()
        if not user:
            return
            
        # Проверяем ещё раз: точно ли у него нет никаких подписок?
        total_subs = await session.execute(
            select(Subscription).where(
                Subscription.user_id == user.id,
            )
        )
        has_trial = total_subs.scalars().first() is None
        
        if not has_trial:
            await callback.answer("У вас уже был ключ!", show_alert=True)
            return

        # Создаём ключ на 2 дня
        subscription = await create_client_for_user(
            session=session, user=user, plan_type=plan_type
        )
        
        if subscription:
            result_key = subscription.vless_key
            result_sub_id = subscription.id
            result_expires = subscription.expires_at.strftime("%d.%m.%Y")
            logger.info(f"🎁 Пробный ключ #{subscription.id} выдан")

            text = payment_confirmed_text(result_key)
            await safe_edit_or_send(
                callback, text, choose_os(result_sub_id)
            )
            
            # Админу
            plan_label = PLANS.get(plan_type, {}).get("label", plan_type)
            uname = f"@{user.username}" if user.username else f"ID: {user.telegram_id}"
            await bot.send_message(
                ADMIN_ID,
                f"🎁 <b>Выдан пробный ключ!</b>\n\n"
                f"👤 {uname} ({user.first_name or '—'})\n"
                f"Тариф: {plan_label}\n",
                parse_mode=ParseMode.HTML,
            )
        else:
            await safe_edit_or_send(callback, "❌ <b>Ошибка при создании ключа.</b>\nОбратитесь в поддержку.", back_to_menu())


@router.callback_query(F.data == "buy")
async def cb_buy(callback: CallbackQuery, state: FSMContext):
    """Показывает тарифные планы (покупка нового ключа — базовая цена)."""
    await safe_callback_answer(callback)
    await state.clear()

    # Покупка = всегда базовая цена (months_paid=0)
    text = buy_plans_text(0)
    text += (
        "\n\n💡 <i>Уже есть ключ? Продлите его через\n"
        "«📋 Мои ключи» → «🔄 Продлить» и получите\n"
        "прогрессивную скидку!</i>"
    )
    await safe_edit_or_send(callback, text, buy_plans(0))


@router.callback_query(F.data.startswith("plan:"))
async def cb_select_plan(callback: CallbackQuery, state: FSMContext):
    """Пользователь выбрал тарифный план (покупка — базовая цена) -> сразу создаем платеж."""
    await safe_callback_answer(callback)
    plan_type = callback.data.split(":")[1]

    if plan_type not in PLANS:
        return

    # Покупка = базовая цена (months_paid=0)
    amount = calculate_price(plan_type, 0)
    plan_label = PLANS[plan_type]["label"]

    # === ЮKassa ===
    from api.yookassa_client import create_payment
    from config import YOOKASSA_SHOP_ID

    if YOOKASSA_SHOP_ID:
        payment_result = await create_payment(
            amount=amount,
            plan_type=plan_type,
            user_id=callback.from_user.id,
            description=f"FORJ — {plan_label} (новый)",
            action="buy",
        )

        if payment_result:
            async with async_session() as session:
                result = await session.execute(
                    select(User).where(User.telegram_id == callback.from_user.id)
                )
                user = result.scalar_one_or_none()
                if user:
                    payment = Payment(
                        user_id=user.id,
                        amount=amount,
                        plan_type=plan_type,
                        status="pending",
                        yookassa_payment_id=payment_result["payment_id"],
                    )
                    session.add(payment)
                    await session.commit()

            from keyboards.inline import payment_link_keyboard
            text = payment_instructions(amount, plan_label)
            await safe_edit_or_send(
                callback, text,
                payment_link_keyboard(
                    payment_result["confirmation_url"],
                    payment_result["payment_id"],
                ),
            )
            return
        else:
            logger.error("ЮKassa: ошибка, fallback на ручную оплату")

    # === Fallback ===
    await state.set_state(PaymentStates.waiting_screenshot)
    await state.update_data(plan_type=plan_type, amount=amount, plan_label=plan_label)
    text = payment_instructions(amount, plan_label)
    text += "\n\n📸 <b>Отправьте скриншот оплаты</b> прямо сюда 👇"
    
    # Чтобы избежать ошибки импорта due to circular dependencies
    from keyboards.inline import back_to_menu
    await safe_edit_or_send(callback, text, back_to_menu())

@router.callback_query(F.data == "cancel_payment")
async def cb_cancel_payment(callback: CallbackQuery, state: FSMContext):
    """Отмена оплаты."""
    await safe_callback_answer(callback, "Оплата отменена")
    await state.clear()

    from keyboards.inline import main_menu
    from utils.messages import WELCOME_BACK
    from handlers.start import get_user_menu_state, send_menu_with_photo

    name = callback.from_user.first_name or "друг"
    text = WELCOME_BACK.format(name=name)
    state_info = await get_user_menu_state(callback.from_user.id)

    # Вместо удаления и отправки фото заново (что вызывает мерцание), 
    # мы просто отправляем текстовое сообщение, если мы уже в текстовом меню.
    # Но так как главное меню должно быть с фото, лучше использовать safe_edit_or_send
    # без фото, либо если очень нужно фото - leave it. Но юзер просил без delete.
    # Так как Telegram не умеет прикреплять фото к текстовому сообщению через edit_text,
    # мы будем просто редактировать текст без фото, чтобы избежать мерцания.
    await safe_edit_or_send(
        callback, text, main_menu(**state_info)
    )


@router.message(PaymentStates.waiting_screenshot, F.photo)
async def receive_screenshot(message: Message, state: FSMContext, bot: Bot):
    """Получение скриншота оплаты."""
    data = await state.get_data()
    plan_type = data.get("plan_type")
    amount = data.get("amount")
    plan_label = data.get("plan_label")

    if not plan_type:
        await state.clear()
        return

    # Получаем файл
    photo = message.photo[-1]  # Самое большое разрешение
    file_id = photo.file_id

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()
        if not user:
            return

        # Создаём запись платежа
        payment = Payment(
            user_id=user.id,
            amount=amount,
            plan_type=plan_type,
            status="pending",
            screenshot_file_id=file_id,
        )
        session.add(payment)
        await session.commit()
        await session.refresh(payment)
        payment_id = payment.id

    await state.clear()

    # Удаляем сообщение пользователя
    try:
        await message.delete()
    except Exception:
        pass

    # Уведомляем пользователя
    await message.answer(
        PAYMENT_RECEIVED,
        parse_mode=ParseMode.HTML,
        reply_markup=after_screenshot(),
    )

    # Уведомляем админа
    admin_text = admin_payment_notification(user, payment, plan_label)
    from keyboards.inline import admin_payment_actions
    try:
        # Отправляем фото со скриншотом админу
        await bot.send_photo(
            ADMIN_ID,
            photo=file_id,
            caption=admin_text,
            parse_mode=ParseMode.HTML,
            reply_markup=admin_payment_actions(payment_id),
        )
    except Exception as e:
        logger.error(f"Ошибка уведомления админа: {e}")


@router.message(PaymentStates.waiting_screenshot)
async def receive_non_photo(message: Message):
    """Пользователь отправил не фото."""
    try:
        await message.delete()
    except Exception:
        pass
    msg = await message.answer(
        "📸 Пожалуйста, отправьте <b>скриншот</b> (фото) чека оплаты.",
        parse_mode=ParseMode.HTML,
    )
    # Автоудаление через 5 секунд
    import asyncio
    await asyncio.sleep(5)
    try:
        await msg.delete()
    except Exception:
        pass


# ─── Подтверждение/отклонение платежа админом ────────────────

@router.callback_query(F.data.startswith("admin:confirm:"))
async def admin_confirm_payment(callback: CallbackQuery, bot: Bot):
    """Админ подтверждает платёж."""
    if callback.from_user.id != ADMIN_ID:
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return

    payment_id = int(callback.data.split(":")[2])
    await safe_callback_answer(callback, "✅ Подтверждаю...")

    async with async_session() as session:
        result = await session.execute(
            select(Payment).where(Payment.id == payment_id)
        )
        payment = result.scalar_one_or_none()
        if not payment or payment.status != "pending":
            await safe_callback_answer(callback, "Платёж уже обработан", show_alert=True)
            return

        # Получаем пользователя
        user_result = await session.execute(
            select(User).where(User.id == payment.user_id)
        )
        user = user_result.scalar_one_or_none()
        if not user:
            return

        # === ВСЕГДА СОЗДАЁМ НОВЫЙ КЛЮЧ ===
        # (Продление через отдельный флоу "Мои ключи")
        subscription = await create_client_for_user(
            session=session,
            user=user,
            plan_type=payment.plan_type,
        )

        if not subscription:
            await callback.message.edit_caption(
                caption=callback.message.caption + "\n\n❌ <b>Ошибка создания ключа!</b>\nНет доступных серверов.",
                parse_mode=ParseMode.HTML,
            )
            return

        # Обновляем платёж
        payment.status = "confirmed"
        payment.confirmed_by = callback.from_user.id
        payment.confirmed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        payment.subscription_id = subscription.id
        user.total_paid += payment.amount

        # Обновляем months_paid
        plan = PLANS.get(payment.plan_type, {})
        user.months_paid += plan.get("months", 1)

        await session.commit()

        # Проверяем реферальный бонус
        await _check_referral_bonus(session, user, bot)

    # Обновляем сообщение админа
    try:
        await callback.message.edit_caption(
            caption=callback.message.caption + "\n\n✅ <b>Подтверждено!</b> Ключ выдан.",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass

    # Уведомляем пользователя
    try:
        text = payment_confirmed_text(subscription.vless_key)
        await bot.send_message(
            user.telegram_id,
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=choose_os(subscription.id),
        )
    except Exception as e:
        logger.error(f"Ошибка уведомления пользователя: {e}")


@router.callback_query(F.data.startswith("admin:reject:"))
async def admin_reject_payment(callback: CallbackQuery, bot: Bot):
    """Админ отклоняет платёж."""
    if callback.from_user.id != ADMIN_ID:
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return

    payment_id = int(callback.data.split(":")[2])
    await safe_callback_answer(callback, "❌ Отклоняю...")

    async with async_session() as session:
        result = await session.execute(
            select(Payment).where(Payment.id == payment_id)
        )
        payment = result.scalar_one_or_none()
        if not payment or payment.status != "pending":
            await safe_callback_answer(callback, "Платёж уже обработан", show_alert=True)
            return

        user_result = await session.execute(
            select(User).where(User.id == payment.user_id)
        )
        user = user_result.scalar_one_or_none()

        payment.status = "rejected"
        payment.confirmed_by = callback.from_user.id
        payment.confirmed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()

    # Обновляем сообщение админа
    try:
        await callback.message.edit_caption(
            caption=callback.message.caption + "\n\n❌ <b>Отклонено.</b>",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass

    # Уведомляем пользователя
    if user:
        try:
            await bot.send_message(
                user.telegram_id,
                PAYMENT_REJECTED,
                parse_mode=ParseMode.HTML,
                reply_markup=back_to_menu(),
            )
        except Exception:
            pass


# ─── Выбор ОС и инструкция ──────────────────────────────────

@router.callback_query(F.data.startswith("instruction:"))
async def cb_instruction(callback: CallbackQuery):
    """Показывает выбор ОС для инструкции."""
    await safe_callback_answer(callback)
    sub_id = int(callback.data.split(":")[1])

    # Получаем ключ чтобы показать его вместе с выбором ОС
    async with async_session() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.id == sub_id)
        )
        sub = result.scalar_one_or_none()

    if not sub:
        await safe_edit_or_send(callback, "❌ Подписка не найдена.", back_to_menu())
        return

    text = (
        "📱 <b>Выберите вашу систему</b>\n\n"
        "Мы покажем пошаговую инструкцию\n"
        "для настройки VPN на вашем устройстве.\n\n"
        "━━━━━━ <b>Ваш ключ</b> ━━━━━━\n\n"
        "👇 <i>нажмите на текст ниже, чтобы скопировать</i>\n\n"
        f"<code>{sub.vless_key}</code>"
    )
    await safe_edit_or_send(callback, text, choose_os(sub_id))


@router.callback_query(F.data.startswith("os:"))
async def cb_os_instruction(callback: CallbackQuery, bot: Bot):
    """Показывает инструкцию для выбранной ОС + видео для iOS/Android."""
    await safe_callback_answer(callback)
    parts = callback.data.split(":")
    sub_id = int(parts[1])
    os_type = parts[2]

    # Получаем ключ
    async with async_session() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.id == sub_id)
        )
        sub = result.scalar_one_or_none()

    if not sub:
        await safe_edit_or_send(
            callback,
            "❌ Подписка не найдена.",
            back_to_menu(),
        )
        return

    # Передаём ключ в инструкцию — он покажется если подписка активна
    vless_key = sub.vless_key if sub.is_active else None
    text = os_instruction(os_type, vless_key=vless_key)

    # Чтобы избежать мерцания от delete(), используем update.
    # Но если мы должны прислать видео — это придётся сделать новым сообщением,
    # так как edit_text не поддерживает прикрепление видео.
    
    # Редактируем текущее сообщение на инструкцию
    await safe_edit_or_send(callback, text, back_to_menu())

    # Для iOS и Android — отправляем видео-инструкцию отдельным сообщением, не удаляя старое
    if os_type in ("ios", "android"):
        # Затем видео
        video = get_cached_video(INSTRUCTION_VIDEO)
        if video is not None:
            try:
                msg = await bot.send_video(
                    callback.message.chat.id,
                    video=video,
                    caption="📹 <b>Видео-инструкция по настройке</b>",
                    parse_mode=ParseMode.HTML,
                    reply_markup=back_to_menu(),
                )
                # Кэшируем file_id
                if msg.video:
                    cache_file_id(INSTRUCTION_VIDEO, msg.video.file_id)
            except Exception as e:
                logger.warning(f"Не удалось отправить видео: {e}")
    else:
        pass


# ─── Продление подписки ─────────────────────────────────────

@router.callback_query(F.data.startswith("renew:"))
async def cb_renew(callback: CallbackQuery):
    """Продление подписки — показывает тарифы с прогрессивной скидкой."""
    await safe_callback_answer(callback)
    sub_id = int(callback.data.split(":")[1])

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()
        months_paid = user.months_paid if user else 0

    text = "🔄 <b>Продление подписки</b>\n\n" + buy_plans_text(months_paid)
    # Кнопки продления с sub_id
    from keyboards.inline import renew_plans_keyboard
    await safe_edit_or_send(callback, text, renew_plans_keyboard(sub_id, months_paid))


@router.callback_query(F.data.startswith("renew_pay:"))
async def cb_renew_pay(callback: CallbackQuery):
    """Продление: пользователь выбрал план → создаём платёж ЮKassa."""
    await safe_callback_answer(callback)
    # renew_pay:SUB_ID:PLAN_TYPE
    parts = callback.data.split(":")
    sub_id = int(parts[1])
    plan_type = parts[2]

    if plan_type not in PLANS:
        return

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()
        if not user:
            return
        months_paid = user.months_paid
        
        # Получаем подписку чтобы проверить, не trial ли это
        sub_result = await session.execute(
            select(Subscription).where(Subscription.id == sub_id, Subscription.user_id == user.id)
        )
        sub = sub_result.scalar_one_or_none()
        is_trial_renewal = sub and sub.plan_type == "trial"

    # Прогрессивная цена
    amount = calculate_price(plan_type, months_paid)
    
    # Скидка 5% за продление пробного периода в течение срока
    if is_trial_renewal:
        amount = int(amount * 0.95)
        
    plan_label = PLANS[plan_type]["label"]

    from api.yookassa_client import create_payment
    from config import YOOKASSA_SHOP_ID

    if YOOKASSA_SHOP_ID:
        payment_result = await create_payment(
            amount=amount,
            plan_type=plan_type,
            user_id=callback.from_user.id,
            description=f"FORJ — продление {plan_label}",
            action="renew",
            sub_id=sub_id,
        )

        if payment_result:
            async with async_session() as session:
                result = await session.execute(
                    select(User).where(User.telegram_id == callback.from_user.id)
                )
                user = result.scalar_one_or_none()
                if user:
                    payment = Payment(
                        user_id=user.id,
                        amount=amount,
                        plan_type=plan_type,
                        status="pending",
                        yookassa_payment_id=payment_result["payment_id"],
                    )
                    session.add(payment)
                    await session.commit()

            from keyboards.inline import payment_link_keyboard
            text = (
                f"🔄 <b>Продление: {plan_label}</b>\n\n"
                f"Сумма: <b>{amount}₽</b>\n\n"
                "Нажмите кнопку для оплаты.\n"
                "💡 <i>СБП и банковская карта.</i>\n\n"
                "✅ <i>Подписка будет продлена сразу после оплаты.</i>"
            )
            await safe_edit_or_send(
                callback, text,
                payment_link_keyboard(
                    payment_result["confirmation_url"],
                    payment_result["payment_id"],
                ),
            )
            return

    await safe_edit_or_send(
        callback,
        "❌ Не удалось создать платёж. Попробуйте позже.",
        back_to_menu(),
    )


# ─── Покупка со скидкой для триальных пользователей ──────────

@router.callback_query(F.data.startswith("trial_buy:"))
async def cb_trial_buy(callback: CallbackQuery, state: FSMContext):
    """Покупка со скидкой 5% для бывших триальных пользователей."""
    await safe_callback_answer(callback)
    plan_type = callback.data.split(":")[1]

    if plan_type not in PLANS:
        return

    from config import TRIAL_DISCOUNT

    # Цена со скидкой 5%
    base_price = calculate_price(plan_type, 0)
    amount = int(base_price * (1 - TRIAL_DISCOUNT))
    plan_label = PLANS[plan_type]["label"]

    # === ЮKassa ===
    from api.yookassa_client import create_payment
    from config import YOOKASSA_SHOP_ID

    if YOOKASSA_SHOP_ID:
        payment_result = await create_payment(
            amount=amount,
            plan_type=plan_type,
            user_id=callback.from_user.id,
            description=f"FORJ — {plan_label} (скидка после пробного)",
            action="buy",
        )

        if payment_result:
            async with async_session() as session:
                result = await session.execute(
                    select(User).where(User.telegram_id == callback.from_user.id)
                )
                user = result.scalar_one_or_none()
                if user:
                    payment = Payment(
                        user_id=user.id,
                        amount=amount,
                        plan_type=plan_type,
                        status="pending",
                        yookassa_payment_id=payment_result["payment_id"],
                    )
                    session.add(payment)
                    await session.commit()

            from keyboards.inline import payment_link_keyboard
            text = (
                f"🎁 <b>Оплата со скидкой: {plan_label}</b>\n\n"
                f"Сумма: <b>{amount}₽</b> "
                f"<s>{base_price}₽</s>\n\n"
                "Нажмите кнопку для оплаты.\n"
                "💡 <i>СБП и банковская карта.</i>\n\n"
                "✅ <i>Ключ будет выдан сразу после оплаты.</i>"
            )
            await safe_edit_or_send(
                callback, text,
                payment_link_keyboard(
                    payment_result["confirmation_url"],
                    payment_result["payment_id"],
                ),
            )
            return

    await safe_edit_or_send(
        callback,
        "❌ Не удалось создать платёж. Попробуйте позже.",
        back_to_menu(),
    )


# ─── Реферальный бонус ──────────────────────────────────────

async def _check_referral_bonus(session, user: User, bot: Bot):
    """
    Реферальный бонус:
    - Реферер (пригласивший): +14 дней
    - Приглашённый: +7 дней
    Оба бонуса начисляются после первой оплаты приглашённого.
    """
    from config import REFERRAL_BONUS_DAYS, REFERRAL_BONUS_DAYS_REFERRED

    if not user.referred_by:
        return

    # Находим реферальную связь
    result = await session.execute(
        select(Referral).where(
            Referral.referred_id == user.id,
            Referral.bonus_granted == False,
        )
    )
    referral = result.scalar_one_or_none()
    if not referral:
        return

    # Помечаем друга как оплаченного
    referral.referred_paid = True

    # Находим реферера
    referrer_result = await session.execute(
        select(User).where(User.id == referral.referrer_id)
    )
    referrer = referrer_result.scalar_one_or_none()
    if not referrer:
        await session.commit()
        return

    # Ищем активную подписку реферера
    sub_result = await session.execute(
        select(Subscription).where(
            Subscription.user_id == referrer.id,
            Subscription.is_active == True,
        ).order_by(Subscription.expires_at.desc())
    )
    referrer_sub = sub_result.scalar_one_or_none()

    friend_name = user.first_name or user.username or "Друг"

    if referrer_sub:
        # ═══ У реферера ЕСТЬ подписка → продлить на 14 дней ═══
        success = await extend_subscription(session, referrer_sub, REFERRAL_BONUS_DAYS)
        if success:
            referral.bonus_granted = True
            await session.commit()

            try:
                await bot.send_message(
                    referrer.telegram_id,
                    f"🎉 <b>Реферальный бонус начислен!</b>\n\n"
                    f"Ваш друг <b>{friend_name}</b> оплатил подписку!\n\n"
                    f"✅ Ваша подписка продлена на <b>{REFERRAL_BONUS_DAYS} дней</b>\n"
                    f"📅 Новая дата: <b>{referrer_sub.expires_at.strftime('%d.%m.%Y')}</b>\n\n"
                    f"Приглашайте ещё друзей — каждый друг = +2 недели! 🎁",
                    parse_mode=ParseMode.HTML,
                    reply_markup=choose_os(referrer_sub.id),
                )
            except Exception as e:
                logger.error(f"Ошибка уведомления реферера: {e}")

            logger.info(
                f"🎁 Реферальный бонус: {referrer.telegram_id} +{REFERRAL_BONUS_DAYS} дней"
            )
    else:
        # ═══ У реферера НЕТ подписки → СОЗДАТЬ бесплатный ключ на 14 дней ═══
        from api.server_manager import create_free_referral_key

        new_sub = await create_free_referral_key(
            session=session,
            user=referrer,
            days=REFERRAL_BONUS_DAYS,
        )

        if new_sub:
            referral.bonus_granted = True
            await session.commit()

            try:
                await bot.send_message(
                    referrer.telegram_id,
                    f"🎉 <b>Вы получили бесплатный VPN!</b>\n\n"
                    f"Ваш друг <b>{friend_name}</b> оплатил подписку,\n"
                    f"и вы получаете <b>{REFERRAL_BONUS_DAYS} дней</b>\n"
                    f"бесплатного VPN в подарок! 🎁\n\n"
                    f"📅 Действует до: <b>{new_sub.expires_at.strftime('%d.%m.%Y')}</b>\n\n"
                    f"━━━━━━ <b>Ваш ключ</b> ━━━━━━\n\n"
                    f"👇 <i>нажмите на текст ниже, чтобы скопировать</i>\n\n"
                    f"<code>{new_sub.vless_key}</code>\n\n"
                    f"Выберите систему для настройки 👇",
                    parse_mode=ParseMode.HTML,
                    reply_markup=choose_os(new_sub.id),
                )
            except Exception as e:
                logger.error(f"Ошибка уведомления реферера: {e}")

            logger.info(
                f"🎁 Бесплатный ключ создан для реферера {referrer.telegram_id} "
                f"на {REFERRAL_BONUS_DAYS} дней"
            )
        else:
            # Не удалось создать ключ — сохраняем, попробуем позже
            await session.commit()

            try:
                await bot.send_message(
                    referrer.telegram_id,
                    f"🎉 <b>Ваш друг {friend_name} оплатил подписку!</b>\n\n"
                    f"Вам положено <b>{REFERRAL_BONUS_DAYS} дней</b> бесплатно!\n"
                    f"⏳ Ключ будет создан в ближайшее время.\n\n"
                    f"Если не получите — напишите в поддержку 💬",
                    parse_mode=ParseMode.HTML,
                    reply_markup=back_to_menu(),
                )
            except Exception:
                pass

    # ═══ БОНУС ПРИГЛАШЁННОМУ: +7 дней ═══
    await _grant_referred_bonus(session, referral, user, bot)


async def _grant_referred_bonus(session, referral, user: User, bot: Bot):
    """
    Начисляет бонус приглашённому пользователю (+7 дней)
    после его первой оплаты.
    """
    from config import REFERRAL_BONUS_DAYS_REFERRED
    from api.server_manager import extend_subscription

    if referral.referred_bonus_granted:
        return

    # Ищем активную подписку приглашённого
    sub_result = await session.execute(
        select(Subscription).where(
            Subscription.user_id == user.id,
            Subscription.is_active == True,
        ).order_by(Subscription.expires_at.desc())
    )
    user_sub = sub_result.scalar_one_or_none()

    if not user_sub:
        return

    # Продлеваем подписку приглашённого на 7 дней
    success = await extend_subscription(session, user_sub, REFERRAL_BONUS_DAYS_REFERRED)
    if success:
        referral.referred_bonus_granted = True
        await session.commit()
        await session.refresh(user_sub)  # обновляем expires_at

        new_expiry = user_sub.expires_at.strftime("%d.%m.%Y")
        try:
            await bot.send_message(
                user.telegram_id,
                f"🎁 <b>Бонус за регистрацию по реферальной ссылке!</b>\n\n"
                f"Вам добавлено <b>+{REFERRAL_BONUS_DAYS_REFERRED} дней</b> к подписке!\n"
                f"📅 Новая дата: <b>{new_expiry}</b>\n\n"
                "Спасибо, что пользуетесь FORJ VPN! 🚀",
                parse_mode=ParseMode.HTML,
            )
        except Exception as e:
            logger.warning(f"Не удалось уведомить приглашённого {user.telegram_id}: {e}")

        logger.info(
            f"🎁 Бонус приглашённому: {user.telegram_id} "
            f"+{REFERRAL_BONUS_DAYS_REFERRED} дней"
        )


# ─── Команды (/buy, /instruction) ───────────────────────────


@router.message(Command("buy"))
async def cmd_buy(message: Message):
    """Команда /buy — показывает тарифные планы."""
    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()
        months_paid = user.months_paid if user else 0

    text = buy_plans_text(months_paid)
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=buy_plans(months_paid))


@router.message(Command("instruction"))
async def cmd_instruction(message: Message):
    """Команда /instruction — показывает выбор ОС для инструкции."""
    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()
        if not user:
            await message.answer(
                "❌ Нажмите /start для регистрации.",
                parse_mode=ParseMode.HTML,
            )
            return

        sub_result = await session.execute(
            select(Subscription)
            .where(Subscription.user_id == user.id, Subscription.is_active == True)
            .order_by(Subscription.created_at.desc())
        )
        sub = sub_result.scalars().first()

    if not sub:
        await message.answer(
            "📱 <b>У вас нет активных ключей</b>\n\n"
            "Купите подписку через /buy чтобы получить ключ.",
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_menu(),
        )
        return

    text = (
        "📱 <b>Выберите вашу систему</b>\n\n"
        "Мы покажем пошаговую инструкцию\n"
        "для настройки VPN на вашем устройстве.\n\n"
        "━━━━━━ <b>Ваш ключ</b> ━━━━━━\n\n"
        "👇 <i>нажмите на текст ниже, чтобы скопировать</i>\n\n"
        f"<code>{sub.vless_key}</code>"
    )
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=choose_os(sub.id))

"""
Обработчик /start и главное меню.
Регистрация пользователей, обработка реферальных deep links.
Утилиты: safe_edit_or_send, safe_callback_answer.
"""
import time
import logging
from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery
from aiogram.filters import CommandStart
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy import select

from database.db import async_session
from database.models import User, Referral, Subscription, Payment
from keyboards.inline import main_menu, channel_subscribe_keyboard
from utils.messages import WELCOME, WELCOME_BACK, REFERRAL_FRIEND_WELCOME, CHANNEL_REQUIRED, CHANNEL_NOT_SUBSCRIBED
from utils.helpers import generate_referral_code
from utils.media_cache import get_cached_photo, cache_file_id
from utils.channel_check import is_user_subscribed, get_channel_url
from config import MAIN_PHOTO

logger = logging.getLogger(__name__)
router = Router()

# ─── Дебаунс /start ─────────────────────────────────────────
# Предотвращает дублирование сообщений при быстрых кликах
_start_debounce: dict[int, float] = {}
START_DEBOUNCE_SEC = 5  # игнорировать повторные /start в течение 5 секунд


async def safe_callback_answer(callback: CallbackQuery, text: str = None, show_alert: bool = False):
    """Безопасно отвечает на callback, игнорируя истёкшие запросы."""
    try:
        await callback.answer(text, show_alert=show_alert)
    except TelegramBadRequest:
        pass  # query is too old — пользователь нажал повторно


async def get_or_create_user(telegram_id: int, username: str = None, first_name: str = None, referrer_code: str = None) -> tuple:
    """
    Получает или создаёт пользователя в БД.
    Реферальная логика:
    - Новый пользователь → привязка реферера
    - Существующий БЕЗ оплат и БЕЗ реферера → тоже привязка (дать шанс)
    - Существующий С оплатами или уже с реферером → отклонить
    Returns: (user, is_new, referral_status)
        referral_status: None | "linked" | "already_paid" | "already_referred" | "self" | "invalid"
    """
    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )
        user = result.scalar_one_or_none()

        referral_status = None

        if user is None:
            # ═══ Новый пользователь ═══
            ref_code = generate_referral_code(telegram_id)
            user = User(
                telegram_id=telegram_id,
                username=username,
                first_name=first_name,
                referral_code=ref_code,
            )
            session.add(user)
            await session.flush()

            if referrer_code:
                referral_status = await _try_link_referral(
                    session, user, telegram_id, referrer_code
                )

            await session.commit()
            await session.refresh(user)
            logger.info(f"👤 Новый пользователь: {telegram_id} ({username})")
            return user, True, referral_status
        else:
            # ═══ Существующий пользователь ═══
            if username:
                user.username = username
            if first_name:
                user.first_name = first_name

            if referrer_code:
                # Проверяем: можно ли привязать реферера
                if user.referred_by:
                    # Уже привязан к рефереру
                    referral_status = "already_referred"
                elif user.total_paid and user.total_paid > 0:
                    # Уже оплачивал — нельзя задним числом
                    referral_status = "already_paid"
                else:
                    # Не оплачивал и нет реферера — привязываем!
                    referral_status = await _try_link_referral(
                        session, user, telegram_id, referrer_code
                    )

            await session.commit()
            return user, False, referral_status


async def _try_link_referral(session, user: User, telegram_id: int, referrer_code: str) -> str:
    """
    Пытается привязать реферера к пользователю.
    Возвращает статус: "linked" | "invalid" | "self"
    """
    referrer_result = await session.execute(
        select(User).where(User.referral_code == referrer_code)
    )
    referrer = referrer_result.scalar_one_or_none()

    if not referrer:
        return "invalid"
    if referrer.telegram_id == telegram_id:
        return "self"

    # Проверяем: не существует ли уже связь
    existing = await session.execute(
        select(Referral).where(Referral.referred_id == user.id)
    )
    if existing.scalar_one_or_none():
        return "already_referred"

    user.referred_by = referrer.id
    ref = Referral(
        referrer_id=referrer.id,
        referred_id=user.id,
    )
    session.add(ref)
    logger.info(f"🎁 Реферальная связь: {referrer.telegram_id} → {telegram_id}")
    return "linked"


async def get_user_menu_state(telegram_id: int) -> dict:
    """Получает состояние пользователя для динамического меню."""
    async with async_session() as session:
        user_sub_query = select(User.id).where(User.telegram_id == telegram_id).scalar_subquery()
        
        # Есть ли активная подписка?
        sub_result = await session.execute(
            select(Subscription).where(
                Subscription.user_id == user_sub_query,
                Subscription.is_active == True,
            )
        )
        has_subscription = sub_result.scalars().first() is not None

        # Был ли вообще когда-либо создан ключ? (Для проверки триала)
        total_subs = await session.execute(
            select(Subscription).where(
                Subscription.user_id == user_sub_query,
            )
        )
        has_trial = total_subs.scalars().first() is None

    return {"has_subscription": has_subscription, "has_trial": has_trial}


async def safe_edit_or_send(callback_or_message, text: str, reply_markup=None):
    """Безопасно редактирует или отправляет сообщение."""
    if isinstance(callback_or_message, CallbackQuery):
        try:
            await callback_or_message.message.edit_text(
                text, parse_mode=ParseMode.HTML, reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
        except Exception:
            try:
                await callback_or_message.message.delete()
            except Exception:
                pass
            await callback_or_message.message.answer(
                text, parse_mode=ParseMode.HTML, reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
    elif isinstance(callback_or_message, Message):
        try:
            await callback_or_message.delete()
        except Exception:
            pass
        await callback_or_message.answer(
            text, parse_mode=ParseMode.HTML, reply_markup=reply_markup,
            disable_web_page_preview=True,
        )


async def send_menu_with_photo(bot: Bot, chat_id: int, text: str, reply_markup=None):
    """Отправляет главное меню с фото main.jpg."""
    photo = get_cached_photo(MAIN_PHOTO)
    if photo is not None:
        try:
            msg = await bot.send_photo(
                chat_id,
                photo=photo,
                caption=text,
                parse_mode=ParseMode.HTML,
                reply_markup=reply_markup,
            )
            # Кэшируем file_id после первой отправки
            if msg.photo:
                cache_file_id(MAIN_PHOTO, msg.photo[-1].file_id)
            return
        except Exception as e:
            logger.warning(f"Не удалось отправить фото: {e}")

    # Фолбэк: отправляем без фото
    await bot.send_message(
        chat_id,
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=reply_markup,
        disable_web_page_preview=True,
    )


@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot):
    """Обработка команды /start с опциональным реферальным кодом."""
    user_id = message.from_user.id

    # ═══ Дебаунс: игнорируем повторные /start в течение 5 секунд ═══
    now = time.time()
    last_start = _start_debounce.get(user_id, 0)
    if now - last_start < START_DEBOUNCE_SEC:
        try:
            await message.delete()
        except Exception:
            pass
        return
    _start_debounce[user_id] = now

    # ═══ Парсим реферальный код ═══
    args = message.text.split()
    referrer_code = None
    if len(args) > 1 and args[1].startswith("ref_"):
        referrer_code = args[1].replace("ref_", "")

    user, is_new, referral_status = await get_or_create_user(
        telegram_id=user_id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
        referrer_code=referrer_code,
    )

    # ═══ Формируем текст ═══
    text = WELCOME

    if referral_status == "linked":
        text = (
            "🎉 <b>Добро пожаловать!</b>\n\n"
            "Вас пригласил друг! После оплаты первой\n"
            "подписки ваш друг получит <b>+14 дней</b>,\n"
            "а вы — <b>+7 дней</b> бесплатно! 🎁\n\n"
            "━━━━━━━━━━━━━━━━━━━━━\n\n"
        ) + WELCOME

    elif referral_status == "already_referred":
        text = (
            "👋 <b>С возвращением!</b>\n\n"
            "✅ Вы уже привязаны к рефереру.\n"
            "Бонусы будут начислены после первой оплаты!\n\n"
            "━━━━━━━━━━━━━━━━━━━━━\n\n"
        ) + WELCOME

    elif referral_status == "already_paid":
        text = (
            "👋 <b>С возвращением!</b>\n\n"
            "⚠️ Реферальная ссылка работает только\n"
            "до первой оплаты.\n\n"
            "Но вы можете пригласить друзей сами\n"
            "и получить <b>+14 дней</b> бесплатно! 🎁\n\n"
            "━━━━━━━━━━━━━━━━━━━━━\n"
        )

    elif referral_status == "self":
        text = (
            "😅 <b>Это ваша собственная ссылка!</b>\n\n"
            "Отправьте её другу — и вы оба получите\n"
            "бонус! 🎁\n\n"
            "━━━━━━━━━━━━━━━━━━━━━\n\n"
        ) + WELCOME

    # ═══ Проверяем подписку на канал ═══
    if not await is_user_subscribed(bot, user_id):
        await message.answer(
            CHANNEL_REQUIRED,
            parse_mode=ParseMode.HTML,
            reply_markup=channel_subscribe_keyboard(get_channel_url()),
        )
        return

    # ═══ Отправляем меню с фото ═══
    state = await get_user_menu_state(user_id)
    menu_kb = main_menu(has_subscription=state["has_subscription"], has_trial=state["has_trial"])
    await send_menu_with_photo(bot, message.chat.id, text, menu_kb)


@router.callback_query(F.data == "menu")
async def cb_menu(callback: CallbackQuery, bot: Bot):
    """Возврат в главное меню."""
    await safe_callback_answer(callback)

    # Проверяем подписку на канал
    if not await is_user_subscribed(bot, callback.from_user.id):
        await safe_edit_or_send(
            callback,
            CHANNEL_REQUIRED,
            channel_subscribe_keyboard(get_channel_url()),
        )
        return

    user, _, _ = await get_or_create_user(
        telegram_id=callback.from_user.id,
        username=callback.from_user.username,
        first_name=callback.from_user.first_name,
    )

    name = callback.from_user.first_name or "друг"
    text = WELCOME_BACK.format(name=name)

    state = await get_user_menu_state(callback.from_user.id)
    menu_kb = main_menu(has_subscription=state["has_subscription"], has_trial=state["has_trial"])

    # Удаляем предыдущее сообщение и отправляем новое с фото
    try:
        await callback.message.delete()
    except Exception:
        pass

    await send_menu_with_photo(bot, callback.message.chat.id, text, menu_kb)


@router.callback_query(F.data == "check_sub")
async def cb_check_sub(callback: CallbackQuery, bot: Bot):
    """Повторная проверка подписки на канал."""
    if await is_user_subscribed(bot, callback.from_user.id):
        await safe_callback_answer(callback, "✅ Спасибо за подписку!")

        user, _, _ = await get_or_create_user(
            telegram_id=callback.from_user.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )

        state = await get_user_menu_state(callback.from_user.id)
        menu_kb = main_menu(has_subscription=state["has_subscription"], has_trial=state["has_trial"])

        try:
            await callback.message.delete()
        except Exception:
            pass

        await send_menu_with_photo(bot, callback.message.chat.id, WELCOME, menu_kb)
    else:
        await safe_callback_answer(callback, "❌ Вы ещё не подписаны!", show_alert=True)
        await safe_edit_or_send(
            callback,
            CHANNEL_NOT_SUBSCRIBED,
            channel_subscribe_keyboard(get_channel_url()),
        )

"""
Реферальная программа — ссылки, статистика, условия.
"""
import logging
from aiogram import Router, F, Bot
from aiogram.types import CallbackQuery, Message
from aiogram.filters import Command
from aiogram.enums import ParseMode
from sqlalchemy import select, func

from database.db import async_session
from database.models import User, Referral
from keyboards.inline import referral_menu, back_to_menu
from utils.messages import referral_info
from handlers.start import safe_edit_or_send, safe_callback_answer

logger = logging.getLogger(__name__)
router = Router()


async def _get_referral_stats(session, user_id: int) -> dict:
    """Получает статистику рефералов пользователя."""
    # Всего приглашённых
    invited_result = await session.execute(
        select(func.count()).where(Referral.referrer_id == user_id)
    )
    invited = invited_result.scalar() or 0

    # Оплатили
    paid_result = await session.execute(
        select(func.count()).where(
            Referral.referrer_id == user_id,
            Referral.referred_paid == True,
        )
    )
    paid = paid_result.scalar() or 0

    # Получено бонусов
    bonuses_result = await session.execute(
        select(func.count()).where(
            Referral.referrer_id == user_id,
            Referral.bonus_granted == True,
        )
    )
    bonuses = bonuses_result.scalar() or 0

    return {"invited": invited, "paid": paid, "bonuses": bonuses}


@router.callback_query(F.data == "referral")
async def cb_referral(callback: CallbackQuery, bot: Bot):
    """Показывает реферальную программу."""
    await safe_callback_answer(callback)

    bot_info = await bot.get_me()
    bot_username = bot_info.username

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()

        if not user:
            await safe_edit_or_send(callback, "❌ Ошибка. Нажмите /start.", back_to_menu())
            return

        stats = await _get_referral_stats(session, user.id)

    text = referral_info(user.referral_code, bot_username, stats)
    await safe_edit_or_send(callback, text, referral_menu())


@router.callback_query(F.data == "ref_copy")
async def cb_ref_copy(callback: CallbackQuery, bot: Bot):
    """Копирование реферальной ссылки (показываем отдельно)."""
    bot_info = await bot.get_me()
    bot_username = bot_info.username

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()

    if not user:
        await safe_callback_answer(callback, "❌ Ошибка", show_alert=True)
        return

    link = f"https://t.me/{bot_username}?start=ref_{user.referral_code}"
    await safe_callback_answer(callback, f"Ссылка: {link}", show_alert=True)


@router.callback_query(F.data == "ref_stats")
async def cb_ref_stats(callback: CallbackQuery, bot: Bot):
    """Показывает подробную статистику рефералов."""
    await safe_callback_answer(callback)

    bot_info = await bot.get_me()
    bot_username = bot_info.username

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()
        if not user:
            return

        stats = await _get_referral_stats(session, user.id)

        # Получаем список приглашённых
        refs_result = await session.execute(
            select(Referral).where(Referral.referrer_id == user.id)
        )
        refs = refs_result.scalars().all()

    text = referral_info(user.referral_code, bot_username, stats)

    if refs:
        text += "\n\n👥 <b>Приглашённые друзья:</b>\n\n"
        for ref in refs:
            # Получаем данные друга
            async with async_session() as session:
                friend_result = await session.execute(
                    select(User).where(User.id == ref.referred_id)
                )
                friend = friend_result.scalar_one_or_none()

            if friend:
                paid_icon = "✅" if ref.referred_paid else "⏳"
                bonus_icon = "🎁" if ref.bonus_granted else ""
                name = friend.first_name or friend.username or f"ID:{friend.telegram_id}"
                text += f"  {paid_icon} {name} {bonus_icon}\n"

    await safe_edit_or_send(callback, text, referral_menu())


@router.message(Command("referral"))
async def cmd_referral(message: Message, bot: Bot):
    """Команда /referral — реферальная программа."""
    bot_info = await bot.get_me()
    bot_username = bot_info.username

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()

        if not user:
            await message.answer("❌ Нажмите /start для регистрации.", parse_mode=ParseMode.HTML)
            return

        stats = await _get_referral_stats(session, user.id)

    text = referral_info(user.referral_code, bot_username, stats)
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=referral_menu())

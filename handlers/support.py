"""
Поддержка — FAQ и написание в поддержку.
"""
import logging
from aiogram import Router, F, Bot
from aiogram.types import CallbackQuery, Message
from aiogram.filters import Command
from aiogram.enums import ParseMode
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from sqlalchemy import select

from config import ADMIN_ID
from database.db import async_session
from database.models import User, SupportTicket
from keyboards.inline import support_menu, support_back, back_to_menu
from utils.messages import SUPPORT_MENU, FAQ_ITEMS, SUPPORT_WRITE, SUPPORT_SENT
from handlers.start import safe_edit_or_send, safe_callback_answer

logger = logging.getLogger(__name__)
router = Router()


class SupportStates(StatesGroup):
    """FSM для поддержки."""
    writing_message = State()


@router.callback_query(F.data == "support")
async def cb_support(callback: CallbackQuery, state: FSMContext):
    """Меню поддержки."""
    await safe_callback_answer(callback)
    await state.clear()
    await safe_edit_or_send(callback, SUPPORT_MENU, support_menu())


@router.callback_query(F.data.startswith("faq:"))
async def cb_faq(callback: CallbackQuery):
    """Ответ на частый вопрос."""
    await safe_callback_answer(callback)
    faq_key = callback.data.split(":")[1]

    text = FAQ_ITEMS.get(faq_key, "❓ Раздел не найден.")
    await safe_edit_or_send(callback, text, support_back())


@router.callback_query(F.data == "support_write")
async def cb_support_write(callback: CallbackQuery, state: FSMContext):
    """Начало написания в поддержку."""
    await safe_callback_answer(callback)
    await state.set_state(SupportStates.writing_message)

    text = SUPPORT_WRITE
    await safe_edit_or_send(callback, text, back_to_menu())


@router.message(SupportStates.writing_message, F.text)
async def receive_support_message(message: Message, state: FSMContext, bot: Bot):
    """Получение сообщения в поддержку."""
    await state.clear()

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()

        if user:
            ticket = SupportTicket(
                user_id=user.id,
                message=message.text,
                message_id=message.message_id,
            )
            session.add(ticket)
            await session.commit()
            await session.refresh(ticket)
            ticket_id = ticket.id
        else:
            ticket_id = 0

    # Удаляем сообщение пользователя
    try:
        await message.delete()
    except Exception:
        pass

    # Уведомляем пользователя
    await message.answer(
        SUPPORT_SENT,
        parse_mode=ParseMode.HTML,
        reply_markup=back_to_menu(),
    )

    # Пересылаем админу
    username = f"@{message.from_user.username}" if message.from_user.username else f"ID: {message.from_user.id}"
    admin_text = (
        f"📩 <b>Новое обращение #{ticket_id}</b>\n\n"
        f"👤 Пользователь: {username}\n"
        f"📋 Имя: {message.from_user.first_name or '—'}\n\n"
        f"💬 <b>Сообщение:</b>\n"
        f"{message.text}\n\n"
        f"<i>Для ответа:</i>\n"
        f"<code>/reply {message.from_user.id} Ваш ответ</code>"
    )
    try:
        await bot.send_message(
            ADMIN_ID,
            admin_text,
            parse_mode=ParseMode.HTML,
        )
    except Exception as e:
        logger.error(f"Ошибка отправки тикета админу: {e}")


@router.message(SupportStates.writing_message)
async def receive_support_non_text(message: Message):
    """Если в поддержке отправили не текст."""
    try:
        await message.delete()
    except Exception:
        pass
    msg = await message.answer(
        "✍️ Пожалуйста, отправьте <b>текстовое</b> сообщение.",
        parse_mode=ParseMode.HTML,
    )
    import asyncio
    await asyncio.sleep(4)
    try:
        await msg.delete()
    except Exception:
        pass


@router.message(Command("support"))
async def cmd_support(message: Message, state: FSMContext):
    """Команда /support — меню поддержки."""
    await state.clear()
    await message.answer(SUPPORT_MENU, parse_mode=ParseMode.HTML, reply_markup=support_menu())


@router.message(Command("help"))
async def cmd_help(message: Message):
    """Команда /help — помощь по боту."""
    text = (
        "❓ <b>Помощь по FORJ VPN</b>\n\n"
        "📌 <b>Основные команды:</b>\n\n"
        "/start — 🏠 Главное меню\n"
        "/buy — 🛒 Купить VPN\n"
        "/mykey — 🔑 Мои ключи\n"
        "/instruction — 📱 Инструкция\n"
        "/referral — 👥 Реферальная программа\n"
        "/support — 💬 Поддержка\n\n"
        "━━━━━━━━━━━━━━━━━━━━━\n\n"
        "🎁 <b>Приведи друга</b> — получи <b>+14 дней</b> бесплатно!\n"
        "Друг получает <b>+7 дней</b> к первой подписке.\n\n"
        "📊 <b>Трафик:</b> 50 ГБ/мес\n"
        "📱 <b>Устройства:</b> до 3 одновременно\n\n"
        "По вопросам → /support"
    )
    from keyboards.inline import back_to_menu
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=back_to_menu())

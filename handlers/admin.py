"""
Админ-панель — статистика, управление серверами, ответы на тикеты, рассылка.
"""
import logging
from datetime import datetime, timedelta

from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from sqlalchemy import select, func, and_

from config import ADMIN_ID
from database.db import async_session
from database.models import User, Subscription, Payment, Server, SupportTicket
from keyboards.inline import (
    admin_menu, admin_server_actions, back_to_menu,
)
from utils.messages import ADMIN_MENU, admin_stats_text
from handlers.start import safe_edit_or_send, safe_callback_answer

logger = logging.getLogger(__name__)
router = Router()


class AdminStates(StatesGroup):
    """FSM для админ-действий."""
    broadcast_message = State()
    add_server = State()


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


# ─── /admin команда ─────────────────────────────────────────

@router.message(Command("admin"))
async def cmd_admin(message: Message):
    """Открывает админ-панель."""
    if not is_admin(message.from_user.id):
        return

    try:
        await message.delete()
    except Exception:
        pass

    await message.answer(
        ADMIN_MENU,
        parse_mode=ParseMode.HTML,
        reply_markup=admin_menu(),
    )


# ─── /db и /stats — быстрая статистика ──────────────────────

@router.message(Command("db"))
@router.message(Command("stats"))
async def cmd_db_stats(message: Message):
    """Быстрая статистика БД прямо в Telegram."""
    if not is_admin(message.from_user.id):
        return

    from datetime import timezone
    now = datetime.now(timezone.utc)
    month_ago = now - timedelta(days=30)
    week_ago = now - timedelta(days=7)
    day_ago = now - timedelta(days=1)

    async with async_session() as session:
        # ═══ Пользователи ═══
        total_users = (await session.execute(
            select(func.count()).select_from(User)
        )).scalar() or 0

        new_today = (await session.execute(
            select(func.count()).where(User.created_at >= day_ago)
        )).scalar() or 0

        new_week = (await session.execute(
            select(func.count()).where(User.created_at >= week_ago)
        )).scalar() or 0

        # ═══ Подписки ═══
        active_subs = (await session.execute(
            select(func.count()).where(Subscription.is_active == True)
        )).scalar() or 0

        total_subs = (await session.execute(
            select(func.count()).select_from(Subscription)
        )).scalar() or 0

        # Истекают в ближайшие 3 дня
        expiring_soon = (await session.execute(
            select(func.count()).where(
                and_(
                    Subscription.is_active == True,
                    Subscription.expires_at <= now + timedelta(days=3),
                )
            )
        )).scalar() or 0

        # ═══ Платежи ═══
        pending = (await session.execute(
            select(func.count()).where(Payment.status == "pending")
        )).scalar() or 0

        income_month = (await session.execute(
            select(func.sum(Payment.amount)).where(
                and_(Payment.status == "confirmed", Payment.confirmed_at >= month_ago)
            )
        )).scalar() or 0

        income_total = (await session.execute(
            select(func.sum(Payment.amount)).where(Payment.status == "confirmed")
        )).scalar() or 0

        paid_count = (await session.execute(
            select(func.count()).where(Payment.status == "confirmed")
        )).scalar() or 0

        # ═══ Серверы ═══
        servers = (await session.execute(
            select(Server).order_by(Server.priority.desc())
        )).scalars().all()

        # ═══ Рефералы ═══
        from database.models import Referral
        total_refs = (await session.execute(
            select(func.count()).select_from(Referral)
        )).scalar() or 0

        paid_refs = (await session.execute(
            select(func.count()).where(Referral.referred_paid == True)
        )).scalar() or 0

    # Формируем сообщение
    srv_text = ""
    for s in servers:
        icon = "🟢" if s.is_active else "🔴"
        load = int(s.current_clients / s.max_clients * 100) if s.max_clients else 0
        bar = "█" * (load // 10) + "░" * (10 - load // 10)
        srv_text += f"  {icon} <b>{s.name}</b>\n     {bar} {s.current_clients}/{s.max_clients} ({load}%)\n"

    if not srv_text:
        srv_text = "  Нет серверов\n"

    conversion = round(paid_count / total_users * 100, 1) if total_users else 0

    text = (
        f"📊 <b>Панель статистики</b>\n"
        f"<i>{now.strftime('%d.%m.%Y %H:%M UTC')}</i>\n"
        f"\n"
        f"━━━ 👥 <b>Пользователи</b> ━━━\n"
        f"  Всего: <b>{total_users}</b>\n"
        f"  Новых сегодня: <b>+{new_today}</b>\n"
        f"  Новых за неделю: <b>+{new_week}</b>\n"
        f"\n"
        f"━━━ 🔑 <b>Подписки</b> ━━━\n"
        f"  Активных: <b>{active_subs}</b> / {total_subs}\n"
        f"  ⚠️ Истекают (3 дня): <b>{expiring_soon}</b>\n"
        f"\n"
        f"━━━ 💰 <b>Финансы</b> ━━━\n"
        f"  За месяц: <b>{int(income_month):,}₽</b>\n"
        f"  Всего: <b>{int(income_total):,}₽</b>\n"
        f"  Оплат: <b>{paid_count}</b>\n"
        f"  Ожидают: <b>{pending}</b>\n"
        f"  Конверсия: <b>{conversion}%</b>\n"
        f"\n"
        f"━━━ 👥 <b>Рефералы</b> ━━━\n"
        f"  Приглашений: <b>{total_refs}</b>\n"
        f"  Оплатили: <b>{paid_refs}</b>\n"
        f"\n"
        f"━━━ 🖥️ <b>Серверы</b> ━━━\n"
        f"{srv_text}"
    )

    await message.answer(text, parse_mode=ParseMode.HTML)


# ─── /reply команда для ответа на тикет ─────────────────────

@router.message(Command("reply"))
async def cmd_reply(message: Message, bot: Bot):
    """Ответ на тикет: /reply <user_id> <текст ответа>."""
    if not is_admin(message.from_user.id):
        return

    parts = message.text.split(maxsplit=2)
    if len(parts) < 3:
        await message.reply(
            "Формат: <code>/reply USER_ID текст ответа</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    target_user_id = int(parts[1])
    reply_text = parts[2]

    try:
        await bot.send_message(
            target_user_id,
            f"💬 <b>Ответ поддержки:</b>\n\n{reply_text}",
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_menu(),
        )
        await message.reply("✅ Ответ отправлен!")
    except Exception as e:
        await message.reply(f"❌ Ошибка: {e}")


# ─── Статистика ─────────────────────────────────────────────

@router.callback_query(F.data == "admin:stats")
async def admin_stats(callback: CallbackQuery):
    """Показывает статистику."""
    if not is_admin(callback.from_user.id):
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return
    await safe_callback_answer(callback)

    async with async_session() as session:
        # Всего пользователей
        total_users = (await session.execute(
            select(func.count()).select_from(User)
        )).scalar() or 0

        # Активных подписок
        active_subs = (await session.execute(
            select(func.count()).where(Subscription.is_active == True)
        )).scalar() or 0

        # Ожидающих оплат
        pending = (await session.execute(
            select(func.count()).where(Payment.status == "pending")
        )).scalar() or 0

        # Доход за месяц
        month_ago = datetime.utcnow() - timedelta(days=30)
        monthly = (await session.execute(
            select(func.sum(Payment.amount)).where(
                and_(
                    Payment.status == "confirmed",
                    Payment.confirmed_at >= month_ago,
                )
            )
        )).scalar() or 0

        # Общий доход
        total_income = (await session.execute(
            select(func.sum(Payment.amount)).where(
                Payment.status == "confirmed"
            )
        )).scalar() or 0

        # Серверы
        servers = (await session.execute(
            select(Server).order_by(Server.priority.desc())
        )).scalars().all()

        servers_info = ""
        if servers:
            for s in servers:
                status = "🟢" if s.is_active else "🔴"
                load = int(s.current_clients / s.max_clients * 100) if s.max_clients else 0
                servers_info += (
                    f"  {status} <b>{s.name}</b>: "
                    f"{s.current_clients}/{s.max_clients} "
                    f"({load}%)\n"
                )
        else:
            servers_info = "  Нет серверов"

    stats = {
        "total_users": total_users,
        "active_subs": active_subs,
        "pending_payments": pending,
        "monthly_income": int(monthly),
        "total_income": int(total_income),
        "servers_info": servers_info,
    }

    text = admin_stats_text(stats)
    await safe_edit_or_send(callback, text, admin_menu())


# ─── Ожидающие оплаты ───────────────────────────────────────

@router.callback_query(F.data == "admin:pending")
async def admin_pending(callback: CallbackQuery, bot: Bot):
    """Показывает ожидающие оплаты."""
    if not is_admin(callback.from_user.id):
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return
    await safe_callback_answer(callback)

    async with async_session() as session:
        result = await session.execute(
            select(Payment).where(Payment.status == "pending").order_by(Payment.created_at.desc())
        )
        payments = result.scalars().all()

    if not payments:
        text = (
            "💳 <b>Ожидающие оплаты</b>\n\n"
            "✅ Нет ожидающих платежей."
        )
        await safe_edit_or_send(callback, text, admin_menu())
        return

    text = f"💳 <b>Ожидающие оплаты</b> ({len(payments)})\n\n"
    for p in payments[:10]:  # Показываем максимум 10
        text += (
            f"#{p.id} — {p.amount}₽ — {p.plan_type}\n"
            f"   <i>{p.created_at.strftime('%d.%m %H:%M')}</i>\n\n"
        )

    if len(payments) > 10:
        text += f"<i>...и ещё {len(payments) - 10}</i>\n"

    text += "\n<i>Подтверждение/отклонение — в уведомлениях выше.</i>"
    await safe_edit_or_send(callback, text, admin_menu())


# ─── Серверы ─────────────────────────────────────────────────

@router.callback_query(F.data == "admin:servers")
async def admin_servers(callback: CallbackQuery):
    """Список серверов."""
    if not is_admin(callback.from_user.id):
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return
    await safe_callback_answer(callback)

    async with async_session() as session:
        result = await session.execute(
            select(Server).order_by(Server.priority.desc())
        )
        servers = result.scalars().all()

    if not servers:
        text = (
            "🖥 <b>Серверы</b>\n\n"
            "Нет серверов. Добавьте первый сервер\n"
            "через переменные окружения (.env)\n"
            "и перезапустите бота."
        )
        await safe_edit_or_send(callback, text, admin_menu())
        return

    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

    text = "🖥 <b>Серверы</b>\n\n"
    buttons = []

    for s in servers:
        status = "🟢" if s.is_active else "🔴"
        load = int(s.current_clients / s.max_clients * 100) if s.max_clients else 0
        text += (
            f"{status} <b>{s.name}</b>\n"
            f"   Тип: {s.panel_type} | "
            f"Клиенты: {s.current_clients}/{s.max_clients} ({load}%)\n"
            f"   Домен: {s.domain}:{s.port}\n\n"
        )
        buttons.append([
            InlineKeyboardButton(
                text=f"⚙️ {s.name}",
                callback_data=f"admin:server:{s.id}"
            )
        ])

    buttons.append([InlineKeyboardButton(text="🔙 Админ-панель", callback_data="admin:menu")])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)

    await safe_edit_or_send(callback, text, kb)


@router.callback_query(F.data.startswith("admin:server:"))
async def admin_server_detail(callback: CallbackQuery):
    """Деталь сервера."""
    if not is_admin(callback.from_user.id):
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return
    await safe_callback_answer(callback)

    server_id = int(callback.data.split(":")[2])

    async with async_session() as session:
        result = await session.execute(
            select(Server).where(Server.id == server_id)
        )
        server = result.scalar_one_or_none()

    if not server:
        await callback.answer("Сервер не найден", show_alert=True)
        return

    text = (
        f"🖥 <b>Сервер: {server.name}</b>\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📡 URL: <code>{server.api_url}</code>\n"
        f"🌐 Домен: <code>{server.domain}:{server.port}</code>\n"
        f"📋 Тип панели: <b>{server.panel_type}</b>\n"
        f"📊 Inbound ID: <b>{server.inbound_id}</b>\n"
        f"👥 Клиенты: <b>{server.current_clients}/{server.max_clients}</b>\n"
        f"🔢 Приоритет: <b>{server.priority}</b>\n"
        f"{'🟢 Активен' if server.is_active else '🔴 Отключён'}\n"
    )

    await safe_edit_or_send(callback, text, admin_server_actions(server.id, server.is_active))


@router.callback_query(F.data.startswith("admin:toggle_server:"))
async def admin_toggle_server(callback: CallbackQuery):
    """Включение/отключение сервера."""
    if not is_admin(callback.from_user.id):
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return

    server_id = int(callback.data.split(":")[2])

    async with async_session() as session:
        result = await session.execute(
            select(Server).where(Server.id == server_id)
        )
        server = result.scalar_one_or_none()
        if not server:
            await safe_callback_answer(callback, "Не найден", show_alert=True)
            return

        server.is_active = not server.is_active
        await session.commit()

        status = "включён ✅" if server.is_active else "отключён ⏸"
        await safe_callback_answer(callback, f"Сервер {server.name} {status}", show_alert=True)

    # Перерисовываем экран серверов
    await admin_servers(callback)


# ─── Рассылка ────────────────────────────────────────────────

@router.callback_query(F.data == "admin:broadcast")
async def admin_broadcast_start(callback: CallbackQuery, state: FSMContext):
    """Начало рассылки."""
    if not is_admin(callback.from_user.id):
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return
    await safe_callback_answer(callback)
    await state.set_state(AdminStates.broadcast_message)

    text = (
        "📢 <b>Рассылка</b>\n\n"
        "Отправьте текст сообщения для рассылки\n"
        "всем пользователям бота.\n\n"
        "<i>Поддерживается HTML-форматирование.</i>"
    )
    await safe_edit_or_send(callback, text, back_to_menu())


@router.message(AdminStates.broadcast_message, F.text)
async def admin_broadcast_preview(message: Message, state: FSMContext, bot: Bot):
    """Превью рассылки — показываем текст и просим подтвердить."""
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    broadcast_text = message.text

    # Считаем пользователей
    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.is_blocked == False)
        )
        users = result.scalars().all()

    # Сохраняем текст в FSM
    await state.update_data(broadcast_text=broadcast_text)
    await state.set_state(None)  # Убираем state чтобы не ловить следующие сообщения

    # Превью
    preview = (
        "📢 <b>Подтверждение рассылки</b>\n\n"
        "━━━━ <b>Ваше сообщение</b> ━━━━\n\n"
        f"{broadcast_text}\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 Будет отправлено: <b>{len(users)}</b> пользователям\n\n"
        "⚠️ <b>Вы уверены?</b>"
    )

    confirm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Отправить", callback_data="broadcast:confirm"),
            InlineKeyboardButton(text="❌ Отмена", callback_data="broadcast:cancel"),
        ]
    ])

    await message.answer(preview, parse_mode=ParseMode.HTML, reply_markup=confirm_kb)


@router.callback_query(F.data == "broadcast:confirm")
async def admin_broadcast_confirm(callback: CallbackQuery, state: FSMContext, bot: Bot):
    """Подтверждение и отправка рассылки."""
    if not is_admin(callback.from_user.id):
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return
    await safe_callback_answer(callback)

    data = await state.get_data()
    broadcast_text = data.get("broadcast_text")
    await state.clear()

    if not broadcast_text:
        await safe_edit_or_send(callback, "❌ Текст рассылки не найден. Попробуйте заново.", back_to_menu())
        return

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.is_blocked == False)
        )
        users = result.scalars().all()

    success = 0
    failed = 0

    # Меняем сообщение на статус
    try:
        await callback.message.edit_text(
            f"📢 Рассылка... 0/{len(users)}",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass

    for i, user in enumerate(users):
        try:
            await bot.send_message(
                user.telegram_id,
                broadcast_text,
                parse_mode=ParseMode.HTML,
                reply_markup=back_to_menu(),
            )
            success += 1
        except Exception:
            failed += 1

        # Обновляем статус каждые 20 пользователей
        if (i + 1) % 20 == 0:
            try:
                await callback.message.edit_text(
                    f"📢 Рассылка... {i + 1}/{len(users)}",
                )
            except Exception:
                pass

    try:
        await callback.message.edit_text(
            f"✅ <b>Рассылка завершена!</b>\n\n"
            f"📨 Отправлено: <b>{success}</b>\n"
            f"❌ Ошибки: <b>{failed}</b>\n"
            f"👥 Всего: <b>{len(users)}</b>",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass


@router.callback_query(F.data == "broadcast:cancel")
async def admin_broadcast_cancel(callback: CallbackQuery, state: FSMContext):
    """Отмена рассылки."""
    await safe_callback_answer(callback)
    await state.clear()
    await safe_edit_or_send(
        callback,
        "❌ Рассылка отменена.",
        back_to_menu(),
    )


# ─── Обработка admin:menu (возврат в админ-панель) ──────────

@router.callback_query(F.data == "admin:menu")
async def cb_admin_menu(callback: CallbackQuery):
    """Возврат в админ-меню."""
    if not is_admin(callback.from_user.id):
        await safe_callback_answer(callback, "⛔ Нет доступа", show_alert=True)
        return
    await safe_callback_answer(callback)
    await safe_edit_or_send(callback, ADMIN_MENU, admin_menu())

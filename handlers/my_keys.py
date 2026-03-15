"""
Обработчик «Мои ключи» — просмотр подписок, ключей, статистики.
"""
import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message
from aiogram.filters import Command
from aiogram.enums import ParseMode
from sqlalchemy import select

from database.db import async_session
from database.models import User, Subscription, Server
from api.server_manager import get_panel_client
from keyboards.inline import my_keys_list, key_actions, back_to_menu, choose_os
from utils.messages import MY_KEYS_EMPTY, my_key_info
from handlers.start import safe_edit_or_send, safe_callback_answer

logger = logging.getLogger(__name__)
router = Router()


@router.callback_query(F.data == "my_keys")
async def cb_my_keys(callback: CallbackQuery):
    """Показывает список ключей пользователя."""
    await safe_callback_answer(callback)

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()

        if not user:
            await safe_edit_or_send(callback, MY_KEYS_EMPTY, back_to_menu())
            return

        # Получаем только активные подписки (удалённые/истёкшие скрываем)
        sub_result = await session.execute(
            select(Subscription)
            .where(
                Subscription.user_id == user.id,
                Subscription.is_active == True,
            )
            .order_by(Subscription.created_at.desc())
        )
        subs = sub_result.scalars().all()

    if not subs:
        await safe_edit_or_send(callback, MY_KEYS_EMPTY, back_to_menu())
        return

    text = (
        f"📋 <b>Мои ключи</b> ({len(subs)})\n\n"
        "Выберите ключ для подробностей 👇"
    )
    await safe_edit_or_send(callback, text, my_keys_list(subs))


@router.callback_query(F.data.startswith("key:"))
async def cb_key_detail(callback: CallbackQuery):
    """Подробности о конкретном ключе."""
    await safe_callback_answer(callback)
    sub_id = int(callback.data.split(":")[1])

    async with async_session() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.id == sub_id)
        )
        sub = result.scalar_one_or_none()

        if not sub:
            await safe_edit_or_send(callback, "❌ Ключ не найден.", back_to_menu())
            return

        # Пробуем получить трафик и проверить существование на сервере
        traffic_info = None
        user_exists_on_server = True
        try:
            server_result = await session.execute(
                select(Server).where(Server.id == sub.server_id)
            )
            server = server_result.scalar_one_or_none()
            if server:
                client = get_panel_client(server)
                if await client.login():
                    if server.panel_type == "marzban":
                        user_data = await client.get_user(sub.client_email)
                        if not user_data:
                            user_exists_on_server = False
                        else:
                            traffic_info = {
                                "up": user_data.get("used_traffic", 0), 
                                "down": 0, 
                                "total": user_data.get("used_traffic", 0), 
                                "limit": user_data.get("data_limit", 0)
                            }
                    else:
                        inbound = await client.get_inbound(server.inbound_id)
                        if inbound:
                            import json
                            settings = json.loads(inbound.get("settings", "{}"))
                            clients = settings.get("clients", [])
                            if not any(c.get("email") == sub.client_email for c in clients):
                                user_exists_on_server = False
                            else:
                                traffic_info = await client.get_client_traffic(sub.client_email)
        except Exception as e:
            logger.warning(f"Не удалось получить трафик или проверить сервер: {e}")

        if not user_exists_on_server:
            # Помечаем ключ как неактивный, но не удаляем запись из БД,
            # чтобы сохранялась история (в т.ч. для логики пробного периода).
            sub.is_active = False
            await session.commit()
            await safe_edit_or_send(
                callback,
                f"❌ <b>Ключ #{sub_id} был удалён на сервере администратором.</b>",
                back_to_menu(),
            )
            return

    text = my_key_info(sub, traffic_info)
    await safe_edit_or_send(callback, text, key_actions(sub.id, sub.is_active))


@router.message(Command("mykey"))
async def cmd_mykey(message: Message):
    """Команда /mykey — показывает список ключей."""
    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()

        if not user:
            await message.answer(MY_KEYS_EMPTY, parse_mode=ParseMode.HTML, reply_markup=back_to_menu())
            return

        sub_result = await session.execute(
            select(Subscription)
            .where(
                Subscription.user_id == user.id,
                Subscription.is_active == True,
            )
            .order_by(Subscription.created_at.desc())
        )
        subs = sub_result.scalars().all()

    if not subs:
        await message.answer(MY_KEYS_EMPTY, parse_mode=ParseMode.HTML, reply_markup=back_to_menu())
        return

    text = (
        f"📋 <b>Мои ключи</b> ({len(subs)})\n\n"
        "Выберите ключ для подробностей 👇"
    )
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=my_keys_list(subs))


@router.callback_query(F.data.startswith("del_key_warn:"))
async def cb_del_key_warn(callback: CallbackQuery):
    """Предупреждение перед удалением ключа пользователем."""
    await safe_callback_answer(callback)
    sub_id = int(callback.data.split(":")[1])

    async with async_session() as session:
        user_result = await session.execute(select(User).where(User.telegram_id == callback.from_user.id))
        user = user_result.scalar_one_or_none()
        if not user:
            return

        result = await session.execute(
            select(Subscription).where(Subscription.id == sub_id, Subscription.user_id == user.id)
        )
        sub = result.scalar_one_or_none()
        if not sub:
            await safe_edit_or_send(callback, "❌ Ключ не найден.", back_to_menu())
            return

    from keyboards.inline import delete_key_confirm
    text = (
        f"⚠️ <b>Вы уверены, что хотите удалить ключ #{sub.id}?</b>\n\n"
        f"Он будет полностью удалён как из бота, так и с сервера. "
        f"Это действие <b>необратимо</b>.\n\n"
        f"<i>При удалении ключа средства не возвращаются.</i>"
    )
    await safe_edit_or_send(callback, text, delete_key_confirm(sub_id))


@router.callback_query(F.data.startswith("del_key_confirm:"))
async def cb_del_key_confirm(callback: CallbackQuery):
    """Окончательное удаление ключа пользователем."""
    await safe_callback_answer(callback)
    sub_id = int(callback.data.split(":")[1])

    from api.server_manager import deactivate_subscription

    async with async_session() as session:
        user_result = await session.execute(select(User).where(User.telegram_id == callback.from_user.id))
        user = user_result.scalar_one_or_none()
        if not user:
            return

        result = await session.execute(
            select(Subscription).where(Subscription.id == sub_id, Subscription.user_id == user.id)
        )
        sub = result.scalar_one_or_none()

        if not sub:
            await safe_edit_or_send(callback, "❌ Ключ не найден или уже был удалён.", back_to_menu())
            return

        # Удаляем с сервера и помечаем как неактивный, но запись в БД не трогаем,
        # чтобы по ней знать, что у пользователя уже когда‑то был ключ (для триала).
        success = await deactivate_subscription(session, sub)
        if not success:
            await safe_edit_or_send(
                callback,
                "❌ <b>Ошибка при удалении ключа с сервера.</b>\n\n"
                "Пожалуйста, попробуйте позже или напишите в поддержку.",
                back_to_menu(),
            )
            return

        await safe_edit_or_send(
            callback,
            f"✅ <b>Ключ #{sub_id} был успешно удалён.</b>",
            back_to_menu(),
        )


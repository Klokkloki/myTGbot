from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from config import PLANS, TRIAL_DISCOUNT
from api.server_manager import calculate_price


# ─── Проверка подписки на канал ──────────────────────────────

def channel_subscribe_keyboard(channel_url: str) -> InlineKeyboardMarkup:
    """Клавиатура для подписки на канал."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Подписаться на канал", url=channel_url)],
        [InlineKeyboardButton(text="✅ Я подписался — проверить", callback_data="check_sub")],
    ])


# ─── Тарифы со скидкой для триальных пользователей ───────────

def trial_expired_plans() -> InlineKeyboardMarkup:
    """Клавиатура тарифов со скидкой 5% для бывших триальных пользователей."""
    discount = 1 - TRIAL_DISCOUNT  # 0.95

    monthly_price = int(calculate_price("1month", 0) * discount)
    price_3m = int(PLANS["3months"]["price"] * discount)
    price_6m = int(PLANS["6months"]["price"] * discount)
    price_12m = int(PLANS["12months"]["price"] * discount)

    buttons = [
        [InlineKeyboardButton(
            text=f"📅 1 месяц — {monthly_price}₽ (скидка 5%)",
            callback_data="trial_buy:1month",
        )],
        [InlineKeyboardButton(
            text=f"📦 3 месяца — {price_3m}₽ (скидка 5%)",
            callback_data="trial_buy:3months",
        )],
        [InlineKeyboardButton(
            text=f"📦 6 месяцев — {price_6m}₽ (скидка 5%)",
            callback_data="trial_buy:6months",
        )],
        [InlineKeyboardButton(
            text=f"📦 12 месяцев — {price_12m}₽ (скидка 5%)",
            callback_data="trial_buy:12months",
        )],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ─── Главное меню ────────────────────────────────────────────

def main_menu(has_subscription: bool = False, has_trial: bool = False) -> InlineKeyboardMarkup:
    """
    Динамическое главное меню.
    - has_subscription: показывает кнопку «Продлить» вместо/рядом с «Купить»
    - has_trial: показывает кнопку «Пробный период»
    """
    buttons = []
    
    if has_trial:
        buttons.append([InlineKeyboardButton(text="🚀 Бесплатный доступ на 2 дня", callback_data="buy_trial")])

    if has_subscription:
        buttons.append([
            InlineKeyboardButton(text="🔑 Купить ключ", callback_data="buy"),
            InlineKeyboardButton(text="🔄 Продлить", callback_data="my_keys"),
        ])
    else:
        buttons.append([InlineKeyboardButton(text="🔑 Купить ключ", callback_data="buy")])

    buttons.append([InlineKeyboardButton(text="📋 Мои ключи", callback_data="my_keys")])

    buttons.append([InlineKeyboardButton(text="🎁 Реферальная программа", callback_data="referral")])
    buttons.append([InlineKeyboardButton(text="💬 Поддержка", callback_data="support")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def back_to_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")],
    ])


def after_screenshot() -> InlineKeyboardMarkup:
    """
    Клавиатура после отправки скриншота оплаты.
    Сейчас это просто переход в главное меню, но
    вынесено в отдельную функцию для гибкости.
    """
    return back_to_menu()


# ─── Покупка ─────────────────────────────────────────────────

def buy_plans(months_paid: int = 0) -> InlineKeyboardMarkup:
    """Клавиатура выбора тарифа с динамическими ценами."""
    # Цена за 1 месяц
    monthly_price = calculate_price("1month", months_paid)
    price_3m = PLANS["3months"]["price"]
    price_6m = PLANS["6months"]["price"]
    price_12m = PLANS["12months"]["price"]
    save_3m = PLANS["3months"]["savings"]
    save_6m = PLANS["6months"]["savings"]
    save_12m = PLANS["12months"]["savings"]

    buttons = [
        [InlineKeyboardButton(
            text=f"📅 1 месяц — {monthly_price}₽",
            callback_data="plan:1month",
        )],
        [InlineKeyboardButton(
            text=f"📦 3 месяца — {price_3m}₽  (-{save_3m}₽)",
            callback_data="plan:3months",
        )],
        [InlineKeyboardButton(
            text=f"📦 6 месяцев — {price_6m}₽  (-{save_6m}₽)",
            callback_data="plan:6months",
        )],
        [InlineKeyboardButton(
            text=f"📦 12 месяцев — {price_12m}₽  (-{save_12m}₽)",
            callback_data="plan:12months",
        )],
        [InlineKeyboardButton(text="🎁 Реферальная программа", callback_data="referral")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="menu")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def renew_plans_keyboard(sub_id: int, months_paid: int = 0) -> InlineKeyboardMarkup:
    """Клавиатура тарифов для продления конкретного ключа."""
    monthly_price = calculate_price("1month", months_paid)
    price_3m = PLANS["3months"]["price"]
    price_6m = PLANS["6months"]["price"]
    price_12m = PLANS["12months"]["price"]

    buttons = [
        [InlineKeyboardButton(
            text=f"📅 1 месяц — {monthly_price}₽",
            callback_data=f"renew_pay:{sub_id}:1month",
        )],
        [InlineKeyboardButton(
            text=f"📦 3 месяца — {price_3m}₽",
            callback_data=f"renew_pay:{sub_id}:3months",
        )],
        [InlineKeyboardButton(
            text=f"📦 6 месяцев — {price_6m}₽",
            callback_data=f"renew_pay:{sub_id}:6months",
        )],
        [InlineKeyboardButton(
            text=f"📦 12 месяцев — {price_12m}₽",
            callback_data=f"renew_pay:{sub_id}:12months",
        )],
        [InlineKeyboardButton(text="🔙 Назад", callback_data=f"key:{sub_id}")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def payment_link_keyboard(url: str, payment_id: str) -> InlineKeyboardMarkup:
    """Клавиатура со ссылкой на оплату ЮKassa."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Перейдите к оплате", url=url)],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")],
    ])


# ─── Выбор ОС ───────────────────────────────────────────────

def choose_os(sub_id: int) -> InlineKeyboardMarkup:
    """Выбор операционной системы для инструкции."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🤖 Android", callback_data=f"os:{sub_id}:android"),
            InlineKeyboardButton(text="🍏 iOS", callback_data=f"os:{sub_id}:ios"),
        ],
        [
            InlineKeyboardButton(text="💻 Windows", callback_data=f"os:{sub_id}:windows"),
            InlineKeyboardButton(text="🍎 macOS", callback_data=f"os:{sub_id}:macos"),
        ],
        [
            InlineKeyboardButton(text="🐧 Linux", callback_data=f"os:{sub_id}:linux"),
        ],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")],
    ])


# ─── Мои ключи ──────────────────────────────────────────────

def my_keys_list(subscriptions: list) -> InlineKeyboardMarkup:
    """Список ключей пользователя."""
    buttons = []
    for sub in subscriptions:
        status = "🟢" if sub.is_active else "🔴"
        buttons.append([
            InlineKeyboardButton(
                text=f"{status} Ключ #{sub.id}",
                callback_data=f"key:{sub.id}",
            )
        ])
    buttons.append([InlineKeyboardButton(text="🔑 Купить новый", callback_data="buy")])
    buttons.append([InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def key_actions(sub_id: int, is_active: bool) -> InlineKeyboardMarkup:
    """Действия с конкретным ключом."""
    buttons = [
        [InlineKeyboardButton(text="📖 Инструкция", callback_data=f"instruction:{sub_id}")],
    ]
    if is_active:
        buttons.append([
            InlineKeyboardButton(text="🔄 Продлить", callback_data=f"renew:{sub_id}")
        ])
    else:
        buttons.append([
            InlineKeyboardButton(text="🔄 Возобновить", callback_data="buy")
        ])
    buttons.append([
        InlineKeyboardButton(text="🗑 Удалить ключ", callback_data=f"del_key_warn:{sub_id}")
    ])
    buttons.append([InlineKeyboardButton(text="🔙 Мои ключи", callback_data="my_keys")])
    buttons.append([InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def delete_key_confirm(sub_id: int) -> InlineKeyboardMarkup:
    """Подтверждение удаления ключа пользователем."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚠️ Да, удалить навсегда", callback_data=f"del_key_confirm:{sub_id}")],
        [InlineKeyboardButton(text="🔙 Отмена", callback_data=f"key:{sub_id}")],
    ])


# ─── Реферальная программа ──────────────────────────────────

def referral_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Скопировать ссылку", callback_data="ref_copy")],
        [InlineKeyboardButton(text="📊 Моя статистика", callback_data="ref_stats")],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")],
    ])


# ─── Поддержка ──────────────────────────────────────────────

def support_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Скорость", callback_data="faq:speed")],
        [InlineKeyboardButton(text="📱 Устройства", callback_data="faq:devices")],
        [InlineKeyboardButton(text="🔧 Не работает", callback_data="faq:not_working")],
        [InlineKeyboardButton(text="💰 Возврат", callback_data="faq:refund")],
        [InlineKeyboardButton(text="✍️ Написать в поддержку", callback_data="support_write")],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")],
    ])


def support_back() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад", callback_data="support")],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")],
    ])


# ─── Админ ───────────────────────────────────────────────────

def admin_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Статистика", callback_data="admin:stats")],
        [InlineKeyboardButton(text="💳 Ожидающие оплаты", callback_data="admin:pending")],
        [InlineKeyboardButton(text="🖥 Серверы", callback_data="admin:servers")],
        [InlineKeyboardButton(text="📢 Рассылка", callback_data="admin:broadcast")],
        [InlineKeyboardButton(text="🔙 Закрыть", callback_data="menu")],
    ])


def admin_payment_actions(payment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"admin:confirm:{payment_id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"admin:reject:{payment_id}"),
        ],
    ])


def admin_server_actions(server_id: int, is_active: bool) -> InlineKeyboardMarkup:
    toggle_text = "⏸ Отключить" if is_active else "▶️ Включить"
    toggle_cb = f"admin:toggle_server:{server_id}"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=toggle_text, callback_data=toggle_cb)],
        [InlineKeyboardButton(text="🔙 Серверы", callback_data="admin:servers")],
    ])

"""
Утилиты и вспомогательные функции.
"""
import hashlib
import secrets
import string
from datetime import datetime


def generate_referral_code(telegram_id: int) -> str:
    """
    Генерирует уникальный реферальный код на основе telegram_id.
    Формат: 8 символов (буквы + цифры).
    """
    raw = f"{telegram_id}:{secrets.token_hex(4)}"
    hash_hex = hashlib.sha256(raw.encode()).hexdigest()[:6]
    return hash_hex.upper()


def format_date(dt: datetime) -> str:
    """Форматирует дату в читаемый вид."""
    return dt.strftime("%d.%m.%Y")


def format_datetime(dt: datetime) -> str:
    """Форматирует дату и время."""
    return dt.strftime("%d.%m.%Y %H:%M")


def format_bytes(bytes_count: int) -> str:
    """Форматирует байты в человекочитаемый вид."""
    if bytes_count < 1024:
        return f"{bytes_count} B"
    elif bytes_count < 1024 ** 2:
        return f"{bytes_count / 1024:.1f} KB"
    elif bytes_count < 1024 ** 3:
        return f"{bytes_count / 1024**2:.1f} MB"
    else:
        return f"{bytes_count / 1024**3:.2f} GB"


def days_until(dt: datetime) -> int:
    """Считает количество дней до указанной даты."""
    delta = dt - datetime.utcnow()
    return max(0, delta.days)


def mask_key(vless_key: str) -> str:
    """Маскирует VLESS ключ для безопасного отображения."""
    if len(vless_key) > 30:
        return vless_key[:20] + "..." + vless_key[-10:]
    return vless_key

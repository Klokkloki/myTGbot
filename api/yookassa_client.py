"""
Клиент для работы с API ЮKassa.
Документация: https://yookassa.ru/developers/api
"""
import uuid
import aiohttp
import logging
from base64 import b64encode

from config import YOOKASSA_SHOP_ID, YOOKASSA_SECRET_KEY

logger = logging.getLogger(__name__)

YOOKASSA_API_URL = "https://api.yookassa.ru/v3"


def _get_auth_header() -> str:
    """Basic Auth заголовок для ЮKassa API."""
    credentials = f"{YOOKASSA_SHOP_ID}:{YOOKASSA_SECRET_KEY}"
    encoded = b64encode(credentials.encode()).decode()
    return f"Basic {encoded}"


async def create_payment(
    amount: int,
    plan_type: str,
    user_id: int,
    description: str = "Подписка FORJ",
    action: str = "buy",
    sub_id: int = 0,
) -> dict | None:
    """
    Создаёт платёж в ЮKassa.

    Args:
        amount: сумма в рублях
        plan_type: тип тарифа
        user_id: telegram user id
        description: описание платежа
        action: "buy" (новый ключ) или "renew" (продление)
        sub_id: ID подписки для продления (если action=renew)

    Returns:
        dict с payment_id и confirmation_url или None
    """
    idempotence_key = str(uuid.uuid4())

    payload = {
        "amount": {
            "value": f"{amount}.00",
            "currency": "RUB",
        },
        "capture": True,
        "confirmation": {
            "type": "redirect",
            "return_url": "https://t.me/ForjVpnBot",
        },
        "description": description,
        "metadata": {
            "user_id": str(user_id),
            "plan_type": plan_type,
            "action": action,
            "sub_id": str(sub_id),
        },
    }

    headers = {
        "Authorization": _get_auth_header(),
        "Idempotence-Key": idempotence_key,
        "Content-Type": "application/json",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{YOOKASSA_API_URL}/payments",
                json=payload,
                headers=headers,
            ) as resp:
                data = await resp.json()

                if resp.status in (200, 201):
                    payment_id = data.get("id")
                    confirmation_url = (
                        data.get("confirmation", {}).get("confirmation_url")
                    )
                    logger.info(
                        f"✅ ЮKassa платёж создан: {payment_id} "
                        f"({amount}₽, user={user_id}, action={action})"
                    )
                    return {
                        "payment_id": payment_id,
                        "confirmation_url": confirmation_url,
                    }
                else:
                    logger.error(
                        f"❌ ЮKassa ошибка: {resp.status} — {data}"
                    )
                    return None

    except Exception as e:
        logger.error(f"❌ ЮKassa исключение: {e}")
        return None


async def get_payment_info(payment_id: str) -> dict | None:
    """Получает информацию о платеже по ID."""
    headers = {
        "Authorization": _get_auth_header(),
        "Content-Type": "application/json",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{YOOKASSA_API_URL}/payments/{payment_id}",
                headers=headers,
            ) as resp:
                if resp.status == 200:
                    return await resp.json()
                else:
                    logger.error(
                        f"❌ ЮKassa ошибка получения: {resp.status}"
                    )
                    return None
    except Exception as e:
        logger.error(f"❌ ЮKassa исключение: {e}")
        return None

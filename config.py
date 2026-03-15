"""
Конфигурация бота — загружает все настройки из .env файла.
"""
import os
from dotenv import load_dotenv

load_dotenv()

# ─── Telegram ───────────────────────────────────────────────
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

# ─── Обязательная подписка на канал ─────────────────────────
REQUIRED_CHANNEL_ID = os.getenv("REQUIRED_CHANNEL_ID", "@VPNVLESSFORJ")
REQUIRED_CHANNEL_URL = os.getenv("REQUIRED_CHANNEL_URL", "https://t.me/VPNVLESSFORJ")

# ─── Оплата ─────────────────────────────────────────────────
PAYMENT_CARD = os.getenv("PAYMENT_CARD", "0000 0000 0000 0000")
PAYMENT_BANK = os.getenv("PAYMENT_BANK", "Альфа-Банк")
PAYMENT_NAME = os.getenv("PAYMENT_NAME", "Имя Фамилия")

# ─── ЮKassa ─────────────────────────────────────────────────
YOOKASSA_SHOP_ID = os.getenv("YOOKASSA_SHOP_ID", "")
YOOKASSA_SECRET_KEY = os.getenv("YOOKASSA_SECRET_KEY", "")

# ─── База данных ────────────────────────────────────────────
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///data/bot.db")

# ─── Тарифные планы ─────────────────────────────────────────
PLANS = {
    "trial": {
        "label": "🚀 Бесплатный доступ (2 дня)",
        "days": 2,
        "price": 0,
        "is_trial": True
    },
    "1month": {
        "label": "1 месяц",
        "months": 1,
        "prices": {1: 249, 2: 199},   # 1-й месяц 249₽, 2-й 199₽, далее default
        "default_price": 149,
    },
    "3months": {
        "label": "3 месяца",
        "months": 3,
        "price": 599,
        "savings": 148,
    },
    "6months": {
        "label": "6 месяцев",
        "months": 6,
        "price": 1049,
        "savings": 445,
    },
    "12months": {
        "label": "12 месяцев",
        "months": 12,
        "price": 2998,
        "savings": 0,
    },
}

# ─── Трафик ─────────────────────────────────────────────────
TRAFFIC_PER_MONTH_GB = 200  # 200 ГБ на 1 месяц подписки

# ─── Реферальный бонус ──────────────────────────────────────
REFERRAL_BONUS_DAYS = 14          # дней бесплатно пригласившему
REFERRAL_BONUS_DAYS_REFERRED = 7  # дней бесплатно приглашённому

# ─── Скидка для триальных пользователей ─────────────────────
TRIAL_DISCOUNT = 0.05  # 5% скидка на все тарифы после пробного периода

# ─── Мониторинг серверов ────────────────────────────────────
SERVER_PING_INTERVAL = 300  # 5 минут (секунды)

# ─── Webhook (продакшен) ────────────────────────────────────
USE_WEBHOOK = os.getenv("USE_WEBHOOK", "false").lower() == "true"
WEBHOOK_HOST = os.getenv("WEBHOOK_HOST", "")          # https://yourdomain.com
WEBHOOK_PATH = os.getenv("WEBHOOK_PATH", "/webhook")
WEBHOOK_PORT = int(os.getenv("WEBHOOK_PORT", "8443"))
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")

# ─── Rate Limiting ──────────────────────────────────────────
RATE_LIMIT_CALLBACKS = 30   # макс. callback-запросов в минуту
RATE_LIMIT_MESSAGES = 5     # макс. сообщений в минуту

# ─── Приложения по ОС ───────────────────────────────────────
APPS = {
    "android": {
        "name": "v2rayTUN",
        "url": "https://play.google.com/store/apps/details?id=com.v2raytun.android",
        "icon": "🤖",
    },
    "ios": {
        "name": "v2raytun",
        "url": "https://apps.apple.com/ru/app/v2raytun/id6476628951",
        "icon": "🍏",
    },
    "windows": {
        "name": "V2RayN",
        "url": "https://github.com/2dust/v2rayN/releases",
        "icon": "💻",
    },
    "macos": {
        "name": "V2Box / FoxRay",
        "url_v2box": "https://apps.apple.com/app/v2box-v2ray-client/id6446814690",
        "url_foxray": "https://apps.apple.com/app/foxray/id6448898396",
        "url": "https://apps.apple.com/app/v2box-v2ray-client/id6446814690",
        "icon": "🍎",
    },
    "linux": {
        "name": "Nekoray",
        "url": "https://github.com/MatsuriDayo/nekoray/releases",
        "icon": "🐧",
    },
}

# ─── Медиа-файлы ────────────────────────────────────────────
MEDIA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media")
MAIN_PHOTO = os.path.join(MEDIA_DIR, "main.jpg")
INSTRUCTION_VIDEO = os.path.join(MEDIA_DIR, "instruction.mp4")

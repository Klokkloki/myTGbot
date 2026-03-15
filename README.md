# 🌐 VLESS VPN Telegram Bot

Telegram-бот для продажи VLESS VPN-подписок с интеграцией 3X-UI панели.

## 🚀 Возможности

- **Продажа подписок** — помесячная и пакетная (3/6/12 мес) с прогрессивной скидкой
- **Автоматическое создание ключей** — через 3X-UI API
- **Мульти-серверная балансировка** — автоматическое распределение клиентов
- **Реферальная программа** — 2 недели бесплатно за друга
- **Админ-панель** — статистика, подтверждение оплат, управление серверами, рассылка
- **Поддержка** — FAQ + тикеты прямо в боте
- **Чистый чат** — бот обновляет сообщения вместо спама

## 📦 Установка

### 1. Клонируйте / скопируйте проект на сервер

```bash
cd /opt
# скопируйте файлы проекта сюда
```

### 2. Установите зависимости

```bash
pip install -r requirements.txt
```

### 3. Настройте переменные окружения

```bash
cp .env.example .env
nano .env
```

Заполните:
- `BOT_TOKEN` — токен бота от @BotFather
- `ADMIN_ID` — ваш Telegram ID
- `PAYMENT_CARD`, `PAYMENT_SBP`, `PAYMENT_NAME` — реквизиты для оплаты
- `XUI_SERVER_1_*` — данные вашего 3X-UI сервера

### 4. Запустите бота

```bash
python bot.py
```

### 5. (Рекомендуется) Запуск через systemd

Создайте файл `/etc/systemd/system/vpnbot.service`:

```ini
[Unit]
Description=VPN Telegram Bot
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=/opt/vpnbot
ExecStart=/usr/bin/python3 bot.py
Restart=always
RestartSec=5
EnvironmentFile=/opt/vpnbot/.env

[Install]
WantedBy=multi-user.target
```

```bash
systemctl enable vpnbot
systemctl start vpnbot
systemctl status vpnbot
```

## 🖥 Добавление серверов

### Через .env (при первом запуске)

```env
XUI_SERVER_1_URL=https://server1.com:2053
XUI_SERVER_1_USER=admin
XUI_SERVER_1_PASS=your_password
XUI_SERVER_1_INBOUND_ID=1
XUI_SERVER_1_MAX_CLIENTS=50
XUI_SERVER_1_DOMAIN=server1.com
XUI_SERVER_1_PORT=443
XUI_SERVER_1_REMARK=Сервер-1

XUI_SERVER_2_URL=https://server2.com:2053
...
```

### Через бота (в будущем)

Используйте админ-панель → Серверы для управления.

## 📂 Структура проекта

```
├── bot.py              # Точка входа
├── config.py           # Конфигурация
├── database/           # БД (SQLite + SQLAlchemy)
│   ├── models.py       # Модели
│   └── db.py           # Подключение
├── api/                # Интеграции
│   ├── xui_client.py   # 3X-UI API клиент
│   └── server_manager.py # Балансировка серверов
├── handlers/           # Обработчики бота
│   ├── start.py        # /start, главное меню
│   ├── buy.py          # Покупка ключей
│   ├── my_keys.py      # Мои ключи
│   ├── referral.py     # Реферальная программа
│   ├── support.py      # Поддержка
│   └── admin.py        # Админ-панель
├── keyboards/          # Клавиатуры
│   └── inline.py       # Inline-кнопки
├── utils/              # Утилиты
│   ├── messages.py     # Все тексты
│   └── helpers.py      # Вспомогательные функции
└── media/              # Фото/видео для инструкций
```

## 🔐 Команды бота

| Команда | Описание |
|---------|----------|
| `/start` | Запуск бота, главное меню |
| `/admin` | Админ-панель (только для админа) |
| `/reply ID текст` | Ответ на тикет поддержки |

## 📌 Заметки

- **БД**: SQLite (файл `data/bot.db`), создаётся автоматически
- **Платежи**: ручное подтверждение через скриншоты (можно расширить на ЮKassa / CryptoBot)
- **Будущие серверы**: поддержка Marzban запланирована (поле `panel_type` в БД)

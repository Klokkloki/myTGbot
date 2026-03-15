"""
Менеджер серверов — мульти-VPS балансировка и создание клиентов.
Поддержка панелей: 3X-UI и Marzban.
"""
import json
import uuid
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Union
from urllib.parse import quote

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Server, Subscription, User
from api.xui_client import XUIClient
from api.marzban_client import MarzbanClient
from config import PLANS, TRAFFIC_PER_MONTH_GB

MAX_TRAFFIC_GB = 200  # Максимальный трафик на любой ключ


def calc_traffic_gb(days: int) -> int:
    """
    Рассчитывает лимит трафика пропорционально дням.
    50 ГБ / 30 дней, но не более 200 ГБ.
    """
    gb = max(1, int(days / 30 * TRAFFIC_PER_MONTH_GB))
    return min(gb, MAX_TRAFFIC_GB)

logger = logging.getLogger(__name__)

# Кэш клиентов панелей (XUI / Marzban)
_panel_clients: dict[int, Union[XUIClient, MarzbanClient]] = {}


def get_panel_client(server: Server) -> Union[XUIClient, MarzbanClient]:
    """Получает или создаёт клиент панели (XUI или Marzban) для сервера."""
    if server.id not in _panel_clients:
        if server.panel_type == "marzban":
            _panel_clients[server.id] = MarzbanClient(
                api_url=server.api_url,
                username=server.username,
                password=server.password,
            )
        else:
            _panel_clients[server.id] = XUIClient(
                api_url=server.api_url,
                username=server.username,
                password=server.password,
            )
    return _panel_clients[server.id]


# Обратная совместимость
def get_xui_client(server: Server) -> XUIClient:
    """Обратная совместимость — возвращает XUIClient."""
    client = get_panel_client(server)
    if isinstance(client, XUIClient):
        return client
    raise ValueError(f"Сервер {server.name} не является 3X-UI")


async def login_with_retry(client: Union[XUIClient, MarzbanClient], server_name: str, max_retries: int = 3) -> bool:
    """Обертка над client.login() с exponential backoff."""
    import asyncio
    delay = 2
    for attempt in range(1, max_retries + 1):
        if await client.login():
            return True
        if attempt < max_retries:
            logger.warning(f"⚠️ Ошибка авторизации на сервере {server_name}. Попытка {attempt}/{max_retries}. Ждем {delay}с...")
            await asyncio.sleep(delay)
            delay *= 2
    
    logger.error(f"❌ Сервер {server_name} недоступен. Авторизация провалена после {max_retries} попыток.")
    return False


async def get_best_server(session: AsyncSession) -> Optional[Server]:
    """
    Выбирает наименее загруженный активный сервер.
    Приоритет: активные серверы отсортированные по (загрузка ASC, priority DESC).
    """
    result = await session.execute(
        select(Server)
        .where(Server.is_active == True)
        .order_by(
            (Server.current_clients * 100 / Server.max_clients).asc(),
            Server.priority.desc(),
        )
    )
    servers = result.scalars().all()

    for server in servers:
        if server.current_clients < server.max_clients:
            return server

    logger.warning("⚠️ Все серверы заполнены!")
    return None


def calculate_price(plan_type: str, months_paid: int) -> int:
    """Рассчитывает цену с учётом прогрессивной скидки."""
    plan = PLANS.get(plan_type)
    if not plan:
        return 0

    # Для пакетных планов — фиксированная цена
    if "price" in plan:
        return plan["price"]

    # Для помесячного плана — прогрессивная скидка
    next_month = months_paid + 1
    prices = plan.get("prices", {})
    return prices.get(next_month, plan.get("default_price", 150))


def calculate_expiry(plan_type: str, from_date: Optional[datetime] = None) -> datetime:
    """Рассчитывает дату истечения подписки."""
    if from_date is None:
        from_date = datetime.now(timezone.utc).replace(tzinfo=None)

    plan = PLANS.get(plan_type)
    if plan:
        if "days" in plan:
            return from_date + timedelta(days=plan["days"])
        months = plan.get("months", 1)
        return from_date + timedelta(days=months * 30)
    return from_date + timedelta(days=30)


# ─── Reality-параметры (3X-UI) ──────────────────────────────

async def fetch_inbound_reality_params(xui: XUIClient, inbound_id: int) -> dict:
    """
    Получает реальные параметры REALITY/TLS из inbound'а на панели 3X-UI.
    Возвращает dict с ключами: security, pbk, fp, sni, sid, spx, flow, type, etc.
    """
    defaults = {
        "security": "reality",
        "type": "tcp",
        "pbk": "",
        "fp": "chrome",
        "sni": "",
        "sid": "",
        "spx": "/",
        "flow": "xtls-rprx-vision",
    }

    try:
        inbound = await xui.get_inbound(inbound_id)
        if not inbound:
            logger.warning(f"⚠️ Inbound {inbound_id} не найден")
            return defaults

        # Парсим streamSettings
        stream_raw = inbound.get("streamSettings", "{}")
        if isinstance(stream_raw, str):
            stream = json.loads(stream_raw)
        else:
            stream = stream_raw

        security = stream.get("security", "reality")
        network = stream.get("network", "tcp")

        params = {
            "security": security,
            "type": network,
            "flow": "xtls-rprx-vision",
        }

        if security == "reality":
            reality = stream.get("realitySettings", {})
            settings_obj = reality.get("settings", {})

            params["pbk"] = settings_obj.get("publicKey", "")
            params["fp"] = settings_obj.get("fingerprint", "chrome")
            params["sni"] = reality.get("serverNames", [""])[0] if reality.get("serverNames") else reality.get("dest", "").split(":")[0] if reality.get("dest") else ""
            short_ids = reality.get("shortIds", [""])
            params["sid"] = short_ids[0] if short_ids else ""
            params["spx"] = settings_obj.get("spiderX", "/")

        elif security == "tls":
            tls = stream.get("tlsSettings", {})
            params["sni"] = tls.get("serverName", "")
            params["fp"] = tls.get("settings", {}).get("fingerprint", "chrome")

        # Парсим settings для flow
        settings_raw = inbound.get("settings", "{}")
        if isinstance(settings_raw, str):
            inb_settings = json.loads(settings_raw)
        else:
            inb_settings = settings_raw

        clients = inb_settings.get("clients", [])
        if clients and clients[0].get("flow"):
            params["flow"] = clients[0]["flow"]

        logger.info(f"📡 REALITY params from inbound {inbound_id}: pbk={params.get('pbk', '')[:10]}..., sni={params.get('sni')}")
        return params

    except Exception as e:
        logger.error(f"❌ Ошибка парсинга inbound settings: {e}")
        return defaults


# ─── Reality-параметры (Marzban) ────────────────────────────

async def fetch_marzban_reality_params(marzban: MarzbanClient, inbound_tag: str = "VLESS TCP REALITY") -> dict:
    """
    Получает параметры REALITY из конфигурации Marzban.
    """
    defaults = {
        "security": "reality",
        "type": "tcp",
        "pbk": "",
        "fp": "chrome",
        "sni": "",
        "sid": "",
        "spx": "/",
        "flow": "xtls-rprx-vision",
    }

    try:
        config = await marzban.get_node_settings()
        if not config:
            return defaults

        inbounds = config.get("inbounds", [])
        for inb in inbounds:
            if inb.get("tag") == inbound_tag:
                stream = inb.get("streamSettings", {})
                security = stream.get("security", "reality")

                params = {
                    "security": security,
                    "type": stream.get("network", "tcp"),
                    "flow": "xtls-rprx-vision",
                }

                if security == "reality":
                    reality = stream.get("realitySettings", {})
                    # Marzban хранит publicKey в базе, нам нужен его аналог
                    # Публичный ключ берём через API системы
                    params["sni"] = reality.get("serverNames", [""])[0] if reality.get("serverNames") else ""
                    short_ids = reality.get("shortIds", [""])
                    params["sid"] = short_ids[0] if short_ids else ""
                    # privateKey → нужен publicKey, берём из Marzban system
                    params["fp"] = "chrome"
                    params["spx"] = "/"

                logger.info(f"📡 Marzban REALITY params: sni={params.get('sni')}")
                return params

        logger.warning(f"⚠️ Marzban inbound '{inbound_tag}' не найден")
        return defaults

    except Exception as e:
        logger.error(f"❌ Ошибка получения Marzban REALITY params: {e}")
        return defaults


def generate_vless_key(
    client_uuid: str,
    domain: str,
    port: int,
    reality_params: dict,
    remark: str = "VPN",
) -> str:
    """
    Генерирует VLESS ключ с реальными параметрами из панели.
    Формат: vless://UUID@domain:port?params#Remark
    """
    security = reality_params.get("security", "reality")
    net_type = reality_params.get("type", "tcp")
    flow = reality_params.get("flow", "xtls-rprx-vision")
    pbk = reality_params.get("pbk", "")
    fp = reality_params.get("fp", "chrome")
    sni = reality_params.get("sni", domain)
    sid = reality_params.get("sid", "")
    spx = reality_params.get("spx", "/")

    parts = [
        f"type={net_type}",
        f"security={security}",
    ]

    if security == "reality":
        parts.extend([
            f"pbk={pbk}",
            f"fp={fp}",
            f"sni={sni}",
            f"sid={sid}",
            f"spx={quote(spx)}",
            f"flow={flow}",
        ])
    elif security == "tls":
        parts.extend([
            f"fp={fp}",
            f"sni={sni}",
            f"flow={flow}",
        ])

    params_str = "&".join(parts)
    encoded_remark = quote(remark)
    return f"vless://{client_uuid}@{domain}:{port}?{params_str}#{encoded_remark}"


# ─── Создание клиента (универсальный) ──────────────────────

async def create_client_for_user(
    session: AsyncSession,
    user: User,
    plan_type: str,
) -> Optional[Subscription]:
    """
    Создаёт VLESS-клиента на лучшем сервере для пользователя.
    Автоматически выбирает 3X-UI или Marzban.

    Returns:
        Subscription object или None при ошибке.
    """
    server = await get_best_server(session)
    if not server:
        logger.error("Нет доступных серверов!")
        return None

    client_uuid = str(uuid.uuid4())
    # Имя клиента в панели — читаемое (username или имя)
    username_part = (
        user.username or user.first_name or str(user.telegram_id)
    ).replace(" ", "_")[:20]
    short_id = client_uuid[:6]
    email = f"FORJ_{username_part}_{short_id}"

    # Дата истечения
    expires_at = calculate_expiry(plan_type)

    # Расчёт лимита трафика
    plan = PLANS.get(plan_type, {})
    if "days" in plan:
        traffic_gb = calc_traffic_gb(plan["days"])
    else:
        months = plan.get("months", 1)
        traffic_gb = calc_traffic_gb(months * 30)

    client = get_panel_client(server)
    if not await login_with_retry(client, server.name):
        logger.error(f"Не удалось авторизоваться на сервере {server.name}")
        return None

    if server.panel_type == "marzban":
        # ─── Marzban ─────────────────────────────────────
        expiry_ts = int(expires_at.timestamp())

        result = await client.add_user(
            username=email,
            client_uuid=client_uuid,
            inbound_tags=["VLESS TCP REALITY"],
            total_gb=traffic_gb,
            expiry_timestamp=expiry_ts,
        )
        if not result:
            return None

        # Получаем VLESS-ключ из subscription_url Marzban
        # Но лучше сгенерировать сами для контроля
        reality_params = await fetch_marzban_reality_params(client)
        # Для Marzban нужен publicKey из системных настроек
        # Пробуем получить из links пользователя
        user_data = await client.get_user(email)
        if user_data and user_data.get("links"):
            # Marzban возвращает готовые VLESS-ключи в links
            vless_key = None
            for link in user_data["links"]:
                if link.startswith("vless://"):
                    vless_key = link
                    break
            if vless_key:
                # Заменяем remark на FORJ
                if "#" in vless_key:
                    vless_key = vless_key.rsplit("#", 1)[0] + "#FORJ"
            else:
                # Фолбэк: генерируем ключ сами
                vless_key = generate_vless_key(
                    client_uuid=client_uuid,
                    domain=server.domain,
                    port=server.port,
                    reality_params=reality_params,
                    remark="FORJ",
                )
        else:
            vless_key = generate_vless_key(
                client_uuid=client_uuid,
                domain=server.domain,
                port=server.port,
                reality_params=reality_params,
                remark="FORJ",
            )

    else:
        # ─── 3X-UI ───────────────────────────────────────
        expiry_ms = int(expires_at.timestamp() * 1000)
        reality_params = await fetch_inbound_reality_params(client, server.inbound_id)

        created_uuid = await client.add_client(
            inbound_id=server.inbound_id,
            email=email,
            client_uuid=client_uuid,
            expiry_time=expiry_ms,
            total_gb=traffic_gb,
        )
        if not created_uuid:
            return None

        vless_key = generate_vless_key(
            client_uuid=client_uuid,
            domain=server.domain,
            port=server.port,
            reality_params=reality_params,
            remark="FORJ",
        )

    # Сохраняем подписку в БД
    subscription = Subscription(
        user_id=user.id,
        server_id=server.id,
        client_uuid=client_uuid,
        client_email=email,
        vless_key=vless_key,
        plan_type=plan_type,
        expires_at=expires_at,
        is_active=True,
    )
    session.add(subscription)

    # Обновляем счётчики
    server.current_clients += 1
    user.months_paid += PLANS.get(plan_type, {}).get("months", 1)

    await session.commit()
    await session.refresh(subscription)

    logger.info(
        f"✅ Подписка создана: user={user.telegram_id}, "
        f"server={server.name} ({server.panel_type}), plan={plan_type}"
    )
    return subscription


async def create_free_referral_key(
    session: AsyncSession,
    user: User,
    days: int,
) -> Optional[Subscription]:
    """
    Создаёт бесплатный VLESS-ключ на N дней (реферальный бонус).
    """
    server = await get_best_server(session)
    if not server:
        logger.error("Нет доступных серверов для реферального ключа!")
        return None

    client_uuid = str(uuid.uuid4())
    email = f"tg_{user.telegram_id}_ref_{client_uuid[:6]}"

    # Дата истечения — через N дней
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    expires_at = now + timedelta(days=days)

    # Пропорциональный трафик
    traffic_gb = calc_traffic_gb(days)

    client = get_panel_client(server)
    if not await login_with_retry(client, server.name):
        logger.error(f"Не удалось авторизоваться на сервере {server.name}")
        return None

    if server.panel_type == "marzban":
        expiry_ts = int(expires_at.timestamp())
        result = await client.add_user(
            username=email,
            client_uuid=client_uuid,
            inbound_tags=["VLESS TCP REALITY"],
            total_gb=traffic_gb,
            expiry_timestamp=expiry_ts,
        )
        if not result:
            return None

        # Получаем VLESS-ключ
        user_data = await client.get_user(email)
        vless_key = None
        if user_data and user_data.get("links"):
            for link in user_data["links"]:
                if link.startswith("vless://"):
                    vless_key = link
                    break
            if vless_key and "#" in vless_key:
                vless_key = vless_key.rsplit("#", 1)[0] + "#FORJ"

        if not vless_key:
            reality_params = await fetch_marzban_reality_params(client)
            vless_key = generate_vless_key(
                client_uuid=client_uuid,
                domain=server.domain,
                port=server.port,
                reality_params=reality_params,
                remark="FORJ",
            )
    else:
        expiry_ms = int(expires_at.timestamp() * 1000)
        reality_params = await fetch_inbound_reality_params(client, server.inbound_id)
        created_uuid = await client.add_client(
            inbound_id=server.inbound_id,
            email=email,
            client_uuid=client_uuid,
            expiry_time=expiry_ms,
            total_gb=traffic_gb,
        )
        if not created_uuid:
            return None
        vless_key = generate_vless_key(
            client_uuid=client_uuid,
            domain=server.domain,
            port=server.port,
            reality_params=reality_params,
            remark="FORJ",
        )

    # Сохраняем подписку в БД
    subscription = Subscription(
        user_id=user.id,
        server_id=server.id,
        client_uuid=client_uuid,
        client_email=email,
        vless_key=vless_key,
        plan_type="referral_bonus",
        expires_at=expires_at,
        is_active=True,
    )
    session.add(subscription)
    server.current_clients += 1

    await session.commit()
    await session.refresh(subscription)

    logger.info(
        f"🎁 Реферальный ключ создан: user={user.telegram_id}, "
        f"server={server.name} ({server.panel_type}), days={days}, traffic={traffic_gb}GB"
    )
    return subscription

async def extend_subscription(
    session: AsyncSession,
    subscription: Subscription,
    days: int,
) -> bool:
    """Продлевает подписку на N дней."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    base_date = max(subscription.expires_at, now)
    new_expiry = base_date + timedelta(days=days)

    result = await session.execute(
        select(Server).where(Server.id == subscription.server_id)
    )
    server = result.scalar_one_or_none()
    if not server:
        return False

    client = get_panel_client(server)
    if not await login_with_retry(client, server.name):
        return False

    # Рассчитываем новый лимит трафика
    total_days = (new_expiry - subscription.created_at).days if hasattr(subscription, 'created_at') and subscription.created_at else days
    traffic_gb = calc_traffic_gb(max(total_days, days))

    if server.panel_type == "marzban":
        expiry_ts = int(new_expiry.timestamp())
        success = await client.update_user(
            username=subscription.client_email,
            client_uuid=subscription.client_uuid,
            expiry_timestamp=expiry_ts,
            total_gb=traffic_gb,
            status="active",
        )
    else:
        expiry_ms = int(new_expiry.timestamp() * 1000)
        success = await client.update_client(
            inbound_id=server.inbound_id,
            client_uuid=subscription.client_uuid,
            email=subscription.client_email,
            expiry_time=expiry_ms,
            total_gb=traffic_gb,
        )

    if success:
        subscription.expires_at = new_expiry
        subscription.is_active = True
        await session.commit()
        logger.info(
            f"✅ Подписка {subscription.id} продлена до {new_expiry.isoformat()}, "
            f"трафик: {traffic_gb}GB"
        )
        return True

    return False


async def deactivate_subscription(
    session: AsyncSession,
    subscription: Subscription,
) -> bool:
    """
    Деактивирует подписку и удаляет клиента с сервера.
    Возвращает True если клиент успешно удалён или не найден на сервере.
    """
    result = await session.execute(
        select(Server).where(Server.id == subscription.server_id)
    )
    server = result.scalar_one_or_none()
    if not server:
        subscription.is_active = False
        return True

    client = get_panel_client(server)
    if not await login_with_retry(client, server.name):
        logger.error(f"❌ Не удалось авторизоваться на {server.name} для удаления клиента")
        return False

    success = False
    try:
        if server.panel_type == "marzban":
            # Marzban возвращает None если юзера нет, или dict если удалён
            success = await client.delete_user(subscription.client_email)
            # Если 404 (юзер уже удалён), MarzbanClient вернёт False
            # Нам нужно убедиться, что юзера нет. 
            # Если delete_user вернул False, проверим существует ли он
            if not success:
                exists = await client.get_user(subscription.client_email)
                if not exists:
                    success = True # Его и так нет, это успех
        else:
            success = await client.delete_client(server.inbound_id, subscription.client_uuid)
            # Аналогично для XUI
            if not success:
                inbound = await client.get_inbound(server.inbound_id)
                if inbound:
                    import json
                    settings = json.loads(inbound.get("settings", "{}"))
                    clients = settings.get("clients", [])
                    if not any(c.get("id") == subscription.client_uuid for c in clients):
                        success = True

        if success:
            server.current_clients = max(0, server.current_clients - 1)
            subscription.is_active = False
            # Мы не делаем commit здесь, так как вызывающий код (handler) 
            # сделает финальный commit после удаления из БД
            return True
            
    except Exception as e:
        logger.error(f"❌ Ошибка при удалении клиента с сервера: {e}")
        
    return False


async def sync_server_clients(session: AsyncSession):
    """Синхронизирует количество клиентов на серверах с реальными данными."""
    result = await session.execute(select(Server).where(Server.is_active == True))
    servers = result.scalars().all()

    for server in servers:
        try:
            client = get_panel_client(server)
            if await login_with_retry(client, server.name):
                if server.panel_type == "marzban":
                    count = await client.count_users()
                else:
                    count = await client.count_clients(server.inbound_id)
                server.current_clients = count
                logger.info(f"🔄 {server.name}: {count}/{server.max_clients} клиентов")
        except Exception as e:
            logger.error(f"❌ Ошибка синхронизации {server.name}: {e}")

    await session.commit()


async def extend_subscription_by_plan(
    session: AsyncSession,
    subscription: Subscription,
    plan_type: str,
) -> bool:
    """
    Продлевает подписку на основе тарифного плана.
    Сбрасывает трафик и устанавливает новый лимит.
    """
    plan = PLANS.get(plan_type)
    if not plan:
        return False

    if "days" in plan:
        days = plan["days"]
    else:
        months = plan.get("months", 1)
        days = months * 30
        
    traffic_gb = calc_traffic_gb(days)

    # Продлеваем срок
    success = await extend_subscription(session, subscription, days)
    if not success:
        return False

    # Сбрасываем трафик и ставим новый лимит
    try:
        server_result = await session.execute(
            select(Server).where(Server.id == subscription.server_id)
        )
        server = server_result.scalar_one_or_none()
        if server:
            client = get_panel_client(server)
            if await login_with_retry(client, server.name):
                if server.panel_type == "marzban":
                    await client.reset_user_traffic(subscription.client_email)
                    expiry_ts = int(subscription.expires_at.timestamp())
                    await client.update_user(
                        username=subscription.client_email,
                        client_uuid=subscription.client_uuid,
                        expiry_timestamp=expiry_ts,
                        total_gb=traffic_gb,
                    )
                else:
                    # 3X-UI
                    await client.reset_client_traffic(
                        server.inbound_id, subscription.client_email
                    )
                    expiry_ms = int(subscription.expires_at.timestamp() * 1000)
                    await client.update_client(
                        inbound_id=server.inbound_id,
                        client_uuid=subscription.client_uuid,
                        email=subscription.client_email,
                        expiry_time=expiry_ms,
                        total_gb=traffic_gb,
                    )
                logger.info(
                    f"📊 Трафик обновлён: sub={subscription.id}, "
                    f"лимит={traffic_gb}GB"
                )
    except Exception as e:
        logger.warning(f"⚠️ Ошибка обновления трафика: {e}")

    return True

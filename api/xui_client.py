"""
Асинхронный HTTP-клиент для 3X-UI Panel API.
Поддерживает авторизацию, управление клиентами VLESS, получение трафика.
"""
import json
import uuid
import logging
import aiohttp
from typing import Optional

logger = logging.getLogger(__name__)


class XUIClient:
    """Клиент для работы с 3X-UI REST API."""

    def __init__(self, api_url: str, username: str, password: str):
        self.api_url = api_url.rstrip("/")
        self.username = username
        self.password = password
        self._session: Optional[aiohttp.ClientSession] = None
        self._cookie_jar = aiohttp.CookieJar(unsafe=True)

    async def _get_session(self) -> aiohttp.ClientSession:
        """Возвращает или создаёт HTTP-сессию."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                cookie_jar=self._cookie_jar,
                connector=aiohttp.TCPConnector(ssl=False),
            )
        return self._session

    async def login(self) -> bool:
        """Авторизация в панели 3X-UI."""
        try:
            session = await self._get_session()
            async with session.post(
                f"{self.api_url}/login",
                json={"username": self.username, "password": self.password},
            ) as resp:
                data = await resp.json()
                success = data.get("success", False)
                if success:
                    logger.info(f"✅ Успешная авторизация на {self.api_url}")
                else:
                    logger.error(f"❌ Ошибка авторизации на {self.api_url}: {data}")
                return success
        except Exception as e:
            logger.error(f"❌ Ошибка подключения к {self.api_url}: {e}")
            return False

    async def _request(self, method: str, path: str, **kwargs) -> Optional[dict]:
        """Выполняет запрос с автоматическим re-login."""
        session = await self._get_session()
        url = f"{self.api_url}{path}"

        try:
            async with session.request(method, url, **kwargs) as resp:
                data = await resp.json()
                # Если сессия протухла — re-login
                if not data.get("success") and "login" in str(data).lower():
                    logger.info("🔄 Сессия истекла, повторная авторизация...")
                    if await self.login():
                        async with session.request(method, url, **kwargs) as resp2:
                            return await resp2.json()
                return data
        except Exception as e:
            logger.error(f"❌ Ошибка запроса {method} {url}: {e}")
            return None

    async def get_inbounds(self) -> list:
        """Получает список всех inbound'ов."""
        data = await self._request("GET", "/panel/api/inbounds/list")
        if data and data.get("success"):
            return data.get("obj", [])
        return []

    async def get_inbound(self, inbound_id: int) -> Optional[dict]:
        """Получает конкретный inbound."""
        data = await self._request("GET", f"/panel/api/inbounds/get/{inbound_id}")
        if data and data.get("success"):
            return data.get("obj")
        return None

    async def add_client(
        self,
        inbound_id: int,
        email: str,
        client_uuid: Optional[str] = None,
        total_gb: int = 0,
        expiry_time: int = 0,
        flow: str = "xtls-rprx-vision",
    ) -> Optional[str]:
        """
        Добавляет нового клиента в inbound.

        Args:
            inbound_id: ID inbound'а
            email: Email (метка) клиента
            client_uuid: UUID клиента (генерируется если не указан)
            total_gb: Лимит трафика в ГБ (0 = безлимит)
            expiry_time: Время истечения в миллисекундах (0 = безлимит)
            flow: Тип flow для VLESS

        Returns:
            UUID клиента или None
        """
        if client_uuid is None:
            client_uuid = str(uuid.uuid4())

        total_bytes = int(total_gb * 1024 * 1024 * 1024) if total_gb > 0 else 0

        settings = json.dumps({
            "clients": [{
                "id": client_uuid,
                "flow": flow,
                "email": email,
                "limitIp": 3,
                "totalGB": total_bytes,
                "expiryTime": expiry_time,
                "enable": True,
                "tgId": "",
                "subId": "",
            }]
        })

        payload = {
            "id": inbound_id,
            "settings": settings,
        }

        data = await self._request("POST", "/panel/api/inbounds/addClient", json=payload)
        if data and data.get("success"):
            logger.info(
                f"✅ Клиент {email} ({client_uuid}) добавлен в inbound {inbound_id} "
                f"(трафик: {total_gb} ГБ)"
            )
            return client_uuid
        else:
            logger.error(f"❌ Ошибка добавления клиента: {data}")
            return None

    async def update_client(
        self,
        inbound_id: int,
        client_uuid: str,
        email: str,
        expiry_time: int = 0,
        total_gb: int = 0,
        enable: bool = True,
        flow: str = "xtls-rprx-vision",
    ) -> bool:
        """Обновляет параметры клиента."""
        total_bytes = int(total_gb * 1024 * 1024 * 1024) if total_gb > 0 else 0

        settings = json.dumps({
            "clients": [{
                "id": client_uuid,
                "flow": flow,
                "email": email,
                "limitIp": 3,
                "totalGB": total_bytes,
                "expiryTime": expiry_time,
                "enable": enable,
                "tgId": "",
                "subId": "",
            }]
        })

        payload = {
            "id": inbound_id,
            "settings": settings,
        }

        data = await self._request(
            "POST",
            f"/panel/api/inbounds/updateClient/{client_uuid}",
            json=payload,
        )
        return bool(data and data.get("success"))

    async def reset_client_traffic(
        self, inbound_id: int, email: str
    ) -> bool:
        """
        Сбрасывает трафик клиента (при продлении подписки).
        """
        data = await self._request(
            "POST",
            f"/panel/api/inbounds/{inbound_id}/resetClientTraffic/{email}",
        )
        if data and data.get("success"):
            logger.info(f"✅ Трафик сброшен для {email}")
            return True
        logger.warning(f"⚠️ Не удалось сбросить трафик для {email}: {data}")
        return False

    async def delete_client(self, inbound_id: int, client_uuid: str) -> bool:
        """Удаляет клиента из inbound'а."""
        data = await self._request(
            "POST",
            f"/panel/api/inbounds/{inbound_id}/delClient/{client_uuid}",
        )
        if data and data.get("success"):
            logger.info(f"✅ Клиент {client_uuid} удалён из inbound {inbound_id}")
            return True
        logger.error(f"❌ Ошибка удаления клиента: {data}")
        return False

    async def get_client_traffic(self, email: str) -> Optional[dict]:
        """Получает трафик клиента по email."""
        data = await self._request(
            "GET",
            f"/panel/api/inbounds/getClientTraffics/{email}",
        )
        if data and data.get("success"):
            return data.get("obj")
        return None

    async def get_online_clients(self) -> list:
        """Получает список онлайн клиентов."""
        data = await self._request("POST", "/panel/api/inbounds/onlines")
        if data and data.get("success"):
            return data.get("obj", []) or []
        return []

    async def count_clients(self, inbound_id: int) -> int:
        """Считает количество клиентов в inbound'е."""
        inbound = await self.get_inbound(inbound_id)
        if inbound:
            try:
                settings = json.loads(inbound.get("settings", "{}"))
                clients = settings.get("clients", [])
                return len(clients)
            except (json.JSONDecodeError, KeyError):
                pass
        return 0

    async def close(self):
        """Закрывает HTTP-сессию."""
        if self._session and not self._session.closed:
            await self._session.close()

"""
Асинхронный HTTP-клиент для Marzban Panel API.
Поддерживает JWT-авторизацию, управление пользователями VLESS, получение трафика.
"""
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

import aiohttp

logger = logging.getLogger(__name__)


class MarzbanClient:
    """Клиент для работы с Marzban REST API."""

    def __init__(self, api_url: str, username: str, password: str):
        self.api_url = api_url.rstrip("/")
        self.username = username
        self.password = password
        self._session: Optional[aiohttp.ClientSession] = None
        self._token: Optional[str] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        """Возвращает или создаёт HTTP-сессию."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(ssl=False),
            )
        return self._session

    async def login(self) -> bool:
        """Авторизация в Marzban — получение JWT-токена."""
        try:
            session = await self._get_session()
            async with session.post(
                f"{self.api_url}/api/admin/token",
                data={
                    "username": self.username,
                    "password": self.password,
                    "grant_type": "password",
                },
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    self._token = data.get("access_token")
                    logger.info(f"✅ Marzban авторизация успешна на {self.api_url}")
                    return True
                else:
                    text = await resp.text()
                    logger.error(f"❌ Marzban авторизация ошибка {resp.status}: {text}")
                    return False
        except Exception as e:
            logger.error(f"❌ Ошибка подключения к Marzban {self.api_url}: {e}")
            return False

    def _headers(self) -> dict:
        """Возвращает заголовки с JWT-токеном."""
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _request(self, method: str, path: str, **kwargs) -> Optional[dict]:
        """Выполняет запрос с автоматическим re-login при 401."""
        session = await self._get_session()
        url = f"{self.api_url}{path}"
        kwargs.setdefault("headers", self._headers())

        try:
            async with session.request(method, url, **kwargs) as resp:
                if resp.status == 401:
                    logger.info("🔄 Marzban токен истёк, повторная авторизация...")
                    if await self.login():
                        kwargs["headers"] = self._headers()
                        async with session.request(method, url, **kwargs) as resp2:
                            if resp2.status < 300:
                                return await resp2.json()
                            logger.error(f"❌ Marzban {method} {path}: {resp2.status}")
                            return None
                    return None

                if resp.status < 300:
                    return await resp.json()

                text = await resp.text()
                logger.error(f"❌ Marzban {method} {path}: {resp.status} — {text}")
                return None
        except Exception as e:
            logger.error(f"❌ Ошибка запроса Marzban {method} {url}: {e}")
            return None

    # ─── Управление пользователями ────────────────────────────

    async def add_user(
        self,
        username: str,
        client_uuid: Optional[str] = None,
        inbound_tags: Optional[list] = None,
        total_gb: int = 0,
        expiry_timestamp: int = 0,
        flow: str = "xtls-rprx-vision",
    ) -> Optional[dict]:
        """
        Создаёт нового пользователя в Marzban.

        Args:
            username: Уникальный логин пользователя (email/метка)
            client_uuid: UUID для VLESS (генерируется если не указан)
            inbound_tags: Список тегов inbound'ов (напр. ["VLESS TCP REALITY"])
            total_gb: Лимит трафика в ГБ (0 = безлимит)
            expiry_timestamp: Unix timestamp (секунды) истечения (0 = безлимит)
            flow: Тип flow для VLESS

        Returns:
            dict с данными пользователя или None
        """
        if client_uuid is None:
            client_uuid = str(uuid.uuid4())

        if inbound_tags is None:
            inbound_tags = ["VLESS TCP REALITY"]

        total_bytes = int(total_gb * 1024 * 1024 * 1024) if total_gb > 0 else 0

        proxies = {
            "vless": {
                "id": client_uuid,
                "flow": flow,
            }
        }

        # Формируем inbounds из тегов
        inbounds = {
            "vless": inbound_tags,
        }

        payload = {
            "username": username,
            "proxies": proxies,
            "inbounds": inbounds,
            "expire": expiry_timestamp if expiry_timestamp > 0 else None,
            "data_limit": total_bytes if total_bytes > 0 else 0,
            "data_limit_reset_strategy": "no_reset",
            "status": "active",
            "note": "",
            "on_hold_timeout": None,
            "on_hold_expire_duration": None,
        }

        data = await self._request("POST", "/api/user", json=payload)
        if data:
            logger.info(
                f"✅ Marzban пользователь {username} ({client_uuid}) создан "
                f"(трафик: {total_gb} ГБ)"
            )
            return data
        return None

    async def get_user(self, username: str) -> Optional[dict]:
        """Получает данные пользователя."""
        return await self._request("GET", f"/api/user/{username}")

    async def update_user(
        self,
        username: str,
        client_uuid: Optional[str] = None,
        inbound_tags: Optional[list] = None,
        total_gb: int = 0,
        expiry_timestamp: int = 0,
        status: str = "active",
        flow: str = "xtls-rprx-vision",
    ) -> bool:
        """Обновляет параметры пользователя."""
        total_bytes = int(total_gb * 1024 * 1024 * 1024) if total_gb > 0 else 0

        payload = {
            "expire": expiry_timestamp if expiry_timestamp > 0 else None,
            "data_limit": total_bytes if total_bytes > 0 else 0,
            "data_limit_reset_strategy": "no_reset",
            "status": status,
        }

        # Если передан UUID — обновляем proxies
        if client_uuid:
            payload["proxies"] = {
                "vless": {
                    "id": client_uuid,
                    "flow": flow,
                }
            }
            if inbound_tags:
                payload["inbounds"] = {"vless": inbound_tags}

        data = await self._request("PUT", f"/api/user/{username}", json=payload)
        return data is not None

    async def delete_user(self, username: str) -> bool:
        """Удаляет пользователя."""
        session = await self._get_session()
        url = f"{self.api_url}/api/user/{username}"
        try:
            async with session.request(
                "DELETE", url, headers=self._headers()
            ) as resp:
                if resp.status == 401:
                    if await self.login():
                        async with session.request(
                            "DELETE", url, headers=self._headers()
                        ) as resp2:
                            if resp2.status < 300:
                                logger.info(f"✅ Marzban пользователь {username} удалён")
                                return True
                    return False
                if resp.status < 300:
                    logger.info(f"✅ Marzban пользователь {username} удалён")
                    return True
                logger.error(f"❌ Ошибка удаления Marzban пользователя: {resp.status}")
                return False
        except Exception as e:
            logger.error(f"❌ Ошибка удаления Marzban пользователя: {e}")
            return False

    async def reset_user_traffic(self, username: str) -> bool:
        """Сбрасывает трафик пользователя."""
        session = await self._get_session()
        url = f"{self.api_url}/api/user/{username}/reset"
        try:
            async with session.request(
                "POST", url, headers=self._headers()
            ) as resp:
                if resp.status < 300:
                    logger.info(f"✅ Marzban трафик сброшен для {username}")
                    return True
                if resp.status == 401:
                    if await self.login():
                        async with session.request(
                            "POST", url, headers=self._headers()
                        ) as resp2:
                            if resp2.status < 300:
                                logger.info(f"✅ Marzban трафик сброшен для {username}")
                                return True
                logger.warning(f"⚠️ Marzban не удалось сбросить трафик: {resp.status}")
                return False
        except Exception as e:
            logger.warning(f"⚠️ Marzban ошибка сброса трафика: {e}")
            return False

    async def get_user_usage(self, username: str) -> Optional[dict]:
        """Получает трафик пользователя."""
        user = await self.get_user(username)
        if user:
            return {
                "up": user.get("used_traffic", 0),
                "down": 0,  # Marzban хранит суммарный трафик
                "total": user.get("used_traffic", 0),
                "limit": user.get("data_limit", 0),
            }
        return None

    async def get_users(self, offset: int = 0, limit: int = 500) -> list:
        """Получает список всех пользователей."""
        data = await self._request(
            "GET", f"/api/users?offset={offset}&limit={limit}"
        )
        if data and "users" in data:
            return data["users"]
        return []

    async def count_users(self) -> int:
        """Считает количество активных пользователей."""
        data = await self._request("GET", "/api/users?offset=0&limit=1")
        if data and "total" in data:
            return data["total"]
        return 0

    async def get_subscription_url(self, username: str) -> Optional[str]:
        """Получает URL подписки пользователя (содержит VLESS-ключ)."""
        user = await self.get_user(username)
        if user:
            sub_url = user.get("subscription_url")
            if sub_url:
                return f"{self.api_url}{sub_url}"
        return None

    async def get_node_settings(self) -> Optional[dict]:
        """Получает настройки Xray (inbounds) из Marzban."""
        return await self._request("GET", "/api/core/config")

    async def close(self):
        """Закрывает HTTP-сессию."""
        if self._session and not self._session.closed:
            await self._session.close()

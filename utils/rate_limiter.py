"""
Rate Limiter — ограничение частоты запросов от одного пользователя.
Скользящее окно in-memory для защиты от спама.
"""
import time
from collections import defaultdict
from typing import Optional


class RateLimiter:
    """
    Ограничитель частоты запросов на основе скользящего окна.

    Использование:
        limiter = RateLimiter(max_requests=30, window_seconds=60)
        if not limiter.is_allowed(user_id):
            # Пользователь превысил лимит
    """

    def __init__(self, max_requests: int, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._requests: dict[int, list[float]] = defaultdict(list)

    def is_allowed(self, user_id: int) -> bool:
        """
        Проверяет, может ли пользователь выполнить запрос.
        Возвращает True если запрос разрешён.
        """
        now = time.time()
        window_start = now - self.window_seconds

        # Удаляем старые записи за пределами окна
        self._requests[user_id] = [
            ts for ts in self._requests[user_id] if ts > window_start
        ]

        if len(self._requests[user_id]) >= self.max_requests:
            return False

        self._requests[user_id].append(now)
        return True

    def get_retry_after(self, user_id: int) -> Optional[float]:
        """Возвращает количество секунд до освобождения слота."""
        if not self._requests.get(user_id):
            return None

        now = time.time()
        window_start = now - self.window_seconds
        timestamps = [ts for ts in self._requests[user_id] if ts > window_start]

        if len(timestamps) < self.max_requests:
            return None

        # Самый старый запрос в окне — когда он выйдет из окна
        oldest = min(timestamps)
        return max(0, oldest + self.window_seconds - now)

    def cleanup(self):
        """Очистка старых записей для экономии памяти."""
        now = time.time()
        window_start = now - self.window_seconds
        empty_keys = []

        for user_id in self._requests:
            self._requests[user_id] = [
                ts for ts in self._requests[user_id] if ts > window_start
            ]
            if not self._requests[user_id]:
                empty_keys.append(user_id)

        for key in empty_keys:
            del self._requests[key]

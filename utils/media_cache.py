"""
Кэш file_id для медиафайлов.
Telegram позволяет отправлять файлы по file_id без повторной загрузки.
Первая отправка загружает файл, все последующие — мгновенные.
"""
import os
import logging
from aiogram.types import FSInputFile

logger = logging.getLogger(__name__)

# Глобальный кэш: path → file_id
_file_id_cache: dict[str, str] = {}


def get_cached_photo(path: str):
    """Возвращает file_id или FSInputFile для фото."""
    if path in _file_id_cache:
        return _file_id_cache[path]
    if os.path.exists(path):
        return FSInputFile(path)
    return None


def get_cached_video(path: str):
    """Возвращает file_id или FSInputFile для видео."""
    if path in _file_id_cache:
        return _file_id_cache[path]
    if os.path.exists(path):
        return FSInputFile(path)
    return None


def cache_file_id(path: str, file_id: str):
    """Сохраняет file_id в кэш после успешной отправки."""
    _file_id_cache[path] = file_id
    logger.info(f"📎 Закэширован file_id для {path}")

"""
Инициализация базы данных и фабрика сессий.
Включает auto_migrate для безопасного добавления новых колонок в SQLite.
"""
import os
import logging
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import text
from database.models import Base
from config import DATABASE_URL

logger = logging.getLogger(__name__)

# Создаём папку для БД, если её нет
db_path = DATABASE_URL.replace("sqlite+aiosqlite:///", "")
db_dir = os.path.dirname(db_path)
if db_dir and not os.path.exists(db_dir):
    os.makedirs(db_dir, exist_ok=True)

engine = create_async_engine(DATABASE_URL, echo=False)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def init_db():
    """Создаёт все таблицы в базе данных."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Безопасная миграция — добавляет новые колонки
    await auto_migrate()


async def auto_migrate():
    """
    Безопасно добавляет новые колонки в существующие таблицы.
    Для SQLite — ALTER TABLE ADD COLUMN (без IF NOT EXISTS, ловим ошибку).
    """
    migrations = [
        # (таблица, колонка, тип SQL, значение по умолчанию)
        ("subscriptions", "trial_notification_sent", "BOOLEAN", "0"),
        ("subscriptions", "notification_level", "INTEGER", "0"),
    ]

    async with engine.begin() as conn:
        for table, column, col_type, default in migrations:
            try:
                await conn.execute(
                    text(f"ALTER TABLE {table} ADD COLUMN {column} {col_type} DEFAULT {default}")
                )
                logger.info(f"✅ Миграция: добавлена колонка {table}.{column}")
            except Exception:
                # Колонка уже существует — нормально
                pass


async def get_session() -> AsyncSession:
    """Возвращает новую сессию (используйте как async with)."""
    async with async_session() as session:
        return session

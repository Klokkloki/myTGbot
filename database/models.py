"""
SQLAlchemy модели базы данных.
"""
from datetime import datetime
from sqlalchemy import (
    Column, Integer, BigInteger, String, Boolean, Float,
    DateTime, ForeignKey, Text, Index
)
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    """Telegram-пользователь."""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    telegram_id = Column(BigInteger, unique=True, nullable=False, index=True)
    username = Column(String(255), nullable=True)
    first_name = Column(String(255), nullable=True)
    referral_code = Column(String(20), unique=True, nullable=False, index=True)
    referred_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    months_paid = Column(Integer, default=0)  # сколько всего месяцев оплатил
    total_paid = Column(Float, default=0.0)
    is_blocked = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    subscriptions = relationship("Subscription", back_populates="user", lazy="selectin")
    payments = relationship("Payment", back_populates="user", lazy="selectin")
    referrer = relationship("User", remote_side="User.id", lazy="selectin")


class Server(Base):
    """VPS-сервер с 3X-UI / Marzban панелью."""
    __tablename__ = "servers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    api_url = Column(String(500), nullable=False)
    username = Column(String(100), nullable=False)
    password = Column(String(255), nullable=False)
    inbound_id = Column(Integer, nullable=False)
    panel_type = Column(String(20), default="3xui")  # 3xui / marzban
    domain = Column(String(255), nullable=False)      # домен/ip для ключа
    port = Column(Integer, default=443)
    max_clients = Column(Integer, default=50)
    current_clients = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    priority = Column(Integer, default=1)  # чем выше — тем приоритетнее
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    subscriptions = relationship("Subscription", back_populates="server", lazy="selectin")


class Subscription(Base):
    """Подписка пользователя (VLESS-ключ)."""
    __tablename__ = "subscriptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    server_id = Column(Integer, ForeignKey("servers.id"), nullable=False)
    client_uuid = Column(String(36), unique=True, nullable=False)
    client_email = Column(String(255), unique=True, nullable=False)
    vless_key = Column(Text, nullable=False)
    plan_type = Column(String(20), nullable=False)  # trial/1month/3months/6months/12months
    expires_at = Column(DateTime, nullable=False)
    is_active = Column(Boolean, default=True)
    trial_notification_sent = Column(Boolean, default=False)  # уведомление об истечении триала
    notification_level = Column(Integer, default=0) # 0=none, 1=3d, 2=1d, 3=6h, 4=3h
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    user = relationship("User", back_populates="subscriptions")
    server = relationship("Server", back_populates="subscriptions")

    __table_args__ = (
        Index("ix_sub_user_active", "user_id", "is_active"),
    )


class Payment(Base):
    """Платёж."""
    __tablename__ = "payments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    subscription_id = Column(Integer, ForeignKey("subscriptions.id"), nullable=True)
    amount = Column(Float, nullable=False)
    plan_type = Column(String(20), nullable=False)
    status = Column(String(20), default="pending")  # pending / confirmed / rejected
    confirmed_by = Column(BigInteger, nullable=True)  # admin telegram_id
    screenshot_file_id = Column(String(255), nullable=True)
    yookassa_payment_id = Column(String(100), nullable=True, index=True)  # ID платежа ЮKassa
    created_at = Column(DateTime, default=datetime.utcnow)
    confirmed_at = Column(DateTime, nullable=True)

    # Relationships
    user = relationship("User", back_populates="payments")
    subscription = relationship("Subscription", lazy="selectin")


class Referral(Base):
    """Реферальная связь."""
    __tablename__ = "referrals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    referrer_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    referred_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True)
    referred_paid = Column(Boolean, default=False)
    bonus_granted = Column(Boolean, default=False)            # бонус реферера (+14 дней)
    referred_bonus_granted = Column(Boolean, default=False)   # бонус приглашённого (+7 дней)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    referrer = relationship("User", foreign_keys=[referrer_id], lazy="selectin")
    referred = relationship("User", foreign_keys=[referred_id], lazy="selectin")

    __table_args__ = (
        Index("ix_ref_referrer", "referrer_id"),
    )


class SupportTicket(Base):
    """Тикет поддержки."""
    __tablename__ = "support_tickets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    message = Column(Text, nullable=False)
    message_id = Column(BigInteger, nullable=True)  # ID сообщения в чате с юзером
    admin_reply = Column(Text, nullable=True)
    status = Column(String(20), default="open")  # open / answered / closed
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", lazy="selectin")

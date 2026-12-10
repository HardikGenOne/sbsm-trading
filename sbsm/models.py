from sqlalchemy import BigInteger, Boolean, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    initial: Mapped[int] = mapped_column(BigInteger)
    cash: Mapped[int] = mapped_column(BigInteger)
    reserved: Mapped[int] = mapped_column(BigInteger, default=0)
    unsettled: Mapped[int] = mapped_column(BigInteger, default=0)
    realized: Mapped[int] = mapped_column(BigInteger, default=0)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    reconciliation_required: Mapped[bool] = mapped_column(Boolean, default=False)
    worker_heartbeat_ms: Mapped[int] = mapped_column(BigInteger, default=0)


class FeedPreference(Base):
    __tablename__ = "feed_preference"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(12))
    selected_ms: Mapped[int] = mapped_column(BigInteger)


class Event(Base):
    __tablename__ = "signals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(1200), unique=True)
    cycle_id: Mapped[str] = mapped_column(String(1200), index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    action: Mapped[str] = mapped_column(String(20))
    payload: Mapped[dict] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64))
    received_ms: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(40), default="QUEUED", index=True)
    reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    decision: Mapped[dict] = mapped_column(JSON, default=dict)


class Conflict(Base):
    __tablename__ = "signal_conflicts"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(1200))
    received_ms: Mapped[int] = mapped_column(BigInteger)
    payload: Mapped[dict] = mapped_column(JSON)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    signal_id: Mapped[int] = mapped_column(unique=True)
    cycle_id: Mapped[str] = mapped_column(String(1200), index=True)
    symbol: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)
    created_ms: Mapped[int] = mapped_column(BigInteger)
    eligible_ms: Mapped[int] = mapped_column(BigInteger)
    expires_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    budget: Mapped[int] = mapped_column(BigInteger, default=0)
    reserved_left: Mapped[int] = mapped_column(BigInteger, default=0)
    reference_paise: Mapped[int] = mapped_column(BigInteger)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    filled_quantity: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_quote_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fixed_fee_charged: Mapped[bool] = mapped_column(Boolean, default=False)


class Position(Base):
    __tablename__ = "positions"
    cycle_id: Mapped[str] = mapped_column(String(1200), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[int] = mapped_column(BigInteger, default=0)
    realized: Mapped[int] = mapped_column(BigInteger, default=0)
    opened_ms: Mapped[int] = mapped_column(BigInteger)
    closed_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class Quote(Base):
    __tablename__ = "quotes"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    source: Mapped[str] = mapped_column(String(16))
    asof_ms: Mapped[int] = mapped_column(BigInteger, index=True)
    observed_ms: Mapped[int] = mapped_column(BigInteger)
    bid: Mapped[int] = mapped_column(BigInteger)
    ask: Mapped[int] = mapped_column(BigInteger)
    bid_quantity: Mapped[int] = mapped_column(Integer)
    ask_quantity: Mapped[int] = mapped_column(Integer)
    last: Mapped[int] = mapped_column(BigInteger)
    tick: Mapped[int] = mapped_column(Integer)
    bid_used: Mapped[int] = mapped_column(Integer, default=0)
    ask_used: Mapped[int] = mapped_column(Integer, default=0)


class Fill(Base):
    __tablename__ = "fills"
    __table_args__ = (UniqueConstraint("order_id", "quote_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(index=True)
    quote_id: Mapped[str] = mapped_column(String(64))
    cycle_id: Mapped[str] = mapped_column(String(1200))
    symbol: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[int] = mapped_column(BigInteger)
    fees: Mapped[int] = mapped_column(BigInteger)
    realized: Mapped[int] = mapped_column(BigInteger, default=0)
    filled_ms: Mapped[int] = mapped_column(BigInteger)


class Ledger(Base):
    __tablename__ = "ledger"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    time_ms: Mapped[int] = mapped_column(BigInteger)
    order_id: Mapped[int | None] = mapped_column(nullable=True)
    cash_delta: Mapped[int] = mapped_column(BigInteger, default=0)
    reserve_delta: Mapped[int] = mapped_column(BigInteger, default=0)
    unsettled_delta: Mapped[int] = mapped_column(BigInteger, default=0)
    realized_delta: Mapped[int] = mapped_column(BigInteger, default=0)
    cash_after: Mapped[int] = mapped_column(BigInteger)
    reserved_after: Mapped[int] = mapped_column(BigInteger)
    unsettled_after: Mapped[int] = mapped_column(BigInteger)
    realized_after: Mapped[int] = mapped_column(BigInteger)


class Settlement(Base):
    __tablename__ = "settlements"
    id: Mapped[int] = mapped_column(primary_key=True)
    fill_id: Mapped[int] = mapped_column(unique=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    available_ms: Mapped[int] = mapped_column(BigInteger)
    released: Mapped[bool] = mapped_column(Boolean, default=False)


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    time_ms: Mapped[int] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[str] = mapped_column(Text)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(160), unique=True)
    created_ms: Mapped[int] = mapped_column(BigInteger)
    due_ms: Mapped[int] = mapped_column(BigInteger, index=True)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    body: Mapped[str] = mapped_column(Text)
    bot_id: Mapped[str] = mapped_column(String(40))
    chat_id: Mapped[str] = mapped_column(String(40))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_until_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    sent_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)


class NotificationState(Base):
    __tablename__ = "notification_state"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class WebhookReceipt(Base):
    __tablename__ = "webhook_receipts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    receipt_key: Mapped[str] = mapped_column(String(64), unique=True)
    received_ms: Mapped[int] = mapped_column(BigInteger, index=True)
    kind: Mapped[str] = mapped_column(String(12))
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), index=True)
    result: Mapped[dict] = mapped_column(JSON)


class BrokerCredential(Base):
    """Encrypted token and renewal lease; never exposed through generic row APIs."""
    __tablename__ = "broker_credentials"
    id: Mapped[int] = mapped_column(primary_key=True)
    encrypted_token: Mapped[str] = mapped_column(Text)
    seed_fingerprint: Mapped[str] = mapped_column(String(64))
    client_fingerprint: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int] = mapped_column(Integer)
    expires_ms: Mapped[int] = mapped_column(BigInteger)
    renewed_ms: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(24))
    lease_until_ms: Mapped[int] = mapped_column(BigInteger)
    next_attempt_ms: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(64))


class BreezeCredential(Base):
    """Encrypted browser session and pinned account; never returned by row APIs."""
    __tablename__ = "breeze_credentials"
    id: Mapped[int] = mapped_column(primary_key=True)
    app_fingerprint: Mapped[str] = mapped_column(String(64))
    account_fingerprint: Mapped[str] = mapped_column(String(64))
    encrypted_token: Mapped[str] = mapped_column(Text)
    updated_ms: Mapped[int] = mapped_column(BigInteger)
    expires_ms: Mapped[int] = mapped_column(BigInteger)


class BreezeLogin(Base):
    __tablename__ = "breeze_logins"
    challenge: Mapped[str] = mapped_column(String(64), primary_key=True)
    app_fingerprint: Mapped[str] = mapped_column(String(64))
    account_fingerprint: Mapped[str] = mapped_column(String(64))
    started_ms: Mapped[int] = mapped_column(BigInteger)
    expires_ms: Mapped[int] = mapped_column(BigInteger)
    used: Mapped[bool] = mapped_column(Boolean)

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class SagaRun(Base):
    __tablename__ = "saga_runs"
    idpk: Mapped[str] = mapped_column(String(64), primary_key=True)
    cycle_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(8))
    bid_idpk: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(32), default="running")
    swap_id: Mapped[str | None] = mapped_column(String(128))
    closes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reserved: Mapped[int] = mapped_column(Integer, default=0)
    released: Mapped[bool] = mapped_column(Boolean, default=False)
    input: Mapped[dict] = mapped_column(JSONB)
    reason: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())
    terminal_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))


class SagaTransition(Base):
    __tablename__ = "saga_transitions"
    id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(128), unique=True)
    idpk: Mapped[str] = mapped_column(String(64), index=True)
    cycle_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(8))
    state: Mapped[str] = mapped_column(String(64))
    terminal: Mapped[bool] = mapped_column(Boolean)
    swap_id: Mapped[str | None] = mapped_column(String(128))
    ts: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())


class SagaWalletPermit(Base):
    __tablename__ = "saga_wallet_permits"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

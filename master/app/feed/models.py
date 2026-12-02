"""Tablas propias del feed: los tickets del stream y las alertas que llegan por webhook.

Son tablas nuevas: `create_all` las crea en el arranque y no necesitan migración. Las demás
fuentes del feed (outbox, message_log, wallet_events, cycle_market_messages y
saga_transitions) son de otros módulos y el feed solo las lee.
"""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class FeedTicket(Base):
    """Un ticket para abrir el stream SSE, de un solo uso y de vida corta.

    Se guarda el hash, no el ticket: quien lea la tabla no puede abrir un stream con lo que
    encuentre. El ticket viaja en la URL (EventSource no manda headers), así que puede quedar
    en un log; por eso sirve una sola vez y vence en segundos.
    """

    __tablename__ = "feed_tickets"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    # `sub` del JWT con que se pidió, para saber quién abrió cada stream.
    subject: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Alert(Base):
    """Una notificación de alerta: un cambio de estado de un issue de New Relic.

    New Relic avisa cada transición del issue (ACTIVATED, ACKNOWLEDGED, CLOSED) y reintenta si
    no recibe un 2xx. `dedupe_key` (issue, estado y momento) hace que un reintento no deje dos
    filas. `source` deja lugar a alertas que levante el propio master.
    """

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    source: Mapped[str] = mapped_column(String(32), default="newrelic", server_default="newrelic")
    issue_id: Mapped[str] = mapped_column(String(128), index=True)
    title: Mapped[str] = mapped_column(String(512))
    state: Mapped[str] = mapped_column(String(32))
    priority: Mapped[str | None] = mapped_column(String(32), nullable=True)
    condition_names: Mapped[list] = mapped_column(JSONB, default=list)
    policy_names: Mapped[list] = mapped_column(JSONB, default=list)
    issue_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # El cuerpo completo tal como llegó, para el runbook y para depurar el template del webhook.
    payload: Mapped[dict] = mapped_column(JSONB)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

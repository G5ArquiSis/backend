"""Feed en tiempo real del panel (RF01 de la E3): ticket y stream SSE.

El ticket se pide por API Gateway con el JWT de Auth0, como cualquier ruta de la API. El
stream no pasa por el gateway: una HTTP API de API Gateway no hace streaming (junta la
respuesta completa y corta la integración a los 30 s). El navegador abre
`https://melchort.me/feed/stream?ticket=...` directo contra Nginx y master valida el ticket.
Decisión y alternativas: docs/adr/0009-feed-sse.md.
"""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_session, new_session
from app.feed.auth import hash_ticket, new_ticket, subject_from_authorization
from app.feed.cursor import MAX_CURSOR_LENGTH, FeedCursor
from app.feed.reader import FeedReader
from app.feed.repository import consume_ticket, issue_ticket
from app.feed.schemas import FeedTicketOut
from app.feed.stream import SLOTS, StreamLimits, event_stream

logger = logging.getLogger(__name__)

router = APIRouter(tags=["feed"])

SessionDependency = Annotated[AsyncSession, Depends(get_session)]
SettingsDependency = Annotated[Settings, Depends(get_settings)]

# Un ticket de new_ticket() mide 43 caracteres; algo mucho más largo no salió de acá.
_MAX_TICKET_LENGTH = 128

_STREAM_OK = {
    "description": (
        "Stream SSE. Cada evento trae `id` (cursor para retomar), `event` (categoría: market, "
        "wallet, saga, alert o cycle) y `data` (JSON del evento). Avisos sin `id`: "
        "`session-expired` (pedir otro ticket) y `feed-error` (reintentar con espera)."
    ),
    "content": {"text/event-stream": {"schema": {"type": "string"}}},
}


@router.post("/feed/ticket", status_code=status.HTTP_201_CREATED)
async def create_feed_ticket(
    request: Request, session: SessionDependency, settings: SettingsDependency
) -> FeedTicketOut:
    """Ticket para abrir el feed con EventSource, que no puede mandar el header Authorization.

    Sirve una sola vez y vence en `FEED_TICKET_TTL_SECONDS` (30 s por defecto). Para
    reconectarse, el panel pide otro ticket y manda el último `id` recibido en `lastEventId`.
    """
    ticket = new_ticket()
    subject = subject_from_authorization(request.headers.get("authorization"))
    expires_at = await issue_ticket(
        session, hash_ticket(ticket), subject, datetime.now(UTC), settings.feed_ticket_ttl_seconds
    )
    return FeedTicketOut(ticket=ticket, expires_at=expires_at, stream_url=settings.feed_stream_url)


@router.get("/feed/stream", response_class=StreamingResponse, responses={200: _STREAM_OK})
async def stream_feed(
    request: Request,
    settings: SettingsDependency,
    last_event_id: Annotated[
        str | None,
        Query(
            alias="lastEventId",
            max_length=MAX_CURSOR_LENGTH,
            description="Último `id` recibido, al abrir un EventSource nuevo tras un corte",
        ),
    ] = None,
    last_event_id_header: Annotated[
        str | None,
        Header(
            alias="Last-Event-ID",
            max_length=MAX_CURSOR_LENGTH,
            description="Lo manda el navegador cuando EventSource se reconecta solo",
        ),
    ] = None,
) -> StreamingResponse:
    """Eventos del nodo en tiempo real: mercado, wallet, sagas y alertas.

    Se autentica con `ticket` (de `POST /feed/ticket`) en la URL. Sin `lastEventId` parte con
    los últimos eventos de cada fuente; con él, retoma justo después sin perder intermedios.
    """
    # El cupo se revisa antes de gastar el ticket: un 503 no obliga a pedir otro.
    if SLOTS.active >= settings.feed_max_streams:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Demasiados feeds abiertos en esta réplica",
            headers={"Retry-After": "30"},
        )
    ticket = request.query_params.get("ticket")
    owner = None
    if ticket and len(ticket) <= _MAX_TICKET_LENGTH:
        async with new_session() as session:
            owner = await consume_ticket(session, hash_ticket(ticket), datetime.now(UTC))
    if owner is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Ticket inválido, vencido o ya usado: pedir otro en POST /feed/ticket",
        )

    # Si vienen los dos, gana el header: el navegador lo pone con el último id que recibió.
    cursor = FeedCursor.parse(last_event_id_header or last_event_id)
    logger.info("feed abierto por %s desde %s", owner.subject or "?", cursor.format() or "cero")
    limits = StreamLimits(
        poll_seconds=settings.feed_poll_seconds,
        keepalive_seconds=settings.feed_keepalive_seconds,
        max_seconds=settings.feed_max_stream_seconds,
    )
    return StreamingResponse(
        event_stream(FeedReader(new_session, settings), cursor, limits, request.is_disconnected),
        media_type="text/event-stream",
        # X-Accel-Buffering: Nginx entrega cada evento apenas llega, sin juntarlos.
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )

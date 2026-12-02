"""I3: endpoints privados para tareas; no se exponen vía gateway público."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_session
from app.feed.auth import bearer_token, token_matches
from app.saga import repository as repo

Session = Annotated[AsyncSession, Depends(get_session)]
Config = Annotated[Settings, Depends(get_settings)]


async def require_saga_token(request: Request, settings: Config) -> None:
    """ADR 0010: Nginx expone /internal/saga/ a la Lambda; el token compartido la protege.

    Corre antes de validar el cuerpo. Connector, que llama por la red de Docker, manda el mismo.
    """
    if not settings.saga_internal_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Saga sin configurar (SAGA_INTERNAL_TOKEN)",
        )
    presented = bearer_token(request.headers.get("authorization"))
    if not token_matches(settings.saga_internal_token, presented):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token inválido")


router = APIRouter(
    prefix="/internal/saga", tags=["saga-internal"], dependencies=[Depends(require_saga_token)]
)


class Command(BaseModel):
    model_config = ConfigDict(extra="allow")
    idpk: UUID
    cycleId: str = Field(min_length=1, max_length=64)
    role: Literal["seller", "buyer"]


class Transition(Command):
    state: str = Field(min_length=1, max_length=64)
    eventId: str = Field(min_length=1, max_length=128)
    terminal: bool
    swapId: str | None = None


class Permit(BaseModel):
    kind: Literal["read", "write"]


async def execute(session, operation):
    try:
        response = await operation
        await session.commit()
        return response
    except (repo.Conflict, KeyError, ValueError) as error:
        await session.rollback()
        raise HTTPException(409, str(error)) from error


@router.post("/reserve")
async def reserve(data: Command, session: Session, settings: Config):
    if not settings.saga_enabled:
        raise HTTPException(409, "SAGA_ENABLED=false")
    return await execute(session, repo.reserve(session, data.model_dump(mode="json"), settings))


@router.post("/compensate")
async def compensate(data: Command, session: Session, settings: Config):
    return await execute(session, repo.compensate(session, data.model_dump(mode="json"), settings))


@router.post("/result")
async def result(data: Command, session: Session):
    return await execute(session, repo.result(session, data.model_dump(mode="json")))


@router.post("/transition")
async def transition(data: Transition, session: Session):
    return await execute(session, repo.transition(session, data.model_dump(mode="json")))


@router.post("/notify")
async def notify(data: Command, session: Session, settings: Config):
    return await execute(session, repo.notify(session, data.model_dump(mode="json"), settings))


@router.post("/rate-permit")
async def permit(data: Permit, session: Session):
    return await execute(session, repo.rate_permit(session, data.kind, datetime.now(UTC)))


@router.get("/signals")
async def signals(session: Session):
    return await repo.signals(session, datetime.now(UTC))


@router.post("/observation")
async def observation(data: Command, session: Session):
    return await execute(session, repo.observation(session, data.model_dump(mode="json")))


class TokenRegistration(BaseModel):
    executionId: str = Field(min_length=1, max_length=64)
    taskToken: str = Field(min_length=1, max_length=4096)
    operationKey: str | None = None
    swapId: str | None = None
    expiresAt: str


@router.post("/tokens")
async def register_callback(data: TokenRegistration, session: Session):
    from app.saga.callbacks import register_token

    return await execute(session, register_token(session, data.model_dump()))


@router.post("/start/{message_id}")
async def start_execution(message_id: int, session: Session):
    from app.saga.gateway import GatewayUnavailable
    from app.saga.relay import start_outbox

    try:
        return await execute(session, start_outbox(session, message_id))
    except GatewayUnavailable as error:
        await session.rollback()
        raise HTTPException(503, "SagaGateway no disponible") from error


@router.get("/relay-signals")
async def relay_signals(session: Session):
    from app.saga.relay import outbox_signals

    return await outbox_signals(session, datetime.now(UTC))


@router.get("/callback-signals")
async def callback_signals(session: Session):
    from sqlalchemy import func, select

    from app.saga.callbacks import SagaCallback

    rows = (
        await session.execute(
            select(SagaCallback.status, func.count()).group_by(SagaCallback.status)
        )
    ).all()
    return {"counts": dict(rows)}

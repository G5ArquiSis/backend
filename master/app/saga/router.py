"""endpoints privados para tareas; no se exponen vía gateway público."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_session
from app.saga import repository as repo

router = APIRouter(prefix="/internal/saga", tags=["saga-internal"])
Session = Annotated[AsyncSession, Depends(get_session)]
Config = Annotated[Settings, Depends(get_settings)]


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

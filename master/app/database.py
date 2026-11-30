"""Capa de datos de master: conexión a Postgres y ciclo de vida de las sesiones.

Todo el uso de SQLAlchemy vive en este módulo y en `repository.py` (CLAUDE.md
seccion 8): si cambiara el ORM, el impacto queda contenido en esos dos archivos y
no esparcido por los routers.

Las queries del historial están en `repository.py`, que es la misma capa separada
por tamaño, no una capa nueva (seccion 4.3).
"""

from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.models import Base

# La construcción del acceso a la base queda separada de su uso (seccion 10):
# este módulo la ensambla una vez y el resto de la app solo pide sesiones.
_engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
_session_factory = async_sessionmaker(_engine, expire_on_commit=False)
# Expuesto para las migraciones, que necesitan una conexión propia y no una sesión.
engine = _engine


async def get_session() -> AsyncIterator[AsyncSession]:
    """Entrega una sesión por request y la cierra al terminar."""
    async with _session_factory() as session:
        yield session


def new_session() -> AsyncSession:
    """Sesión suelta para quien no vive dentro de un request corto.

    El feed SSE (app/feed) la usa: un stream dura minutos, y una sesión de `get_session`
    retendría una conexión del pool todo ese tiempo. Se usa con `async with`.
    """
    return _session_factory()


async def create_schema() -> None:
    """Crea las tablas que falten.

    E0 no necesita migraciones versionadas: el esquema es una sola tabla y aún no
    hay datos en producción que preservar.
    """
    async with _engine.begin() as connection:
        # Las dos réplicas arrancan a la vez: sin este lock, las dos crean la misma tabla
        # nueva y una muere con UniqueViolation (pg_type). Con él, la segunda espera y
        # encuentra las tablas ya creadas. Se suelta al terminar la transacción.
        await connection.execute(text("SELECT pg_advisory_xact_lock(21730001)"))
        await connection.run_sync(Base.metadata.create_all)


async def ping(session: AsyncSession) -> None:
    """Verifica que Postgres responde. Levanta si la conexión no está sana."""
    await session.execute(text("SELECT 1"))

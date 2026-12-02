"""Webhook de New Relic: las alertas disparadas entran al feed del panel (RNF01 y RF01, E3).

Es la única ruta de `/internal/` que llega desde afuera: la llama New Relic, no connector.
Nginx la deja pasar (location exacta) y master exige el token compartido en
`Authorization: Bearer`. No es parte de la API pública ni del OpenAPI de contratos.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_session
from app.feed.alerts import alert_values
from app.feed.auth import bearer_token, token_matches
from app.feed.repository import record_alert
from app.feed.schemas import AlertReceived, AlertWebhookIn

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["internal"])

SessionDependency = Annotated[AsyncSession, Depends(get_session)]
SettingsDependency = Annotated[Settings, Depends(get_settings)]


async def require_webhook_token(request: Request, settings: SettingsDependency) -> None:
    """Corre antes de validar el cuerpo: sin token, ni siquiera se dice qué campos faltan."""
    if not settings.alerts_webhook_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook de alertas sin configurar (ALERTS_WEBHOOK_TOKEN)",
        )
    presented = bearer_token(request.headers.get("authorization"))
    if not token_matches(settings.alerts_webhook_token, presented):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token inválido")


@router.post(
    "/alerts",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_webhook_token)],
)
async def receive_alert(alert: AlertWebhookIn, session: SessionDependency) -> AlertReceived:
    """Guarda una notificación de un workflow de New Relic en `alerts`.

    Idempotente: el reintento de una misma notificación responde `duplicate: true` y no deja
    otra fila. El feed la muestra en la categoría `alert`.
    """
    values = alert_values(alert)
    alert_id, duplicate = await record_alert(session, values)
    if not duplicate:
        logger.info("alerta %s (%s): %s", values["state"], values["issue_id"], values["title"])
    return AlertReceived(id=alert_id, duplicate=duplicate)

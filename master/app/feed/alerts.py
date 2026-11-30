"""De la notificación de New Relic a una fila de `alerts`. Módulo puro."""

from typing import Any

from app.feed.schemas import AlertWebhookIn

NEW_RELIC = "newrelic"
_DEFAULT_TITLE = "Alerta de New Relic"


def alert_values(alert: AlertWebhookIn) -> dict[str, Any]:
    """Columnas de la fila. La llave de deduplicación es issue + estado + momento del cambio.

    Un reintento de New Relic trae los tres iguales y no deja otra fila; una transición nueva
    del mismo issue (ACTIVATED y después CLOSED) sí, porque cambia el estado.
    """
    conditions = [name for name in alert.alert_condition_names or [] if name]
    policies = [name for name in alert.alert_policy_names or [] if name]
    moment = alert.updated_at if alert.updated_at is not None else alert.created_at
    stamp = "" if moment is None else str(moment)
    title = alert.title or (conditions[0] if conditions else _DEFAULT_TITLE)
    return {
        "dedupe_key": f"{alert.id}:{alert.state.upper()}:{stamp}"[:200],
        "source": NEW_RELIC,
        "issue_id": alert.id,
        "title": title[:512],
        "state": alert.state.upper(),
        "priority": alert.priority.upper()[:32] if alert.priority else None,
        "condition_names": conditions,
        "policy_names": policies,
        "issue_url": alert.issue_url,
        "payload": alert.model_dump(mode="json", by_alias=True),
    }

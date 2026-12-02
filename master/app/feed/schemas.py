"""DTOs del feed: lo que entra y sale por HTTP, sin lógica."""

from datetime import datetime

from pydantic import ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.schemas import CamelCaseModel


class FeedTicketOut(CamelCaseModel):
    """Ticket de un solo uso para abrir el feed: `{streamUrl}?ticket={ticket}`."""

    ticket: str
    expires_at: datetime
    stream_url: str


class AlertWebhookIn(CamelCaseModel):
    """Notificación de un issue de New Relic, con el template por defecto del destino webhook.

    Se aceptan campos extra (el template se puede editar sin tocar master); se guardan en
    `alerts.payload`. Solo `id` (issueId) y `state` son obligatorios.
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="allow")

    id: str = Field(min_length=1, max_length=128)
    state: str = Field(min_length=1, max_length=32)
    title: str | None = None
    priority: str | None = None
    issue_url: str | None = None
    alert_condition_names: list[str] | None = None
    alert_policy_names: list[str] | None = None
    # Epoch en milisegundos, como los manda New Relic ({{ createdAt }} y {{ updatedAt }}).
    created_at: int | None = None
    updated_at: int | None = None


class AlertReceived(CamelCaseModel):
    """`duplicate` es true si esa misma notificación ya estaba (New Relic reintentó)."""

    id: int | None
    duplicate: bool

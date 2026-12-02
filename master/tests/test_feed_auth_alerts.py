"""Ticket del feed, token del webhook y notificaciones de New Relic. Tests puros, sin base."""

import jwt
import pytest
from pydantic import ValidationError

from app.feed.alerts import alert_values
from app.feed.auth import (
    bearer_token,
    hash_ticket,
    new_ticket,
    subject_from_authorization,
    token_matches,
)
from app.feed.schemas import AlertWebhookIn

# Cuerpo con el template por defecto de un destino webhook de New Relic.
NEW_RELIC_BODY = {
    "id": "c8a9f2d0-1111-2222-3333-444455556666",
    "issueUrl": "https://radar-api.service.newrelic.com/accounts/1/issues/c8a9f2d0",
    "title": "Outbox con atraso",
    "priority": "critical",
    "impactedEntities": ["energyshark-master"],
    "totalIncidents": 1,
    "state": "activated",
    "trigger": "STATE_CHANGE",
    "isCorrelated": False,
    "createdAt": 1764601200000,
    "updatedAt": 1764601230000,
    "sources": ["newrelic"],
    "alertPolicyNames": ["EnergyShark E3"],
    "alertConditionNames": ["ES-05 Outbox con atraso"],
    "workflowName": "EnergyShark al feed",
}


def test_tickets_are_random_and_only_their_hash_is_stored() -> None:
    first, second = new_ticket(), new_ticket()
    assert first != second and len(first) >= 40
    assert hash_ticket(first) == hash_ticket(first)
    assert len(hash_ticket(first)) == 64 and first not in hash_ticket(first)


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Bearer abc", "abc"),
        ("bearer   abc  ", "abc"),
        ("Basic abc", None),
        ("Bearer", None),
        ("", None),
        (None, None),
    ],
)
def test_bearer_token(header, expected) -> None:
    assert bearer_token(header) == expected


def test_subject_comes_from_the_jwt_without_verifying_it() -> None:
    token = jwt.encode({"sub": "auth0|alvaro"}, "cualquier-clave-de-prueba-larga-32b", "HS256")
    assert subject_from_authorization(f"Bearer {token}") == "auth0|alvaro"
    assert subject_from_authorization("Bearer no-es-un-jwt") is None
    assert subject_from_authorization(None) is None


def test_token_matches() -> None:
    assert token_matches("s3creto", "s3creto")
    assert not token_matches("s3creto", "otro")
    assert not token_matches("s3creto", None)


def test_new_relic_default_body_becomes_an_alert_row() -> None:
    values = alert_values(AlertWebhookIn.model_validate(NEW_RELIC_BODY))

    assert values["dedupe_key"] == "c8a9f2d0-1111-2222-3333-444455556666:ACTIVATED:1764601230000"
    assert values["state"] == "ACTIVATED"
    assert values["priority"] == "CRITICAL"
    assert values["title"] == "Outbox con atraso"
    assert values["condition_names"] == ["ES-05 Outbox con atraso"]
    # Lo que master no usa igual queda guardado, para el runbook.
    assert values["payload"]["workflowName"] == "EnergyShark al feed"
    assert values["payload"]["issueUrl"] == NEW_RELIC_BODY["issueUrl"]


def test_retry_and_transition_of_the_same_issue() -> None:
    activated = alert_values(AlertWebhookIn.model_validate(NEW_RELIC_BODY))
    retried = alert_values(AlertWebhookIn.model_validate(dict(NEW_RELIC_BODY)))
    closed = alert_values(
        AlertWebhookIn.model_validate(
            NEW_RELIC_BODY | {"state": "CLOSED", "updatedAt": 1764601500000}
        )
    )
    assert activated["dedupe_key"] == retried["dedupe_key"]
    assert closed["dedupe_key"] != activated["dedupe_key"]


def test_minimal_body_falls_back_to_the_condition_name() -> None:
    body = {"id": "x", "state": "ACTIVATED", "title": None, "alertConditionNames": ["ES-01"]}
    values = alert_values(AlertWebhookIn.model_validate(body))
    assert values["title"] == "ES-01"
    assert values["priority"] is None
    assert values["dedupe_key"] == "x:ACTIVATED:"


@pytest.mark.parametrize("missing", ["id", "state"])
def test_body_without_issue_or_state_is_rejected(missing) -> None:
    body = dict(NEW_RELIC_BODY)
    del body[missing]
    with pytest.raises(ValidationError):
        AlertWebhookIn.model_validate(body)

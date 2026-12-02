"""Contrato I1 publicado en el repo contratos (checkout hermano)."""

import json
from pathlib import Path
from uuid import uuid4

import pytest


def test_task_schema_requires_operation_fields():
    jsonschema = pytest.importorskip("jsonschema")
    path = Path(__file__).resolve().parents[3] / "contratos/saga/task-v1.schema.json"
    if not path.exists():
        pytest.skip("Se requiere checkout hermano contratos")
    schema = json.loads(path.read_text())
    event = {
        "version": 1,
        "task": "Aceptar",
        "idpk": str(uuid4()),
        "cycleId": "c",
        "role": "buyer",
        "closesAt": "2026-11-30T20:00:00Z",
    }
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(event, schema)
    event.update(
        operationKeys={"accept": str(uuid4())},
        taskToken="private",
        expiresAt="2026-11-30T19:59:00Z",
        swapId="s",
    )
    jsonschema.validate(event, schema, format_checker=jsonschema.FormatChecker())

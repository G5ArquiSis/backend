"""Tests del adaptador SagaGateway (interfaz I2 de la E3)."""

import json
from datetime import UTC, datetime

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from saga_gateway import Boto3SagaGateway, FakeSagaGateway, TokenVencido, arn_ejecucion

MAQUINA = "arn:aws:states:us-east-2:123456789012:stateMachine:energyshark-saga-smoke"
EJECUCION = "arn:aws:states:us-east-2:123456789012:execution:energyshark-saga-smoke:bid-1"


@pytest.fixture
def cliente():
    return boto3.client(
        "stepfunctions",
        region_name="us-east-2",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )


def test_arn_ejecucion_cambia_el_tipo_y_agrega_el_nombre():
    assert arn_ejecucion(MAQUINA, "bid-1") == EJECUCION


def test_start_envia_nombre_e_input_y_devuelve_el_arn(cliente):
    with Stubber(cliente) as stub:
        stub.add_response(
            "start_execution",
            {"executionArn": EJECUCION, "startDate": datetime(2026, 12, 1, tzinfo=UTC)},
            {"stateMachineArn": MAQUINA, "name": "bid-1", "input": json.dumps({"a": 1})},
        )
        assert Boto3SagaGateway(client=cliente).start(MAQUINA, "bid-1", {"a": 1}) == EJECUCION


def test_start_repetido_devuelve_la_ejecucion_existente(cliente):
    with Stubber(cliente) as stub:
        stub.add_client_error(
            "start_execution", service_error_code="ExecutionAlreadyExists", http_status_code=400
        )
        assert Boto3SagaGateway(client=cliente).start(MAQUINA, "bid-1", {"a": 1}) == EJECUCION


def test_start_propaga_otros_errores(cliente):
    with Stubber(cliente) as stub:
        stub.add_client_error(
            "start_execution", service_error_code="StateMachineDoesNotExist", http_status_code=400
        )
        with pytest.raises(ClientError):
            Boto3SagaGateway(client=cliente).start(MAQUINA, "bid-1", {})


def test_resume_envia_el_output_serializado(cliente):
    with Stubber(cliente) as stub:
        stub.add_response(
            "send_task_success", {}, {"taskToken": "tok", "output": json.dumps({"ok": True})}
        )
        Boto3SagaGateway(client=cliente).resume("tok", {"ok": True})
        stub.assert_no_pending_responses()


@pytest.mark.parametrize("codigo", ["TaskTimedOut", "InvalidToken", "TaskDoesNotExist"])
def test_resume_con_token_vencido_lanza_token_vencido(cliente, codigo):
    with Stubber(cliente) as stub:
        stub.add_client_error("send_task_success", service_error_code=codigo)
        with pytest.raises(TokenVencido):
            Boto3SagaGateway(client=cliente).resume("tok", {})


def test_fail_envia_error_y_causa(cliente):
    with Stubber(cliente) as stub:
        stub.add_response(
            "send_task_failure",
            {},
            {"taskToken": "tok", "error": "SwapRechazado", "cause": "SWAP_EXPIRED"},
        )
        Boto3SagaGateway(client=cliente).fail("tok", "SwapRechazado", "SWAP_EXPIRED")
        stub.assert_no_pending_responses()


def test_fail_con_token_vencido_lanza_token_vencido(cliente):
    with Stubber(cliente) as stub:
        stub.add_client_error("send_task_failure", service_error_code="TaskTimedOut")
        with pytest.raises(TokenVencido):
            Boto3SagaGateway(client=cliente).fail("tok", "E", "c")


def test_fake_no_crea_una_segunda_ejecucion_con_el_mismo_nombre():
    fake = FakeSagaGateway()
    primera = fake.start(MAQUINA, "bid-1", {"intento": 1})
    segunda = fake.start(MAQUINA, "bid-1", {"intento": 2})
    assert primera == segunda == EJECUCION
    assert fake.ejecuciones == {EJECUCION: {"intento": 1}}


def test_fake_registra_resume_y_fail_y_simula_tokens_vencidos():
    fake = FakeSagaGateway()
    fake.resume("a", {"ok": True})
    fake.fail("b", "E", "c")
    fake.tokens_vencidos.add("viejo")
    assert fake.reanudados == [("a", {"ok": True})]
    assert fake.fallados == [("b", "E", "c")]
    with pytest.raises(TokenVencido):
        fake.resume("viejo", {})
    with pytest.raises(TokenVencido):
        fake.fail("viejo", "E", "c")

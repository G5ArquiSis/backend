"""Adaptador de Step Functions con un cliente falso: sin red ni credenciales."""

import json

import pytest

from app.saga import aws_gateway
from app.saga.aws_gateway import AwsSagaGateway, crear_gateway
from app.saga.gateway import GatewayUnavailable, TokenClosed

VENDEDOR = "arn:aws:states:us-east-2:123456789012:stateMachine:energyshark-saga-vendedor"
COMPRADOR = "arn:aws:states:us-east-2:123456789012:stateMachine:energyshark-saga-comprador"


class ErrorAws(Exception):
    def __init__(self, codigo):
        super().__init__(codigo)
        self.response = {"Error": {"Code": codigo}}


class ClienteFalso:
    def __init__(self, falla=None):
        self.falla = falla
        self.inicios = []
        self.envios = []

    def start_execution(self, **kw):
        if self.falla:
            raise ErrorAws(self.falla)
        self.inicios.append(kw)
        return {"executionArn": "arn:real"}

    def send_task_success(self, **kw):
        if self.falla:
            raise ErrorAws(self.falla)
        self.envios.append(("ok", kw))

    def send_task_failure(self, **kw):
        if self.falla:
            raise ErrorAws(self.falla)
        self.envios.append(("fail", kw))


def gateway(cliente):
    return AwsSagaGateway(cliente, {"seller": VENDEDOR, "buyer": COMPRADOR})


async def test_start_mapea_la_maquina_por_rol():
    cliente = ClienteFalso()
    g = gateway(cliente)
    assert await g.start("seller", "idpk-1", {"a": 1}) == {"executionArn": "arn:real"}
    await g.start("buyer", "idpk-2", {})
    assert [i["stateMachineArn"] for i in cliente.inicios] == [VENDEDOR, COMPRADOR]
    assert cliente.inicios[0]["name"] == "idpk-1"
    assert json.loads(cliente.inicios[0]["input"]) == {"a": 1}


async def test_machine_desconocida_es_gateway_no_disponible():
    with pytest.raises(GatewayUnavailable):
        await gateway(ClienteFalso()).start("otra", "n", {})


async def test_start_es_idempotente_si_la_ejecucion_ya_existe():
    resultado = await gateway(ClienteFalso("ExecutionAlreadyExists")).start("seller", "idpk-1", {})
    assert resultado == {
        "executionArn": VENDEDOR.replace(":stateMachine:", ":execution:") + ":idpk-1"
    }


async def test_start_propaga_otros_errores():
    with pytest.raises(ErrorAws):
        await gateway(ClienteFalso("AccessDeniedException")).start("seller", "n", {})


@pytest.mark.parametrize("codigo", ["TaskTimedOut", "TaskDoesNotExist", "InvalidToken"])
async def test_token_cerrado_se_traduce_a_token_closed(codigo):
    g = gateway(ClienteFalso(codigo))
    with pytest.raises(TokenClosed):
        await g.fail("tok", "SagaTimeout")
    with pytest.raises(TokenClosed):
        await g.resume("tok", {})


async def test_resume_y_fail_envian_al_cliente_y_otros_errores_se_propagan():
    cliente = ClienteFalso()
    g = gateway(cliente)
    await g.resume("tok", {"swapId": "s"})
    await g.fail("tok", "SagaTimeout")
    assert cliente.envios[0][1]["taskToken"] == "tok"
    assert json.loads(cliente.envios[0][1]["output"]) == {"swapId": "s"}
    assert cliente.envios[1][1]["error"] == "SagaTimeout"
    with pytest.raises(ErrorAws):
        await gateway(ClienteFalso("ThrottlingException")).fail("tok", "x")


def test_factory_sin_arn_falla_con_mensaje_claro(monkeypatch):
    monkeypatch.delenv("SAGA_VENDEDOR_ARN", raising=False)
    monkeypatch.setenv("SAGA_COMPRADOR_ARN", COMPRADOR)
    with pytest.raises(GatewayUnavailable, match="SAGA_VENDEDOR_ARN"):
        crear_gateway()


def test_factory_con_arns_arma_el_gateway(monkeypatch):
    monkeypatch.setenv("SAGA_VENDEDOR_ARN", VENDEDOR)
    monkeypatch.setenv("SAGA_COMPRADOR_ARN", COMPRADOR)
    monkeypatch.setenv("AWS_REGION", "us-east-2")
    g = crear_gateway()
    assert isinstance(g, AwsSagaGateway) and aws_gateway.arn_ejecucion(VENDEDOR, "n").endswith(":n")

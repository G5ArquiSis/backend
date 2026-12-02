"""Puerto I2 y fake local. El adaptador AWS lo entrega ROL1."""

from typing import Protocol


class GatewayUnavailable(Exception):
    pass


class TokenClosed(Exception):
    """El adaptador confirma token vencido/inválido; no error transitorio."""


class SagaGateway(Protocol):
    async def start(self, machine: str, name: str, input: dict) -> dict: ...
    async def resume(self, token: str, output: dict) -> None: ...
    async def fail(self, token: str, error: str) -> None: ...


class FakeSagaGateway:
    def __init__(self):
        self.executions = {}
        self.callbacks = {}

    async def start(self, machine, name, input):
        key = (machine, name)
        if key in self.executions and self.executions[key] != input:
            raise ValueError("ExecutionAlreadyExists con input diferente")
        self.executions[key] = input
        return {"executionArn": f"fake:{machine}:{name}"}

    async def resume(self, token, output):
        if token in self.callbacks:
            raise TokenClosed("already completed")
        self.callbacks[token] = {"output": output}

    async def fail(self, token, error):
        if token in self.callbacks:
            raise TokenClosed("already completed")
        self.callbacks[token] = {"error": error}


_gateway = None


def configure_gateway(gateway: SagaGateway):
    global _gateway
    _gateway = gateway


def get_gateway():
    global _gateway
    if _gateway is None:
        import importlib
        import os

        factory = os.environ.get("SAGA_GATEWAY_FACTORY")
        if factory:
            module, name = factory.split(":", 1)
            _gateway = getattr(importlib.import_module(module), name)()
    if _gateway is None:
        raise GatewayUnavailable("ROL1 debe configurar SagaGateway antes de activar sagas")
    return _gateway

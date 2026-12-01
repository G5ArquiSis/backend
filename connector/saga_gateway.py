"""Puerto hacia AWS Step Functions: iniciar y reanudar sagas (interfaz I2 de la E3).

Lo usan el relay del outbox (inicio de la saga) y el consumidor (reanudación cuando llega el
evento de la wallet que la ejecución esperaba). El nombre de la ejecución es el idpk del mensaje
que la inicia: Step Functions no crea una segunda ejecución con un nombre ya usado, así que un
mensaje reenviado no produce una segunda saga.

boto3 se importa solo al construir `Boto3SagaGateway`: connector corre con poca memoria y no
debe cargarlo si la saga está apagada.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from botocore.exceptions import ClientError

# Errores de SendTask* que significan que la ejecución ya no espera ese token.
_ERRORES_TOKEN_VENCIDO = {"TaskTimedOut", "InvalidToken", "TaskDoesNotExist"}


class TokenVencido(Exception):
    """La ejecución ya no espera este token: venció, terminó o el token no es válido."""


def arn_ejecucion(state_machine_arn: str, name: str) -> str:
    """ARN de la ejecución `name` de una máquina de estados."""
    return state_machine_arn.replace(":stateMachine:", ":execution:", 1) + ":" + name


class SagaGateway(Protocol):
    def start(self, state_machine_arn: str, name: str, payload: dict[str, Any]) -> str: ...

    def resume(self, task_token: str, output: dict[str, Any]) -> None: ...

    def fail(self, task_token: str, error: str, cause: str) -> None: ...


class Boto3SagaGateway:
    """Implementación real. En la EC2 usa el rol de la instancia; en local, el perfil."""

    def __init__(self, client: Any = None, region: str | None = None) -> None:
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "stepfunctions",
                region_name=region,
                config=Config(retries={"mode": "standard", "max_attempts": 5}),
            )
        self._client = client

    def start(self, state_machine_arn: str, name: str, payload: dict[str, Any]) -> str:
        try:
            respuesta = self._client.start_execution(
                stateMachineArn=state_machine_arn, name=name, input=json.dumps(payload)
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ExecutionAlreadyExists":
                return arn_ejecucion(state_machine_arn, name)
            raise
        return respuesta["executionArn"]

    def resume(self, task_token: str, output: dict[str, Any]) -> None:
        self._enviar(
            self._client.send_task_success, taskToken=task_token, output=json.dumps(output)
        )

    def fail(self, task_token: str, error: str, cause: str) -> None:
        self._enviar(
            self._client.send_task_failure, taskToken=task_token, error=error, cause=cause
        )

    @staticmethod
    def _enviar(operacion: Any, **parametros: Any) -> None:
        try:
            operacion(**parametros)
        except ClientError as error:
            if error.response["Error"]["Code"] in _ERRORES_TOKEN_VENCIDO:
                raise TokenVencido(error.response["Error"]["Code"]) from error
            raise


class FakeSagaGateway:
    """Doble en memoria para tests: mismo contrato, sin AWS."""

    def __init__(self) -> None:
        self.ejecuciones: dict[str, dict[str, Any]] = {}
        self.reanudados: list[tuple[str, dict[str, Any]]] = []
        self.fallados: list[tuple[str, str, str]] = []
        self.tokens_vencidos: set[str] = set()

    def start(self, state_machine_arn: str, name: str, payload: dict[str, Any]) -> str:
        arn = arn_ejecucion(state_machine_arn, name)
        self.ejecuciones.setdefault(arn, payload)
        return arn

    def resume(self, task_token: str, output: dict[str, Any]) -> None:
        if task_token in self.tokens_vencidos:
            raise TokenVencido(task_token)
        self.reanudados.append((task_token, output))

    def fail(self, task_token: str, error: str, cause: str) -> None:
        if task_token in self.tokens_vencidos:
            raise TokenVencido(task_token)
        self.fallados.append((task_token, error, cause))

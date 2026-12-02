"""Adaptador real del puerto I2 (`SagaGateway`) sobre AWS Step Functions.

Lo usa el relay del Rol 3 (`start`) y los callbacks (`resume`/`fail`). Se activa con
`SAGA_GATEWAY_FACTORY=app.saga.aws_gateway:crear_gateway`. En la EC2 boto3 usa el rol de la
instancia (sin claves). boto3 es síncrono: cada llamada corre en un hilo con `asyncio.to_thread`.

`machine` es el `role` del payload (`seller` o `buyer`) y se traduce al ARN de la máquina con
`SAGA_VENDEDOR_ARN` / `SAGA_COMPRADOR_ARN`. master y connector son quanta separados: este módulo
no importa nada de connector.
"""

import asyncio
import json
import os

from app.saga.gateway import GatewayUnavailable, TokenClosed

# Errores de SendTask* que significan que la ejecución ya no espera ese token.
_TOKEN_CERRADO = {"TaskTimedOut", "InvalidToken", "TaskDoesNotExist"}
_VARIABLES = {"seller": "SAGA_VENDEDOR_ARN", "buyer": "SAGA_COMPRADOR_ARN"}


def arn_ejecucion(state_machine_arn: str, name: str) -> str:
    """ARN de la ejecución `name` de una máquina de estados."""
    return state_machine_arn.replace(":stateMachine:", ":execution:", 1) + ":" + name


def _codigo(error) -> str | None:
    respuesta = getattr(error, "response", None)
    if isinstance(respuesta, dict):
        return respuesta.get("Error", {}).get("Code")
    return None


class AwsSagaGateway:
    def __init__(self, client, arns: dict[str, str]) -> None:
        self._client = client
        self._arns = arns

    def _maquina(self, machine: str) -> str:
        arn = self._arns.get(machine)
        if not arn:
            raise GatewayUnavailable(f"machine desconocida o sin ARN: {machine!r}")
        return arn

    async def start(self, machine: str, name: str, input: dict) -> dict:
        arn = self._maquina(machine)
        try:
            respuesta = await asyncio.to_thread(
                self._client.start_execution,
                stateMachineArn=arn,
                name=name,
                input=json.dumps(input),
            )
        except Exception as error:
            if _codigo(error) == "ExecutionAlreadyExists":
                # Mismo name = misma saga ya iniciada (el name es el idpk): idempotente.
                return {"executionArn": arn_ejecucion(arn, name)}
            raise
        return {"executionArn": respuesta["executionArn"]}

    async def resume(self, token: str, output: dict) -> None:
        await self._enviar(
            self._client.send_task_success, taskToken=token, output=json.dumps(output)
        )

    async def fail(self, token: str, error: str) -> None:
        await self._enviar(self._client.send_task_failure, taskToken=token, error=error)

    @staticmethod
    async def _enviar(operacion, **parametros) -> None:
        # Un token ya cerrado no es un error transitorio: el llamador lo marca `closed` y no
        # reintenta (TokenClosed). Cualquier otro fallo se propaga y se reintenta.
        try:
            await asyncio.to_thread(operacion, **parametros)
        except Exception as error:
            if _codigo(error) in _TOKEN_CERRADO:
                raise TokenClosed(_codigo(error)) from error
            raise


def crear_gateway() -> AwsSagaGateway:
    """Factory para `SAGA_GATEWAY_FACTORY`. Falla claro si falta configuración."""
    arns = {rol: os.environ.get(variable, "").strip() for rol, variable in _VARIABLES.items()}
    faltan = [_VARIABLES[rol] for rol, arn in arns.items() if not arn]
    if faltan:
        raise GatewayUnavailable("Faltan variables para la saga: " + ", ".join(faltan))
    import boto3  # import tardío: solo se carga con la saga encendida
    from botocore.config import Config

    cliente = boto3.client(
        "stepfunctions",
        region_name=os.environ.get("AWS_REGION") or None,
        config=Config(retries={"mode": "standard", "max_attempts": 5}),
    )
    return AwsSagaGateway(cliente, arns)

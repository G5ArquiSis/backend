"""Prueba de humo de la saga (E3, Rol 1): callback de Step Functions de punta a punta.

Uso (con credenciales del perfil o del rol de la instancia):
  AWS_PROFILE=energyshark python scripts/smoke_saga.py todo
  AWS_PROFILE=energyshark python scripts/smoke_saga.py token <nombre>
  AWS_PROFILE=energyshark python scripts/smoke_saga.py estado <nombre>

`todo` inicia una ejecución, toma el task token del log de la Lambda, la reanuda, espera
SUCCEEDED y comprueba que repetir el nombre no crea otra ejecución. `token` y `estado` sirven
para la prueba desde la EC2 (ver infra/README.md).
"""

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "connector"))
from saga_gateway import Boto3SagaGateway, arn_ejecucion  # noqa: E402

REGION = "us-east-2"
MAQUINA = "energyshark-saga-smoke"
GRUPO_LOGS = "/aws/lambda/energyshark-saga-smoke"


def arn_maquina() -> str:
    cuenta = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
    return f"arn:aws:states:{REGION}:{cuenta}:stateMachine:{MAQUINA}"


def esperar_token(nombre: str, plazo: float = 90) -> str:
    logs = boto3.client("logs", region_name=REGION)
    fin = time.monotonic() + plazo
    while time.monotonic() < fin:
        respuesta = logs.filter_log_events(logGroupName=GRUPO_LOGS, filterPattern=f'"{nombre}"')
        for evento in respuesta.get("events", []):
            try:
                datos = json.loads(evento["message"])
            except json.JSONDecodeError:
                continue
            if datos.get("nombre") == nombre:
                return datos["taskToken"]
        time.sleep(3)
    raise SystemExit(f"No apareció el token de {nombre} en {plazo:.0f} s")


def esperar_fin(arn: str, plazo: float = 60) -> str:
    sfn = boto3.client("stepfunctions", region_name=REGION)
    fin = time.monotonic() + plazo
    estado = "RUNNING"
    while time.monotonic() < fin:
        estado = sfn.describe_execution(executionArn=arn)["status"]
        if estado != "RUNNING":
            break
        time.sleep(2)
    return estado


def todo() -> int:
    gateway = Boto3SagaGateway(region=REGION)
    maquina = arn_maquina()
    nombre = f"smoke-{uuid.uuid4().hex[:12]}"
    arn = gateway.start(maquina, nombre, {"nombre": nombre})
    print(f"iniciada: {arn}")
    gateway.resume(esperar_token(nombre), {"ok": True})
    estado = esperar_fin(arn)
    print(f"estado final: {estado}")
    repetida = gateway.start(maquina, nombre, {"nombre": nombre})
    print(f"repetir el nombre devuelve la misma ejecución: {repetida == arn}")
    return 0 if estado == "SUCCEEDED" and repetida == arn else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="comando", required=True)
    sub.add_parser("todo")
    sub.add_parser("token").add_argument("nombre")
    sub.add_parser("estado").add_argument("nombre")
    args = parser.parse_args()
    if args.comando == "todo":
        return todo()
    if args.comando == "token":
        print(esperar_token(args.nombre))
        return 0
    print(esperar_fin(arn_ejecucion(arn_maquina(), args.nombre)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

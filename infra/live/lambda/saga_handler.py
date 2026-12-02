"""Punto de entrada de la Lambda `energyshark-saga-tareas` (E3).

Capa fina del lado de infra sobre `app.saga.lambda_handler.handler` (Rol 2). No cambia su lógica:

1. En el cold start lee el valor de la API key de la wallet desde Secrets Manager
   (`WALLET_API_KEY_SECRET_ARN`) y lo expone como `WALLET_API_KEY`, que es lo que lee el handler.
   Así el valor nunca queda en texto plano en la configuración de la Lambda ni en el estado de
   Terraform.
2. Aplana el evento que arma el ASL. Las máquinas envían
   `{"task": ..., "taskToken": ..., "event": <estado de la ejecución>, "overrides": {...}}` y el
   handler del Rol 2 espera un evento plano (`{**estado, "task": ..., "taskToken": ...}`). Un
   evento que ya viene plano (sin la clave `event`) pasa tal cual.
"""

import os

_secreto_cargado = False


def _cargar_api_key():
    global _secreto_cargado
    if _secreto_cargado or os.environ.get("WALLET_API_KEY"):
        _secreto_cargado = True
        return
    import boto3  # viene en el runtime de Lambda; import tardío para poder probar sin boto3

    arn = os.environ["WALLET_API_KEY_SECRET_ARN"]
    valor = boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"]
    os.environ["WALLET_API_KEY"] = valor.strip()
    _secreto_cargado = True


def aplanar(evento):
    if not isinstance(evento, dict) or "event" not in evento:
        return evento
    plano = dict(evento["event"])
    plano.update(evento.get("overrides") or {})
    plano["task"] = evento["task"]
    if evento.get("taskToken"):
        plano["taskToken"] = evento["taskToken"]
    else:
        # Un token de una tarea anterior no debe viajar a tareas que no lo usan.
        plano.pop("taskToken", None)
    return plano


def handler(event, context=None):
    _cargar_api_key()
    # Import tardío: el handler del Rol 2 lee su configuración al ejecutarse, no al importarse,
    # pero así un fallo de import queda en el log de la invocación y no en el init.
    from app.saga.lambda_handler import handler as tareas

    return tareas(aplanar(event), context)

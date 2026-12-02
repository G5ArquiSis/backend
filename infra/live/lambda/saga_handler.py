"""Punto de entrada de la Lambda `energyshark-saga-tareas` (E3).

Capa fina del lado de infra sobre `app.saga.lambda_handler.handler` (Rol 2). No cambia su lógica:

1. En el cold start lee el valor de la API key de la wallet desde Secrets Manager
   (`WALLET_API_KEY_SECRET_ARN`) y lo expone como `WALLET_API_KEY`, que es lo que lee el handler.
   Así el valor nunca queda en texto plano en la configuración de la Lambda ni en el estado de
   Terraform.
2. Igual con el token bearer de `/internal/saga/` de master (`SAGA_INTERNAL_TOKEN_SECRET_ARN`),
   que expone como `SAGA_MASTER_TOKEN` (ADR 0010).
3. Aplana el evento que arma el ASL. Las máquinas envían
   `{"task": ..., "taskToken": ..., "event": <estado de la ejecución>, "overrides": {...}}` y el
   handler del Rol 2 espera un evento plano (`{**estado, "task": ..., "taskToken": ...}`). Un
   evento que ya viene plano (sin la clave `event`) pasa tal cual.
"""

import os

_secreto_cargado = False


def _cargar_secreto(variable, variable_arn):
    """Deja en `variable` el valor del secreto cuyo ARN está en `variable_arn`."""
    if os.environ.get(variable):
        return
    import boto3  # viene en el runtime de Lambda; import tardío para poder probar sin boto3

    arn = os.environ[variable_arn]
    valor = boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"]
    os.environ[variable] = valor.strip()


def _cargar_secretos():
    global _secreto_cargado
    if _secreto_cargado:
        return
    _cargar_secreto("WALLET_API_KEY", "WALLET_API_KEY_SECRET_ARN")
    _cargar_secreto("SAGA_MASTER_TOKEN", "SAGA_INTERNAL_TOKEN_SECRET_ARN")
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
    _cargar_secretos()
    # Import tardío: el handler del Rol 2 lee su configuración al ejecutarse, no al importarse,
    # pero así un fallo de import queda en el log de la invocación y no en el init.
    from app.saga.lambda_handler import handler as tareas

    return tareas(aplanar(event), context)

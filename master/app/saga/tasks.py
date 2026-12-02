"""Tareas Python puras: dependencias inyectadas"""

import json
import math
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

import httpx

from app.wallet.client import WalletError
from app.wallet.token import Expected, verify_swap_token


class SagaError(Exception):
    """El nombre de clase es el ErrorEquals de Step Functions."""


class SagaRateLimited(SagaError):
    def __init__(self, seconds):
        self.retry_after_seconds = seconds
        super().__init__(json.dumps(
            {"retryAfterSeconds": max(1, math.ceil(seconds))}))


class SagaWalletTransient(SagaError):
    pass


class SagaTransportError(SagaError):
    pass


class SagaUnauthorized(SagaError):
    pass


class SagaNotFound(SagaError):
    pass


class SagaIdempotencyMismatch(SagaError):
    pass


class SagaMalformedRequest(SagaError):
    pass


class SagaInvalidToken(SagaError):
    pass


class SagaContractError(SagaError):
    pass


def instant(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise SagaContractError("Fecha sin zona horaria")
    return result


def validate(event):
    try:
        if event["version"] != 1 or event["role"] not in ("seller", "buyer"):
            raise ValueError("version/role")
        UUID(event["idpk"])
        if not event["cycleId"] or len(event["cycleId"]) > 64:
            raise ValueError("cycleId")
        instant(event["closesAt"])
    except (KeyError, TypeError, ValueError) as error:
        raise SagaContractError(str(error)) from error


async def handler(event, *, wallet, master, jwks=None, now=None):
    """master.post(path, JSON) confirma escrituras; wallet usa un único intento HTTP.

    El orquestador posee los reintentos. Nunca se genera una clave nueva aquí.
    """
    validate(event)
    now = now or datetime.now(UTC)
    task = event.get("task")
    try:
        if task == "Reservar":
            result = await master.post("reserve", event)
        elif task in ("Compensar", "Resultado", "Transicion"):
            endpoint = {
                "Compensar": "compensate",
                "Resultado": "result",
                "Transicion": "transition",
            }[task]
            result = await master.post(endpoint, event)
        elif task == "Verificar":
            expected = Expected(
                event["swapId"],
                event["seller"],
                Decimal(str(event["quantity"])),
                Decimal(str(event["amount"])),
                event["offerId"],
            )
            # El precio esperado procede del bid persistido, no del token recibido.
            if Decimal(str(event["amount"])) != (
                Decimal(str(event["quantity"])) *
                Decimal(str(event["pricePerEnergy"]))
            ).quantize(Decimal(".01"), rounding=ROUND_HALF_UP):
                raise SagaInvalidToken("AMOUNT_MISMATCH")
            problems = await verify_swap_token(event["swapToken"], expected, jwks, now)
            if problems:
                raise SagaInvalidToken("; ".join(problems))
            result = {"status": "ready"}
        elif task == "RevisarPlazo":
            deadline = min(instant(event["expiresAt"]),
                           instant(event["closesAt"]))
            ready = (
                deadline - now).total_seconds() > event.get("minimumRemainingSeconds", 5)
            result = {"status": "ready" if ready else "too_late",
                      "demandCovered": False}
        elif task == "Avisar":
            # Durable envelope generado por master, mismo msgId/idpk en cada reejecución.
            result = await master.post("notify", event)
        elif task in ("Proponer", "Aceptar", "Cancelar", "Reconciliar"):
            kind = "read" if task == "Reconciliar" else "write"
            permit = await master.post("rate-permit", {"kind": kind})
            if not permit["granted"]:
                raise SagaRateLimited(permit["retryAfterSeconds"])
            if task == "Aceptar" and now >= instant(event["closesAt"]):
                return {
                    **event,
                    "result": {
                        "status": "rejected",
                        "reason": "MARKET_CLOSED",
                        "demandCovered": False,
                    },
                }
            if task == "Reconciliar":
                result = await wallet.get_swap(event["swapId"])
            else:
                operation = {"Proponer": "propose",
                             "Aceptar": "accept", "Cancelar": "cancel"}[task]
                key = event["operationKeys"][operation]
                UUID(key)
                if task in ("Proponer", "Aceptar"):
                    token = event["taskToken"]
                    await master.post(
                        "tokens",
                        {
                            "executionId": event["idpk"],
                            "operationKey": key,
                            "swapId": event.get("swapId"),
                            "taskToken": token,
                            "expiresAt": event["expiresAt"],
                        },
                    )
                if task == "Proponer":
                    expires = instant(event["expiresAt"])
                    if (expires - now).total_seconds() > 60:
                        raise SagaContractError("expiresAt fuera de plazo")
                    result = await wallet.propose_swap(
                        event["give"], event["take"], event["expiresAt"], event["memo"], key
                    )
                elif task == "Aceptar":
                    result = await wallet.accept_swap(event["swapId"], key)
                else:
                    result = await wallet.cancel_swap(event["swapId"], key)
            result = dict(result)
            await master.post("observation", {**event, "observation": result})
            result["demandCovered"] = result.get("status") == "settled"
        else:
            raise SagaContractError(f"Tarea desconocida: {task}")
    except WalletError as error:
        payload = error.payload if isinstance(error.payload, dict) else {}
        reason = payload.get("reason")
        if reason in ("SWAP_NOT_PROPOSED", "SWAP_EXPIRED", "INSUFFICIENT_ASSET", "MARKET_CLOSED"):
            result = {"status": "rejected",
                      "reason": reason, "demandCovered": False}
        elif error.status_code == 429:
            raise SagaRateLimited(
                getattr(error, "retry_after_seconds", 1)) from error
        elif 500 <= error.status_code <= 599:
            raise SagaWalletTransient(str(error)) from error
        else:
            cls = {401: SagaUnauthorized, 404: SagaNotFound}.get(
                error.status_code,
                SagaIdempotencyMismatch
                if reason == "IDEMPOTENCY_MISMATCH"
                else SagaMalformedRequest,
            )
            raise cls(str(error)) from error
    except httpx.TransportError as error:
        raise SagaTransportError(type(error).__name__) from error
    except (KeyError, TypeError, ValueError) as error:
        raise SagaContractError(str(error)) from error
    return {**event, "result": result}


# Registro de tareas sin incluir tokens, JWT ni secretos en el feed.
_execute_task = handler


async def handler(event, *, wallet, master, jwks=None, now=None):
    validate(event)
    task = event.get("task", "")

    async def record(state, suffix, terminal=False):
        await master.post(
            "transition",
            {
                "idpk": event["idpk"],
                "cycleId": event["cycleId"],
                "role": event["role"],
                "state": state,
                "terminal": terminal,
                "swapId": event.get("swapId"),
                "eventId": f"{event['idpk']}:{task}:{suffix}",
            },
        )

    if task != "Transicion":
        await record(task, "entered")
    try:
        output = await _execute_task(event, wallet=wallet, master=master, jwks=jwks, now=now)
    except SagaError as error:
        if task != "Transicion":
            await record(type(error).__name__, type(error).__name__)
        raise
    if task != "Transicion":
        await record(task + ":completed", "completed", task in ("Resultado", "Compensar"))
    return output

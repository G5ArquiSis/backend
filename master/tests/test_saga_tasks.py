"""ROL2: pruebas sin AWS, con wallet y master simulados."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app.saga.tasks import (
    SagaIdempotencyMismatch,
    SagaInvalidToken,
    SagaMalformedRequest,
    SagaNotFound,
    SagaRateLimited,
    SagaTransportError,
    SagaUnauthorized,
    SagaWalletTransient,
    handler,
)
from app.wallet.client import WalletError

NOW = datetime.now(UTC)


def message(task="Aceptar"):
    return {
        "version": 1,
        "task": task,
        "idpk": str(uuid4()),
        "role": "buyer",
        "cycleId": "cycle-1",
        "closesAt": (NOW + timedelta(seconds=50)).isoformat(),
        "expiresAt": (NOW + timedelta(seconds=40)).isoformat(),
        "swapId": "s1",
        "operationKeys": {k: str(uuid4()) for k in ("accept", "cancel", "propose")},
        "taskToken": "private-token",
    }


def dependencies():
    master = AsyncMock()
    master.post.return_value = {"granted": True}
    wallet = AsyncMock()
    wallet.accept_swap.return_value = {"status": "accepted", "swapId": "s1"}
    return wallet, master


async def test_reexecution_same_key_and_token_saved_before_wallet():
    wallet, master = dependencies()
    calls = []

    async def post(path, payload):
        calls.append(path)
        return {"granted": True}

    async def accept(*args):
        assert calls[-1] == "tokens"
        return {"status": "accepted"}

    master.post.side_effect = post
    wallet.accept_swap.side_effect = accept
    event = message()
    for _ in range(2):
        result = await handler(event, wallet=wallet, master=master, now=NOW)
        assert result["result"]["status"] == "accepted"
        assert result["result"]["demandCovered"] is False
    assert wallet.accept_swap.call_args_list[0] == wallet.accept_swap.call_args_list[1]


@pytest.mark.parametrize(
    "status,reason,error",
    [
        (429, "RATE_LIMITED", SagaRateLimited),
        (502, "BUSY", SagaWalletTransient),
        (503, "BUSY", SagaWalletTransient),
        (504, "BUSY", SagaWalletTransient),
        (401, "UNAUTHORIZED", SagaUnauthorized),
        (404, "SWAP_UNKNOWN", SagaNotFound),
        (422, "IDEMPOTENCY_MISMATCH", SagaIdempotencyMismatch),
        (422, "MALFORMED_REQUEST", SagaMalformedRequest),
    ],
)
async def test_http_classification(status, reason, error):
    wallet, master = dependencies()
    wallet.accept_swap.side_effect = WalletError(status, {"reason": reason})
    with pytest.raises(error):
        await handler(message(), wallet=wallet, master=master, now=NOW)
    wallet.accept_swap.assert_awaited_once()


@pytest.mark.parametrize(
    "reason", ["SWAP_NOT_PROPOSED", "SWAP_EXPIRED", "INSUFFICIENT_ASSET", "MARKET_CLOSED"]
)
async def test_business_rejection_is_normal(reason):
    wallet, master = dependencies()
    wallet.accept_swap.side_effect = WalletError(409, {"reason": reason})
    result = await handler(message(), wallet=wallet, master=master, now=NOW)
    assert result["result"] == {"status": "rejected", "reason": reason, "demandCovered": False}


async def test_timeout_classification():
    wallet, master = dependencies()
    wallet.accept_swap.side_effect = httpx.ReadTimeout("lost response")
    with pytest.raises(SagaTransportError):
        await handler(message(), wallet=wallet, master=master, now=NOW)


async def test_expiry_and_close_checked_without_wallet():
    wallet, master = dependencies()
    event = message("RevisarPlazo")
    event["expiresAt"] = (NOW + timedelta(seconds=2)).isoformat()
    result = await handler(event, wallet=wallet, master=master, now=NOW)
    assert result["result"]["status"] == "too_late"
    wallet.accept_swap.assert_not_awaited()


async def test_token_invalid_never_accepts(monkeypatch):
    wallet, master = dependencies()
    event = {
        **message("Verificar"),
        "seller": "HGW",
        "quantity": 10,
        "amount": 100,
        "pricePerEnergy": 10,
        "offerId": "o",
        "swapToken": "invalid",
    }
    monkeypatch.setattr("app.saga.tasks.verify_swap_token", AsyncMock(return_value=["signature"]))
    with pytest.raises(SagaInvalidToken):
        await handler(event, wallet=wallet, master=master, jwks=AsyncMock(), now=NOW)
    wallet.accept_swap.assert_not_awaited()


@pytest.mark.parametrize(
    "status", ["accepted", "proposed", "settled", "cancelled", "expired", "rejected"]
)
async def test_reconciliation_status(status):
    wallet, master = dependencies()
    wallet.get_swap.return_value = {"status": status}
    result = await handler(message("Reconciliar"), wallet=wallet, master=master, now=NOW)
    assert result["result"]["status"] == status
    assert result["result"]["demandCovered"] == (status == "settled")


async def test_permission_denied_respects_delay():
    wallet, master = dependencies()
    master.post.return_value = {"granted": False, "retryAfterSeconds": 12}
    with pytest.raises(SagaRateLimited) as caught:
        await handler(message(), wallet=wallet, master=master, now=NOW)
    assert caught.value.retry_after_seconds == 12
    wallet.accept_swap.assert_not_awaited()


@pytest.mark.parametrize("status", ["accepted", "proposed", "settled"])
@pytest.mark.parametrize(
    "task,method",
    [("Proponer", "propose_swap"), ("Aceptar", "accept_swap"), ("Cancelar", "cancel_swap")],
)
async def test_wallet_tasks_200_202_results(task, method, status):
    wallet, master = dependencies()
    getattr(wallet, method).return_value = {"swapId": "s1", "status": status}
    event = {
        **message(task),
        "give": {"asset": "KWH", "amount": 10},
        "take": {"asset": "CR", "amount": 100},
        "memo": "offer-1",
    }
    response = await handler(event, wallet=wallet, master=master, now=NOW)
    assert response["result"]["status"] == status
    assert response["result"]["demandCovered"] == (status == "settled")
    getattr(wallet, method).assert_awaited_once()
    assert any(c.args[0] == "observation" for c in master.post.call_args_list)


async def test_retry_after_wallet_value_preserved():
    wallet, master = dependencies()
    error = WalletError(429, {"reason": "RATE_LIMITED"})
    error.retry_after_seconds = 17
    wallet.accept_swap.side_effect = error
    with pytest.raises(SagaRateLimited) as caught:
        await handler(message(), wallet=wallet, master=master, now=NOW)
    assert caught.value.retry_after_seconds == 17


@pytest.mark.parametrize("bad_claim", [None, "sub", "proposer", "give", "take", "memo", "exp"])
async def test_real_es256_claim_verification(bad_claim):
    import json

    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    key = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private.public_key()))
    claims = {
        "sub": "s1",
        "proposer": "HGW",
        "give": {"asset": "KWH", "amount": 10},
        "take": {"asset": "CR", "amount": 100},
        "memo": "offer-1",
        "exp": int(NOW.timestamp()) + 40,
    }
    if bad_claim:
        claims[bad_claim] = (
            0
            if bad_claim == "exp"
            else ("wrong" if bad_claim not in ("give", "take") else {"asset": "CR", "amount": 1})
        )
    token = jwt.encode(claims, private, algorithm="ES256", headers={"kid": "k1"})
    keys = AsyncMock()
    keys.key_for.return_value = key
    event = {
        **message("Verificar"),
        "seller": "HGW",
        "quantity": 10,
        "amount": 100,
        "pricePerEnergy": 10,
        "offerId": "offer-1",
        "swapToken": token,
    }
    wallet, master = dependencies()
    if bad_claim:
        with pytest.raises(SagaInvalidToken):
            await handler(event, wallet=wallet, master=master, jwks=keys, now=NOW)
    else:
        assert (await handler(event, wallet=wallet, master=master, jwks=keys, now=NOW))["result"][
            "status"
        ] == "ready"
    wallet.accept_swap.assert_not_awaited()

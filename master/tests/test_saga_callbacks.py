from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.config import get_settings
from app.database import _session_factory
from app.models import OutboxMessage, WalletEvent
from app.saga.callbacks import SagaCallback, dispatch_callbacks, register_token
from app.saga.gateway import FakeSagaGateway
from app.saga.models import SagaRun
from app.saga.relay import start_outbox


@pytest.fixture
async def callback_db(database):
    async with _session_factory() as session:
        await session.execute(
            text(
                "TRUNCATE saga_callbacks, saga_runs, saga_transitions, "
                "wallet_events, outbox RESTART IDENTITY"
            )
        )
        await session.commit()
        yield session


async def setup(session):
    key = str(uuid4())
    op = str(uuid4())
    now = datetime.now(UTC)
    session.add(
        SagaRun(
            idpk=key,
            cycle_id="callback-cycle",
            role="seller",
            bid_idpk=key,
            closes_at=now + timedelta(minutes=1),
            input={"operationKeys": {"propose": op}},
        )
    )
    await session.commit()
    return key, op, now


@pytest.mark.parametrize("early", [True, False])
async def test_callback_early_or_late_and_replayed(callback_db, early):
    key, op, now = await setup(callback_db)
    event = WalletEvent(
        idpk=str(uuid4()),
        event_type="swap-proposed",
        operation_idpk=op,
        swap_id="s",
        payload={
            "type": "swap-proposed",
            "data": {
                "swapId": "s",
                "idpk": op,
                "token": "jwt",
                "expiresAt": (now + timedelta(seconds=50)).isoformat(),
            },
        },
    )
    data = {
        "executionId": key,
        "operationKey": op,
        "taskToken": "secret",
        "expiresAt": (now + timedelta(seconds=50)).isoformat(),
    }
    if early:
        callback_db.add(event)
        await callback_db.commit()
    await register_token(callback_db, data)
    await callback_db.commit()
    if not early:
        callback_db.add(event)
        await callback_db.commit()
    gateway = FakeSagaGateway()
    settings = get_settings().model_copy(update={"saga_enabled": True})
    await dispatch_callbacks(settings, gateway=gateway)
    await dispatch_callbacks(settings, gateway=gateway)
    assert len(gateway.callbacks) == 1
    assert gateway.callbacks["secret"]["output"]["result"]["status"] == "proposed"


async def test_start_repeated_does_not_create_second_execution(callback_db):
    key = str(uuid4())
    callback_db.add(
        OutboxMessage(
            dedupe_key="start",
            exchange="saga",
            routing_key="seller",
            payload={
                "type": "start-execution",
                "idpk": key,
                "cycleId": "c",
                "data": {"machine": "seller", "name": key, "input": {"idpk": key}},
            },
        )
    )
    await callback_db.commit()
    row = (await callback_db.execute(select(OutboxMessage))).scalar_one()
    gateway = FakeSagaGateway()
    row_id = row.id
    await start_outbox(callback_db, row_id, gateway=gateway)
    # Simular respuesta aceptada por AWS y pérdida del commit local.
    await callback_db.rollback()
    await start_outbox(callback_db, row_id, gateway=gateway)
    await callback_db.commit()
    assert len(gateway.executions) == 1


async def test_timeout_and_failed_gateway_remain_retryable(callback_db):
    key, op, now = await setup(callback_db)
    await register_token(
        callback_db,
        {
            "executionId": key,
            "operationKey": op,
            "taskToken": "expired",
            "expiresAt": (now - timedelta(seconds=1)).isoformat(),
        },
    )
    await callback_db.commit()
    gateway = FakeSagaGateway()
    await dispatch_callbacks(
        get_settings().model_copy(update={"saga_enabled": True}), gateway=gateway
    )
    assert gateway.callbacks["expired"]["error"] == "SagaTimeout"


async def test_failed_callback_is_durable_and_recovers(callback_db):
    key, op, now = await setup(callback_db)
    callback_db.add(
        WalletEvent(
            idpk=str(uuid4()),
            event_type="swap-settled",
            operation_idpk=op,
            swap_id="s-retry",
            payload={"type": "swap-settled", "data": {"swapId": "s-retry", "idpk": op}},
        )
    )
    await callback_db.commit()
    await register_token(
        callback_db,
        {
            "executionId": key,
            "operationKey": op,
            "taskToken": "retry",
            "expiresAt": (now + timedelta(seconds=50)).isoformat(),
        },
    )
    await callback_db.commit()
    from app.saga.gateway import GatewayUnavailable

    class Broken(FakeSagaGateway):
        async def resume(self, token, output):
            raise GatewayUnavailable("offline")

    settings = get_settings().model_copy(update={"saga_enabled": True})
    await dispatch_callbacks(settings, gateway=Broken(), now=now)
    row = (await callback_db.execute(select(SagaCallback))).scalar_one()
    await callback_db.refresh(row)
    assert row.status == "pending" and row.attempts == 1
    await callback_db.rollback()
    gateway = FakeSagaGateway()
    await dispatch_callbacks(settings, gateway=gateway, now=now + timedelta(seconds=3))
    assert gateway.callbacks["retry"]["output"]["result"]["status"] == "settled"


async def test_swap_expired_without_operation_key(callback_db):
    key, _, now = await setup(callback_db)
    callback_db.add(
        WalletEvent(
            idpk=str(uuid4()),
            event_type="swap-expired",
            swap_id="s-exp",
            payload={"type": "swap-expired", "data": {"swapId": "s-exp"}},
        )
    )
    await callback_db.commit()
    await register_token(
        callback_db,
        {
            "executionId": key,
            "swapId": "s-exp",
            "taskToken": "expiration",
            "expiresAt": (now + timedelta(seconds=10)).isoformat(),
        },
    )
    await callback_db.commit()
    gateway = FakeSagaGateway()
    await dispatch_callbacks(
        get_settings().model_copy(update={"saga_enabled": True}), gateway=gateway
    )
    assert gateway.callbacks["expiration"]["output"]["result"]["status"] == "expired"


async def test_gateway_unavailable_never_confirms_start(callback_db):
    from app.saga.gateway import GatewayUnavailable

    key = str(uuid4())
    callback_db.add(
        OutboxMessage(
            dedupe_key="failed-start",
            exchange="saga",
            routing_key="seller",
            payload={
                "type": "start-execution",
                "idpk": key,
                "data": {"machine": "seller", "name": key, "input": {"idpk": key}},
            },
        )
    )
    await callback_db.commit()
    row = (await callback_db.execute(select(OutboxMessage))).scalar_one()

    class Broken(FakeSagaGateway):
        async def start(self, *args):
            raise GatewayUnavailable("offline")

    with pytest.raises(GatewayUnavailable):
        await start_outbox(callback_db, row.id, gateway=Broken())
    assert row.sent_at is None

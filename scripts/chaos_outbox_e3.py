#!/usr/bin/env python3
"""AD8 local: writer muere después del commit y relay recupera ante corte RabbitMQ.

Requiere DATABASE_URL local/desechable y RabbitMQ local puerto 5674 (guest).
No usa credenciales AWS ni toca la central. Salida JSON con mediciones reales.
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "master"))


def guard():
    url = os.environ.get("DATABASE_URL", "")
    from sqlalchemy.engine import make_url

    if not url or make_url(url).host not in ("localhost", "127.0.0.1"):
        raise SystemExit("Solo base local desechable; DATABASE_URL requerida")


async def write_and_die():
    from sqlalchemy import text

    from app.database import _session_factory, create_schema
    from app.models import OutboxMessage

    await create_schema()
    key = os.environ["CHAOS_IDPK"]
    payload = {
        "type": "negotiation-report",
        "idpk": key,
        "msgId": os.environ["CHAOS_MSGID"],
        "cycleId": "chaos-" + key[:8],
        "cityId": "TAL",
        "timestamp": datetime.now(UTC).isoformat(),
        "data": {"budgetBalance": 0, "energyBalance": 0},
    }
    async with _session_factory() as session:
        await session.execute(
            text("CREATE TABLE IF NOT EXISTS role3_chaos_changes (idpk TEXT PRIMARY KEY)")
        )
        await session.execute(text("INSERT INTO role3_chaos_changes VALUES (:id)"), {"id": key})
        session.add(
            OutboxMessage(
                dedupe_key="chaos:" + key, payload=payload, exchange="", routing_key="role3-chaos"
            )
        )
        await session.commit()
    os._exit(23)  # corte del proceso backend, sin ejecutar cleanup tras el commit


async def relay(key):
    import pika
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.models import OutboxMessage

    engine = create_async_engine(os.environ["DATABASE_URL"])
    factory = async_sessionmaker(engine, expire_on_commit=False)
    connection = None
    try:
        async with factory() as session:
            row = (
                await session.execute(
                    select(OutboxMessage).where(OutboxMessage.dedupe_key == "chaos:" + key)
                )
            ).scalar_one()
            connection = pika.BlockingConnection(
                pika.ConnectionParameters(
                    "127.0.0.1", 5674, socket_timeout=3, connection_attempts=1
                )
            )
            channel = connection.channel()
            channel.queue_declare(queue="role3-chaos", durable=True)
            channel.confirm_delivery()
            channel.basic_publish(
                exchange="",
                routing_key="role3-chaos",
                body=json.dumps(row.payload),
                mandatory=True,
                properties=pika.BasicProperties(delivery_mode=2),
            )
            row.sent_at = datetime.now(UTC)
            await session.commit()
            method, _, body = channel.basic_get("role3-chaos", auto_ack=True)
            assert method and json.loads(body)["idpk"] == key
            assert json.loads(body)["msgId"] == os.environ["CHAOS_MSGID"]
            return row.payload
    finally:
        if connection is not None and connection.is_open:
            connection.close()
        await engine.dispose()


def main():
    guard()
    if "--writer" in sys.argv:
        asyncio.run(write_and_die())
        return
    os.environ["CHAOS_IDPK"] = str(uuid.uuid4())
    os.environ["CHAOS_MSGID"] = str(uuid.uuid4())
    deadline = datetime.now(UTC) + timedelta(seconds=120)
    child = subprocess.run([sys.executable, __file__, "--writer"], cwd=ROOT, env=os.environ.copy())
    assert child.returncode == 23, "writer no llegó al corte posterior al commit"
    key = os.environ["CHAOS_IDPK"]
    broker = os.environ.get("CHAOS_BROKER_CONTAINER", "energyshark-e3-role3-broker")
    docker = os.environ.get("DOCKER_BIN", "docker")
    assert broker == "energyshark-e3-role3-broker", "solo contenedor de pruebas dedicado"
    subprocess.run([docker, "stop", broker], check=True, stdout=subprocess.DEVNULL)
    try:
        asyncio.run(relay(key))
        raise AssertionError("publicación no debería funcionar con broker caído")
    except Exception as error:
        if isinstance(error, AssertionError):
            raise
    finally:
        subprocess.run([docker, "start", broker], check=True, stdout=subprocess.DEVNULL)
    recovered = time.monotonic()
    last_error = None
    for _ in range(50):
        try:
            payload = asyncio.run(relay(key))
            break
        except Exception as error:
            last_error = error
            time.sleep(1)
    else:
        raise RuntimeError("broker no recuperado") from last_error
    elapsed = time.monotonic() - recovered
    evidence = {
        "idpk": key,
        "msgId": payload["msgId"],
        "writerExitCode": 23,
        "lostMessages": 0,
        "backlogForCommittedChange": 0,
        "recoverySeconds": elapsed,
        "within60Seconds": elapsed <= 60,
        "reportWithinWindow": datetime.now(UTC) < deadline,
        "scope": "local PostgreSQL + RabbitMQ; no AWS/producción",
    }
    assert evidence["within60Seconds"] and evidence["reportWithinWindow"]
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()

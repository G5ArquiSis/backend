"""Operaciones transaccionales e idempotentes de saga; no aplica ledger."""

from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.market.models import MarketBid, SellerBid, SellerOffer
from app.models import LedgerEvent, WalletEvent
from app.outbox import Destination, enqueue_publish
from app.saga.models import SagaRun, SagaTransition, SagaWalletPermit


class Conflict(ValueError):
    pass


def stable_key(idpk, operation):
    return str(uuid5(NAMESPACE_URL, f"energyshark:saga:v1:{idpk}:{operation}"))


async def transition(session, data):
    await session.execute(text("SELECT pg_advisory_xact_lock(21730074)"))
    values = dict(
        event_id=data["eventId"],
        idpk=data["idpk"],
        cycle_id=data["cycleId"],
        role=data["role"],
        state=data["state"],
        terminal=data["terminal"],
        swap_id=data.get("swapId"),
    )
    existing = (
        await session.execute(
            select(SagaTransition).where(SagaTransition.event_id == data["eventId"])
        )
    ).scalar_one_or_none()
    if existing and any(getattr(existing, k) != v for k, v in values.items()):
        raise Conflict("eventId reutilizado con otro contenido")
    await session.execute(insert(SagaTransition).values(**values).on_conflict_do_nothing())
    return {"status": "recorded"}


async def reserve(session, data, settings):
    await session.execute(text("SELECT pg_advisory_xact_lock(21730072)"))
    run = await session.get(SagaRun, data["idpk"])
    if run:
        if run.cycle_id != data["cycleId"]:
            raise Conflict("cycleId incompatible")
        if run.bid_idpk != data["bidIdpk"] or run.role != data["role"]:
            raise Conflict("idpk reutilizado")
        return run.input
    model = SellerBid if data["role"] == "seller" else MarketBid
    bid = (
        await session.execute(select(model).where(model.idpk == data["bidIdpk"]).with_for_update())
    ).scalar_one_or_none()
    if bid is None or bid.cycle_id != data["cycleId"]:
        raise Conflict("bid inexistente o de otro ciclo")
    status = (
        await session.execute(
            select(LedgerEvent)
            .where(LedgerEvent.cycle_id == bid.cycle_id, LedgerEvent.kind == "status-statement")
            .order_by(LedgerEvent.id.desc())
            .limit(1)
        )
    ).scalar_one()
    market = status.payload["data"]["market"]
    from app.saga.tasks import instant

    closes = instant(market["closesAt"])
    if datetime.now(UTC) >= closes:
        raise Conflict("MARKET_CLOSED")
    role = data["role"]
    if role == "seller" and bid.status != "reserved":
        raise Conflict("bid no reservado por la estrategia E2")
    if role == "buyer" and bid.state != "proposed":
        raise Conflict("bid no propuesto")
    keys = {op: stable_key(data["idpk"], op) for op in ("propose", "accept", "cancel")}
    from app.ledger import round2

    amount = float(
        round2(bid.quantity * (bid.price_per_energy if role == "seller" else bid.swap_price))
    )
    expires = (
        min(datetime.now(UTC) + timedelta(seconds=55), closes)
        if role == "seller"
        else bid.swap_expires_at
    )
    payload = {
        "version": 1,
        "idpk": data["idpk"],
        "bidIdpk": bid.idpk,
        "cycleId": bid.cycle_id,
        "role": role,
        "closesAt": closes.isoformat(),
        "operationKeys": keys,
        "expiresAt": expires.isoformat(),
        "offerId": bid.offer_id,
        "quantity": int(bid.quantity),
        "amount": amount,
        "pricePerEnergy": float(bid.price_per_energy),
        "give": {"asset": "KWH", "amount": int(bid.quantity)},
        "take": {"asset": "CR", "amount": amount},
        "memo": bid.offer_id,
    }
    if role == "seller":
        payload.update(buyerCity=bid.buyer_city, target=bid.msg_id)
    else:
        payload.update(seller=bid.seller, swapId=bid.swap_id, swapToken=bid.swap_token)
    session.add(
        SagaRun(
            idpk=data["idpk"],
            cycle_id=bid.cycle_id,
            role=role,
            bid_idpk=bid.idpk,
            closes_at=closes,
            reserved=int(bid.quantity) if role == "seller" else 0,
            input=payload,
            swap_id=payload.get("swapId"),
        )
    )
    await transition(
        session,
        {
            **payload,
            "state": "Reservado" if role == "seller" else "Inicio",
            "terminal": False,
            "eventId": f"{data['idpk']}:start",
        },
    )
    return payload


async def compensate(session, data, settings):
    run = await session.get(SagaRun, data["idpk"], with_for_update=True)
    if run is None:
        raise Conflict("saga inexistente")
    if run.status == "settled":
        raise Conflict("no se compensa una liquidación")
    if run.released:
        return {"status": "compensated", "released": False}
    swap_id = data.get("swapId") or run.swap_id
    if swap_id:
        events = (
            (await session.execute(select(WalletEvent).where(WalletEvent.swap_id == swap_id)))
            .scalars()
            .all()
        )
        if any(e.event_type == "swap-settled" for e in events):
            raise Conflict("swap liquidado")
        terminal = any(
            e.event_type in ("swap-expired", "swap-cancelled")
            or (e.event_type == "swap-rejected" and e.payload.get("reason") == "INSUFFICIENT_ASSET")
            for e in events
        )
        observed = run.input.get("walletObservation", {})
        terminal = terminal or (
            observed.get("swapId") == swap_id
            and observed.get("status") in ("cancelled", "expired", "rejected")
        )
        if not terminal:
            raise Conflict("falta evidencia terminal wallet; reconciliar antes")
    else:
        rejected = (
            await session.execute(
                select(WalletEvent)
                .where(
                    WalletEvent.operation_idpk == run.input["operationKeys"]["propose"],
                    WalletEvent.event_type == "swap-rejected",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if rejected is None:
            raise Conflict("propuesta incierta: falta rechazo confirmado")
    if run.role == "seller":
        bid = (
            await session.execute(
                select(SellerBid).where(SellerBid.idpk == run.bid_idpk).with_for_update()
            )
        ).scalar_one()
        if bid.status not in ("cancelled", "expired", "rejected"):
            offer = (
                await session.execute(
                    select(SellerOffer)
                    .where(SellerOffer.cycle_id == run.cycle_id)
                    .with_for_update()
                )
            ).scalar_one()
            from app.market.seller import restore_offer_remaining

            now = datetime.now(UTC)
            publish_settings = settings
            if offer.last_offer_at is None or now >= offer.last_offer_at:
                publish_settings = settings.model_copy(update={"market_enabled": False})
            await restore_offer_remaining(
                session,
                run.cycle_id,
                min(offer.quantity, offer.remaining + run.reserved),
                now,
                publish_settings,
            )
            bid.status = "cancelled"
    run.released = True
    run.status = "compensated"
    run.reason = data.get("reason")
    run.terminal_at = datetime.now(UTC)
    await transition(
        session,
        {
            "idpk": run.idpk,
            "cycleId": run.cycle_id,
            "role": run.role,
            "state": "Compensado",
            "terminal": True,
            "swapId": swap_id,
            "eventId": f"{run.idpk}:compensated",
        },
    )
    return {"status": "compensated", "released": True}


async def result(session, data):
    run = await session.get(SagaRun, data["idpk"], with_for_update=True)
    if run is None:
        raise Conflict("saga inexistente")
    status = data["status"]
    if status not in ("settled", "rejected", "compensated"):
        raise Conflict("estado no terminal")
    if run.terminal_at:
        if run.status != status:
            raise Conflict("resultado terminal incompatible")
        return {"status": status}
    if status == "compensated" or (run.role == "seller" and status == "rejected" and run.reserved):
        raise Conflict("usar compensate para liberar reserva")
    swap_id = data.get("swapId") or run.swap_id
    if status == "settled":
        settled = (
            await session.execute(
                select(WalletEvent.id)
                .where(WalletEvent.swap_id == swap_id, WalletEvent.event_type == "swap-settled")
                .limit(1)
            )
        ).scalar_one_or_none()
        observed = run.input.get("walletObservation", {})
        if settled is None and not (
            observed.get("status") == "settled" and observed.get("swapId") == swap_id
        ):
            raise Conflict("ledger aún no recibió swap-settled ni hay observación oficial")
    if status == "settled" and run.role == "seller":
        bid = (
            await session.execute(
                select(SellerBid).where(SellerBid.idpk == run.bid_idpk).with_for_update()
            )
        ).scalar_one()
        bid.status = "settled"
        from app.config import get_settings
        from app.market.seller import publish_current_offer_remaining

        await publish_current_offer_remaining(
            session, run.cycle_id, datetime.now(UTC), get_settings()
        )
    run.status, run.swap_id = status, swap_id
    run.reason, run.terminal_at = data.get("reason"), datetime.now(UTC)
    if run.role == "buyer":
        bid = (
            await session.execute(
                select(MarketBid).where(MarketBid.idpk == run.bid_idpk).with_for_update()
            )
        ).scalar_one()
        if status == "settled":
            bid.state, bid.reason = "settled", None
        elif bid.state != "settled" and bid.state not in ("failed", "expired", "rejected"):
            from app.market.buyer import _fail_swap

            await _fail_swap(session, bid, "failed", data.get("reason") or "SAGA_REJECTED")
    await transition(
        session,
        {
            "idpk": run.idpk,
            "cycleId": run.cycle_id,
            "role": run.role,
            "state": status,
            "terminal": True,
            "swapId": swap_id,
            "eventId": f"{run.idpk}:{status}",
        },
    )
    return {"status": status, "demandCovered": status == "settled"}


async def notify(session, data, settings):
    run = await session.get(SagaRun, data["idpk"], with_for_update=True)
    if run is None or run.role != "seller":
        raise Conflict("saga vendedor inexistente")
    # Token y términos salen del evento oficial persistido, no del caller.
    event = (
        await session.execute(
            select(WalletEvent)
            .where(
                WalletEvent.operation_idpk == run.input["operationKeys"]["propose"],
                WalletEvent.event_type == "swap-proposed",
            )
            .order_by(WalletEvent.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if event is None:
        raise Conflict("swap-proposed pendiente")
    info = event.payload["data"]
    run.swap_id = info["swapId"]
    bid = (
        await session.execute(
            select(SellerBid).where(SellerBid.idpk == run.bid_idpk).with_for_update()
        )
    ).scalar_one()
    bid.swap_id = info["swapId"]
    from app.wallet.correlation import register_swap_cycle

    await register_swap_cycle(session, info["swapId"], run.cycle_id)
    payload = {
        "type": "bid-accepted",
        "idpk": stable_key(run.idpk, "notice"),
        "msgId": stable_key(run.idpk, "notice-msg"),
        "cityId": settings.city_code,
        "cycleId": run.cycle_id,
        "timestamp": event.payload["timestamp"],
        "data": {
            "target": run.input["target"],
            "offerId": run.input["offerId"],
            "quantity": run.input["quantity"],
            "pricePerEnergy": run.input["pricePerEnergy"],
            "amount": run.input["amount"],
            "swapId": info["swapId"],
            "swapToken": info["token"],
            "expiresAt": info["expiresAt"],
        },
    }
    await enqueue_publish(
        session, f"saga:{run.idpk}:notice", payload, Destination.city(run.input["buyerCity"])
    )
    return {"status": "queued", "swapId": info["swapId"], "expiresAt": info["expiresAt"]}


async def rate_permit(session, kind, now):
    if kind not in ("read", "write"):
        raise Conflict("kind inválido")
    await session.execute(text("SELECT pg_advisory_xact_lock(21730073)"))
    rows = (
        (
            await session.execute(
                select(SagaWalletPermit)
                .where(
                    SagaWalletPermit.kind == kind, SagaWalletPermit.ts > now - timedelta(seconds=60)
                )
                .order_by(SagaWalletPermit.ts)
            )
        )
        .scalars()
        .all()
    )
    # Reservar mitad del cupo para E2/reconciliación; rol1 puede bajar concurrencia.
    if len(rows) >= (60 if kind == "write" else 150):
        return {
            "granted": False,
            "retryAfterSeconds": max(1, int(61 - (now - rows[0].ts).total_seconds())),
        }
    session.add(SagaWalletPermit(kind=kind, ts=now))
    return {"granted": True, "retryAfterSeconds": 0}


async def signals(session, now):
    runs = (await session.execute(select(SagaRun))).scalars().all()
    cycles = {}
    for r in runs:
        c = cycles.setdefault(
            r.cycle_id,
            {
                "total": 0,
                "terminalBeforeClose": 0,
                "openAfterClose60": 0,
                "reservationsAtClose": 0,
                "failed": 0,
            },
        )
        c["total"] += 1
        c["terminalBeforeClose"] += int(r.terminal_at is not None and r.terminal_at <= r.closes_at)
        c["openAfterClose60"] += int(
            r.terminal_at is None and now > r.closes_at + timedelta(seconds=60)
        )
        c["reservationsAtClose"] += (
            r.reserved
            if (now >= r.closes_at and (r.terminal_at is None or r.terminal_at > r.closes_at))
            else 0
        )
        c["failed"] += int(r.status in ("rejected", "compensated"))
    transitions = (
        (
            await session.execute(
                select(SagaTransition).where(
                    SagaTransition.state.in_(
                        ("SagaWalletTransient", "SagaTransportError", "Timeout")
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    for c in cycles.values():
        c["technicalFailuresOrTimeouts"] = 0
    for t in transitions:
        if t.cycle_id in cycles:
            cycles[t.cycle_id]["technicalFailuresOrTimeouts"] += 1
    for c in cycles.values():
        c["resolvedBeforeCloseRatio"] = c["terminalBeforeClose"] / c["total"]
        c["failureRatio"] = c["failed"] / c["total"]
    return {"asOf": now.isoformat(), "cycles": cycles, "source": "master-observed"}


async def manages_event(session, message):
    """Evita que el worker E2 emita/compense por una operación de saga."""
    data = message.get("data", {})
    runs = (
        (await session.execute(select(SagaRun).where(SagaRun.status == "running"))).scalars().all()
    )
    for run in runs:
        if (data.get("swapId") and data["swapId"] == run.swap_id) or (
            data.get("idpk") in run.input.get("operationKeys", {}).values()
        ):
            if data.get("swapId"):
                run.swap_id = data["swapId"]
                from app.wallet.correlation import register_swap_cycle

                await register_swap_cycle(session, run.swap_id, run.cycle_id)
            return True
    return False


async def observation(session, data):
    run = await session.get(SagaRun, data["idpk"], with_for_update=True)
    if run is None:
        raise Conflict("saga inexistente")
    info = data["observation"]
    swap_id = info.get("swapId") or data.get("swapId")
    if run.swap_id and swap_id and run.swap_id != swap_id:
        raise Conflict("swapId incompatible")
    run.swap_id = swap_id or run.swap_id
    previous = run.input.get("walletObservation", {})
    if previous.get("status") not in ("settled", "cancelled", "expired", "rejected"):
        run.input = {**run.input, "walletObservation": {**info, "swapId": run.swap_id}}
    return {"status": "recorded"}

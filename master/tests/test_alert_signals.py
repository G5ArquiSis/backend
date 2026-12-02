"""Señales de las alertas "Wallet lenta" y "Ledger desviado" (RNF01 de la E3, docs/alertas.md).

Tests puros: sin base, sin red y sin agente de New Relic.
"""

import json

import pytest

from app import metrics


@pytest.fixture
def recorded(monkeypatch) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(metrics, "sink", lambda kind, attributes: events.append((kind, attributes)))
    return events


# --- Wallet lenta -----------------------------------------------------------------------


def test_each_wallet_call_carries_its_correlation_keys(recorded) -> None:
    with metrics.wallet_call_context(cycle_id="cycle-7"):
        with metrics.wallet_call_context(idpk="bid-1"):
            metrics.wallet_call_hook("POST", "swaps/s-9/accept", 202, 1.5)
        metrics.wallet_call_hook("GET", "balance", 200, 0.1)
    metrics.wallet_call_hook("POST", "swaps", 202, 0.2)

    accept, balance, propose = (attributes for _, attributes in recorded)
    assert accept | {"durationMs": None} == {
        "method": "POST",
        "endpoint": "/swaps/{swapId}/accept",
        "status": 202,
        "outcome": "ok",
        "durationMs": None,
        "swapId": "s-9",
        "cycleId": "cycle-7",
        "idpk": "bid-1",
    }
    # Al salir de cada bloque su llave deja de aplicarse.
    assert balance["cycleId"] == "cycle-7" and "idpk" not in balance and "swapId" not in balance
    assert "cycleId" not in propose and "swapId" not in propose


def test_unknown_correlation_keys_are_rejected() -> None:
    with pytest.raises(TypeError), metrics.wallet_call_context(swapid="x"):
        pass


@pytest.mark.parametrize(
    ("path", "swap_id"),
    [("swaps/abc/accept", "abc"), ("/swaps/abc", "abc"), ("swaps", None), ("balance", None)],
)
def test_swap_id_from_the_path(path, swap_id) -> None:
    assert metrics.wallet_swap_id(path) == swap_id


def test_inside_a_lambda_the_call_becomes_an_emf_log_line(monkeypatch, capsys) -> None:
    """En la saga no hay agente: CloudWatch arma la métrica con la línea, sin otra llamada."""
    sent = []
    monkeypatch.setattr(metrics, "_send_to_new_relic", lambda *args: sent.append(args))
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "energyshark-aceptar")

    with metrics.wallet_call_context(idpk="bid-1"):
        metrics.wallet_call_hook("POST", "swaps/s-9/accept", 504, 2.25)

    line = json.loads(capsys.readouterr().out)
    assert sent == []
    assert line["event"] == "WalletCall"
    assert line["WalletCallDuration"] == 2250.0 and line["Service"] == "wallet"
    assert line["swapId"] == "s-9" and line["idpk"] == "bid-1" and line["outcome"] == "retryable"
    (directive,) = line["_aws"]["CloudWatchMetrics"]
    assert directive == {
        "Namespace": "EnergyShark",
        "Dimensions": [["Service"]],
        "Metrics": [{"Name": "WalletCallDuration", "Unit": "Milliseconds"}],
    }


def test_outside_a_lambda_the_event_goes_to_new_relic(monkeypatch, capsys) -> None:
    sent = []
    monkeypatch.setattr(metrics, "_send_to_new_relic", lambda *args: sent.append(args))
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)

    metrics.record("WalletCall", {"durationMs": 10.0})

    assert sent == [("WalletCall", {"durationMs": 10.0})]
    assert capsys.readouterr().out == ""


def test_other_events_in_a_lambda_are_plain_json() -> None:
    line = json.loads(metrics.log_line("LedgerReconciliation", {"deviated": True}))
    assert line == {"event": "LedgerReconciliation", "deviated": True}


# --- Ledger desviado ----------------------------------------------------------------------


def test_matching_balances_are_not_a_deviation() -> None:
    delta = {"CR": {"available": "0.00", "held": "0"}, "KWH": {"available": "0", "held": "0"}}

    attributes = metrics.ledger_reconciliation_attributes(
        delta, cycle_id="cycle-1", at_close=True, entries_imported=3
    )

    assert attributes == {
        "cycleId": "cycle-1",
        "atClose": True,
        "outcome": "ok",
        "entriesImported": 3,
        "crAvailableDelta": 0.0,
        "crHeldDelta": 0.0,
        "crDeltaAbs": 0.0,
        "kwhAvailableDelta": 0.0,
        "kwhHeldDelta": 0.0,
        "kwhDeltaAbs": 0.0,
        "deviated": False,
    }


def test_any_difference_is_a_deviation_with_its_sign_and_size() -> None:
    """GET /balance tiene 5 kWh retenidos menos que el ledger local: un evento se aplicó mal."""
    delta = {"CR": {"available": "0", "held": "0"}, "KWH": {"available": "0", "held": "-5"}}

    attributes = metrics.ledger_reconciliation_attributes(
        delta, cycle_id="cycle-2", at_close=False, entries_imported=0
    )

    assert attributes["deviated"] is True
    assert attributes["kwhHeldDelta"] == -5.0 and attributes["kwhDeltaAbs"] == 5.0
    assert attributes["crDeltaAbs"] == 0.0 and attributes["atClose"] is False


def test_unreadable_or_missing_assets_do_not_break_the_signal() -> None:
    attributes = metrics.ledger_reconciliation_attributes(
        {"CR": {"available": "abc", "held": "1"}}, cycle_id=None, at_close=True, entries_imported=0
    )
    assert "crAvailableDelta" not in attributes and attributes["crHeldDelta"] == 1.0
    assert attributes["kwhDeltaAbs"] == 0.0 and attributes["deviated"] is True


def test_failed_reconciliation() -> None:
    assert metrics.ledger_reconciliation_failed("cycle-3", at_close=True, error="WalletError") == {
        "cycleId": "cycle-3",
        "atClose": True,
        "outcome": "error",
        "error": "WalletError",
    }

from unittest.mock import Mock

import httpx

import consumer
from config import get_settings
from master_client import MasterUnavailableError


def test_start_never_published_to_broker(monkeypatch):
    master = Mock()
    master.retirar_pendientes.return_value = [
        {
            "id": 1,
            "exchange": "saga",
            "payload": {"type": "start-execution", "idpk": "x", "cycleId": "c"},
        }
    ]
    publish = Mock()
    monkeypatch.setattr(consumer, "publish_message", publish)
    consumer.publish_pending(Mock(), master, get_settings())
    master.iniciar_saga.assert_called_once_with(1)
    master.confirmar_envio.assert_not_called()  # master marca solo al responder el gateway
    publish.assert_not_called()


def test_failed_start_is_not_marked_sent(monkeypatch):
    master = Mock()
    master.retirar_pendientes.return_value = [{"id": 1, "payload": {"type": "start-execution"}}]
    master.iniciar_saga.side_effect = MasterUnavailableError("offline")
    publish = Mock()
    monkeypatch.setattr(consumer, "publish_message", publish)
    consumer.publish_pending(Mock(), master, get_settings())
    publish.assert_not_called()
    master.confirmar_envio.assert_not_called()


def test_iniciar_saga_manda_el_token_bearer_de_master(master_with, monkeypatch):

    monkeypatch.setenv("SAGA_INTERNAL_TOKEN", "token-de-prueba")
    get_settings.cache_clear()
    vistos = []

    def handler(request):
        vistos.append((request.url.path, request.headers.get("authorization")))
        return httpx.Response(200, json={})

    try:
        master_with(handler).iniciar_saga(7)
    finally:
        get_settings.cache_clear()
    assert vistos == [("/internal/saga/start/7", "Bearer token-de-prueba")]

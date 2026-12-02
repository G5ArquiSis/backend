from unittest.mock import Mock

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

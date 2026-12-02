"""La Lambda de la saga solo trae httpx y PyJWT en su layer (saga-layer-requirements.txt).

Si `app.saga.lambda_handler` (o lo que importa) empieza a requerir sqlalchemy, fastapi, asyncpg o
pydantic, la Lambda fallaría en producción con ImportModuleError. Este test lo detecta antes:
importa el handler y el wrapper de infra con esos módulos bloqueados.
"""

import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

CODIGO = """
import sys
for nombre in ("sqlalchemy", "asyncpg", "fastapi", "pydantic", "pydantic_settings", "newrelic"):
    sys.modules[nombre] = None  # cualquier import posterior lanza ImportError
sys.path[:0] = [{master!r}, {lambda_dir!r}]
import saga_handler
from app.saga.lambda_handler import handler
assert callable(handler) and callable(saga_handler.handler)
"""


def test_handler_de_la_saga_no_importa_dependencias_fuera_del_layer():
    codigo = CODIGO.format(
        master=str(RAIZ / "master"), lambda_dir=str(RAIZ / "infra" / "live" / "lambda")
    )
    resultado = subprocess.run(
        [sys.executable, "-c", codigo], capture_output=True, text=True, check=False
    )
    assert resultado.returncode == 0, resultado.stderr


def test_wrapper_aplana_el_evento_del_asl():
    sys.path.insert(0, str(RAIZ / "infra" / "live" / "lambda"))
    try:
        import saga_handler
    finally:
        sys.path.pop(0)
    plano = saga_handler.aplanar(
        {
            "task": "Resultado",
            "taskToken": "",
            "event": {"idpk": "i", "taskToken": "viejo", "status": "x"},
            "overrides": {"status": "settled"},
        }
    )
    assert plano == {"idpk": "i", "status": "settled", "task": "Resultado"}
    callback = saga_handler.aplanar({"task": "Aceptar", "taskToken": "t", "event": {"idpk": "i"}})
    assert callback == {"idpk": "i", "task": "Aceptar", "taskToken": "t"}
    ya_plano = {"task": "Reservar", "idpk": "i"}
    assert saga_handler.aplanar(ya_plano) is ya_plano


def test_wrapper_carga_el_token_de_master_desde_su_secreto(monkeypatch):
    sys.path.insert(0, str(RAIZ / "infra" / "live" / "lambda"))
    try:
        import saga_handler
    finally:
        sys.path.pop(0)
    pedidos = []

    class FakeBoto3:
        @staticmethod
        def client(nombre):
            class Cliente:
                @staticmethod
                def get_secret_value(SecretId):
                    pedidos.append(SecretId)
                    return {"SecretString": f"valor-de-{SecretId}\n"}

            return Cliente

    monkeypatch.setitem(sys.modules, "boto3", FakeBoto3)
    monkeypatch.setattr(saga_handler, "_secreto_cargado", False)
    for nombre in ("WALLET_API_KEY", "SAGA_MASTER_TOKEN"):
        monkeypatch.delenv(nombre, raising=False)
    monkeypatch.setenv("WALLET_API_KEY_SECRET_ARN", "arn-wallet")
    monkeypatch.setenv("SAGA_INTERNAL_TOKEN_SECRET_ARN", "arn-token")
    saga_handler._cargar_secretos()
    import os

    assert os.environ["WALLET_API_KEY"] == "valor-de-arn-wallet"
    assert os.environ["SAGA_MASTER_TOKEN"] == "valor-de-arn-token"
    assert pedidos == ["arn-wallet", "arn-token"]
    monkeypatch.delenv("WALLET_API_KEY")
    monkeypatch.delenv("SAGA_MASTER_TOKEN")

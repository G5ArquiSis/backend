"""ADR 0010: /internal/saga/* exige el token bearer compartido con la Lambda y connector."""

import pytest

from app.config import get_settings

TOKEN = "token-de-prueba"
INVALIDO = {"idpk": "no-es-uuid", "cycleId": "c", "role": "seller"}  # 422 si pasa la auth


@pytest.fixture
def con_token(app):
    ajustes = get_settings().model_copy(update={"saga_internal_token": TOKEN})
    app.dependency_overrides[get_settings] = lambda: ajustes
    yield
    app.dependency_overrides.pop(get_settings, None)


@pytest.fixture
def sin_token(app):
    ajustes = get_settings().model_copy(update={"saga_internal_token": None})
    app.dependency_overrides[get_settings] = lambda: ajustes
    yield
    app.dependency_overrides.pop(get_settings, None)


async def test_sin_header_responde_401_antes_de_validar_el_cuerpo(client, con_token):
    respuesta = await client.post("/internal/saga/transition", json=INVALIDO)
    assert respuesta.status_code == 401


async def test_token_malo_responde_401(client, con_token):
    for header in ("Bearer otro", "Basic " + TOKEN, TOKEN, "Bearer "):
        respuesta = await client.post(
            "/internal/saga/transition", json=INVALIDO, headers={"Authorization": header}
        )
        assert respuesta.status_code == 401, header


async def test_token_bueno_pasa_la_autenticacion(client, con_token):
    respuesta = await client.post(
        "/internal/saga/transition",
        json=INVALIDO,
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert respuesta.status_code == 422  # llegó a la validación del cuerpo


async def test_token_protege_tambien_las_rutas_get(client, con_token):
    assert (await client.get("/internal/saga/signals")).status_code == 401


async def test_setting_vacio_responde_503_aunque_mande_token(client, sin_token):
    respuesta = await client.post(
        "/internal/saga/transition", json=INVALIDO, headers={"Authorization": "Bearer algo"}
    )
    assert respuesta.status_code == 503
    assert (await client.post("/internal/saga/transition", json=INVALIDO)).status_code == 503

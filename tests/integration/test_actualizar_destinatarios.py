import pytest
from fastapi.testclient import TestClient

from app.infrastructure.repositories import DestinatarioRepo

RUTA = "/notificaciones/destinatarios"
STOCK = "STOCK_BAJO_INSUMO"
PEDIDOS = "ACUMULACION_PEDIDOS"
URGENTE = "CONDICION_URGENTE"
VALIDACION = "Los datos enviados no cumplen las reglas establecidas"
EXITO = {"mensaje": "Destinatario actualizado correctamente"}


def _headers(llaves, rol="inventario"):
    return {"X-API-Key": llaves[rol]}


def _crear(client, headers):
    respuesta = client.post(
        RUTA,
        headers=headers,
        json={"correo": "turno@example.com", "nombre": "Turno A", "tipos": [STOCK]},
    )
    assert respuesta.status_code == 201, respuesta.text
    return f"{RUTA}/{respuesta.json()['id']}"


def _consultar(client, headers, ruta):
    respuesta = client.get(RUTA, headers=headers)
    assert respuesta.status_code == 200
    id = int(ruta.rsplit("/", 1)[-1])
    return next(item for item in respuesta.json()["items"] if item["id"] == id)


def test_actualiza_cada_campo_y_conserva_los_demas(client, llaves):
    headers = _headers(llaves)
    ruta = _crear(client, headers)
    esperado = _consultar(client, headers, ruta)
    for cambio in (
        {"nombre": "Turno B"},
        {"tipos": [PEDIDOS]},
        {"activo": False},
        {"activo": True},
    ):
        respuesta = client.patch(ruta, headers=headers, json=cambio)
        assert respuesta.status_code == 200
        assert respuesta.json() == EXITO
        esperado.update(cambio)
        assert _consultar(client, headers, ruta) == esperado


def test_autorizacion_por_propietario_y_tipos_con_excepcion_para_administracion(client, llaves):
    headers = _headers(llaves)
    ruta = _crear(client, headers)
    original = _consultar(client, headers, ruta)
    for rol, cambio in (
        ("fabricacion", {"nombre": "Ajeno"}),
        ("inventario", {"nombre": "Ajeno", "tipos": [URGENTE]}),
    ):
        respuesta = client.patch(ruta, headers=_headers(llaves, rol), json=cambio)
        assert respuesta.status_code == 403
        assert respuesta.json() == {"mensaje": "Acceso denegado"}
        assert _consultar(client, headers, ruta) == original

    respuesta = client.patch(
        ruta, headers=_headers(llaves, "notificaciones"), json={"tipos": [URGENTE]}
    )
    assert respuesta.status_code == 200
    assert _consultar(client, headers, ruta) == {**original, "tipos": [URGENTE]}


def test_id_inexistente_responde_404(client, llaves):
    respuesta = client.patch(f"{RUTA}/1", headers=_headers(llaves), json={"activo": False})
    assert respuesta.status_code == 404
    assert respuesta.json() == {"mensaje": "Destinatario no encontrado"}


@pytest.mark.parametrize(
    "cambio",
    [
        {},
        {"nombre": ""},
        {"nombre": "  "},
        {"nombre": "x" * 121},
        {"nombre": None},
        {"tipos": []},
        {"tipos": ["SIN_CATALOGO"]},
        {"tipos": None},
        {"activo": "false"},
        {"activo": 0},
        {"activo": None},
        {"correo": "otro@example.com"},
    ],
)
def test_patch_invalido_responde_422_sin_cambios(client, llaves, cambio):
    headers = _headers(llaves)
    ruta = _crear(client, headers)
    original = _consultar(client, headers, ruta)

    respuesta = client.patch(ruta, headers=headers, json=cambio)

    assert respuesta.status_code == 422
    assert respuesta.json()["mensaje"] == VALIDACION
    assert _consultar(client, headers, ruta) == original


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "invalida"}])
def test_patch_sin_llave_valida_responde_401(client, headers):
    respuesta = client.patch(f"{RUTA}/1", headers=headers, json={"activo": False})
    assert respuesta.status_code == 401
    assert respuesta.json() == {"mensaje": "Acceso denegado"}


def test_reactivacion_con_correo_ocupado_responde_409_y_revierte(client, llaves):
    headers = _headers(llaves)
    ruta = _crear(client, headers)
    assert client.patch(ruta, headers=headers, json={"activo": False}).status_code == 200
    _crear(client, headers)
    original = _consultar(client, headers, ruta)

    respuesta = client.patch(
        ruta, headers=headers, json={"activo": True, "nombre": "Revertir", "tipos": [PEDIDOS]}
    )

    assert respuesta.status_code == 409
    assert respuesta.json() == {"mensaje": "Ya existe un destinatario activo con ese correo"}
    assert _consultar(client, headers, ruta) == original


def test_falla_interna_responde_500_sin_guardar(app, client, llaves, monkeypatch):
    headers = _headers(llaves)
    ruta = _crear(client, headers)
    original = _consultar(client, headers, ruta)
    actualizar = DestinatarioRepo.actualizar

    def fallar(self, id, **cambios):
        actualizar(self, id, **cambios)
        raise RuntimeError("falla después de actualizar")

    monkeypatch.setattr(DestinatarioRepo, "actualizar", fallar)
    with TestClient(app, raise_server_exceptions=False) as cliente:
        respuesta = cliente.patch(ruta, headers=headers, json={"activo": False})

    assert respuesta.status_code == 500
    assert respuesta.json() == {
        "mensaje": "No fue posible actualizar el destinatario, intente de nuevo"
    }
    assert _consultar(client, headers, ruta) == original

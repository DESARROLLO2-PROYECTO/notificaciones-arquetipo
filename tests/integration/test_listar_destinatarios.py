from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.infrastructure.models import Destinatario
from app.infrastructure.repositories import DestinatarioRepo

RUTA = "/notificaciones/destinatarios"
STOCK = "STOCK_BAJO_INSUMO"
PEDIDOS = "ACUMULACION_PEDIDOS"
URGENTE = "CONDICION_URGENTE"


def _registrar(client, llave, correo, tipos):
    respuesta = client.post(
        RUTA,
        headers={"X-API-Key": llave},
        json={"correo": correo, "nombre": "Operaciones", "tipos": tipos},
    )
    assert respuesta.status_code == 201
    return respuesta.json()["id"]


def _listar(client, llave, **params):
    respuesta = client.get(RUTA, headers={"X-API-Key": llave}, params=params)
    assert respuesta.status_code == 200
    return respuesta.json()


def test_listado_por_rol_y_administracion_con_varios_tipos(client, llaves):
    inventario = llaves["inventario"]
    correo = "inventario@example.com"
    propio = _registrar(client, inventario, correo, [STOCK, PEDIDOS])
    otro = _registrar(client, llaves["fabricacion"], "fabricacion@example.com", [URGENTE])

    listado = _listar(client, inventario, tamano=1)
    assert (
        listado["pagina"] == listado["tamano"] == listado["totalPaginas"] == listado["total"] == 1
    )
    (item,) = listado["items"]
    fecha = datetime.fromisoformat(item["fechaRegistro"])
    assert fecha.utcoffset() == timedelta(0)
    assert item == {
        "id": propio,
        "correo": correo,
        "nombre": "Operaciones",
        "tipos": [PEDIDOS, STOCK],
        "activo": True,
        "fechaRegistro": item["fechaRegistro"],
    }

    listado_admin = _listar(client, llaves["notificaciones"], tamano=1)
    assert listado_admin["total"] == listado_admin["totalPaginas"] == 2
    assert [item["id"] for item in listado_admin["items"]] == [otro]
    segunda = _listar(client, llaves["notificaciones"], pagina=2, tamano=1)
    assert segunda["pagina"] == 2
    assert [item["id"] for item in segunda["items"]] == [propio]


def test_listado_por_defecto_devuelve_los_20_mas_recientes(client, llaves):
    llave = llaves["inventario"]
    ids = [_registrar(client, llave, f"registro{i}@example.com", [STOCK]) for i in range(21)]

    primera = _listar(client, llave)
    assert primera["pagina"] == 1
    assert primera["tamano"] == 20
    assert primera["total"] == 21
    assert primera["totalPaginas"] == 2
    assert [item["id"] for item in primera["items"]] == ids[:0:-1]

    segunda = _listar(client, llave, pagina=2, tamano=20)
    assert [item["id"] for item in segunda["items"]] == ids[:1]


def test_filtro_activo_se_aplica_a_items_y_totales(client, llaves, postgres):
    llave = llaves["inventario"]
    activo = _registrar(client, llave, "activo@example.com", [STOCK])
    inactivo = _registrar(client, llave, "inactivo@example.com", [STOCK])
    with postgres.begin() as conexion:
        conexion.execute(
            update(Destinatario).where(Destinatario.id == inactivo).values(activo=False)
        )

    for filtro, esperado in (("true", activo), ("false", inactivo)):
        listado = _listar(client, llave, activo=filtro)
        assert listado["total"] == listado["totalPaginas"] == 1
        (item,) = listado["items"]
        assert item["id"] == esperado
        assert item["activo"] is (filtro == "true")


def test_consulta_sin_resultados_tiene_mensaje_y_metadatos(client, llaves):
    llave = llaves["inventario"]
    _registrar(client, llave, "activo@example.com", [STOCK])

    assert _listar(client, llave, activo="false") == {
        "items": [],
        "pagina": 1,
        "tamano": 20,
        "totalPaginas": 0,
        "total": 0,
        "mensaje": "No hay destinatarios registrados",
    }


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("pagina", "abc"),
        ("pagina", "1.5"),
        ("pagina", "0"),
        ("tamano", "abc"),
        ("tamano", "1.5"),
        ("tamano", "0"),
        ("tamano", "101"),
        ("activo", "quizas"),
    ],
)
def test_parametros_invalidos_responden_422(client, llaves, campo, valor):
    respuesta = client.get(RUTA, headers={"X-API-Key": llaves["inventario"]}, params={campo: valor})

    assert respuesta.status_code == 422
    assert respuesta.json()["mensaje"] == "Solicitud inválida: verifique los parámetros enviados"
    assert campo in {error["campo"] for error in respuesta.json()["errores"]}


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "llave-invalida"}])
def test_llave_ausente_o_invalida_responde_401(client, headers):
    respuesta = client.get(RUTA, headers=headers)

    assert respuesta.status_code == 401
    assert respuesta.json() == {"mensaje": "Acceso denegado"}


def test_falla_de_consulta_responde_500(app, llaves, monkeypatch):
    def fallar(self, **filtros):
        raise RuntimeError("falla de consulta simulada")

    monkeypatch.setattr(DestinatarioRepo, "listar", fallar)
    with TestClient(app, raise_server_exceptions=False) as cliente:
        respuesta = cliente.get(RUTA, headers={"X-API-Key": llaves["inventario"]})

    assert respuesta.status_code == 500
    assert respuesta.json() == {
        "mensaje": "No fue posible consultar los destinatarios, intente de nuevo"
    }

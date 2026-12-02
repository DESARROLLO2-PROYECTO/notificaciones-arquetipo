import time
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import UUID

import pytest
from sqlalchemy import update

from app.infrastructure.models import Notificacion

URL = "/notificaciones/estado"
MSG_422 = "Solicitud inválida: verifique los parámetros enviados"
MSG_500 = "No fue posible consultar las notificaciones, intente de nuevo"


def headers(llaves, rol):
    return {"X-API-Key": llaves[rol]}


def crear_stock(client, llaves, n, prefijo="INS"):
    """Crea n notificaciones de stock bajo (emite inventario), una por producto."""
    for i in range(n):
        r = client.post(
            "/notificaciones",
            headers=headers(llaves, "inventario"),
            json={
                "tipo": "STOCK_BAJO_INSUMO",
                "evento": "DETECTADA",
                "productoId": f"{prefijo}-{i:03d}",
                "nombre": f"Insumo {i}",
                "stockActual": 1,
                "stockMinimo": 10,
            },
        )
        assert r.status_code == 201, r.text


def crear_condicion(client, llaves, n):
    for i in range(n):
        r = client.post(
            "/notificaciones",
            headers=headers(llaves, "fabricacion"),
            json={
                "tipo": "CONDICION_URGENTE",
                "evento": "DETECTADA",
                "codigoCondicion": f"C-{i:03d}",
                "descripcion": f"Condición {i}",
            },
        )
        assert r.status_code == 201, r.text


# ---------- 200: estructura, orden, campos (criterios 1, 2, 5) ----------


def test_listado_con_estructura_orden_y_campos(client, llaves):
    crear_stock(client, llaves, 3)

    r = client.get(URL, headers=headers(llaves, "notificaciones"))

    assert r.status_code == 200
    cuerpo = r.json()
    assert set(cuerpo) >= {"items", "pagina", "tamano", "totalPaginas", "total"}
    assert "mensaje" not in cuerpo
    assert (cuerpo["pagina"], cuerpo["tamano"], cuerpo["total"]) == (1, 20, 3)

    fechas = [i["fechaRegistro"] for i in cuerpo["items"]]
    assert fechas == sorted(fechas, reverse=True)

    item = cuerpo["items"][0]
    assert len(item["id"]) == 36
    assert item["tipo"] == "STOCK_BAJO_INSUMO"
    assert item["destino"] in {"inventario", "fabricacion"}
    assert len(item["mensaje"]) <= 200
    assert item["fechaRegistro"].endswith(("Z", "+00:00"))
    assert item["estado"] == "pendiente_publicacion" or item["estado"] == "publicada"
    assert item["leida"] is False
    assert {"productoId", "nombre", "stockActual", "stockMinimo"} <= set(item)
    assert "codigoCondicion" not in item


def test_nueva_notificacion_aparece_al_consultar_de_nuevo(client, llaves):
    crear_stock(client, llaves, 1)
    h = headers(llaves, "notificaciones")
    assert client.get(URL, headers=h).json()["total"] == 1

    crear_stock(client, llaves, 1, prefijo="NUEVO")

    assert client.get(URL, headers=h).json()["total"] == 2


def test_condicion_urgente_expone_solo_sus_campos(client, llaves):
    crear_condicion(client, llaves, 1)

    item = client.get(URL, headers=headers(llaves, "notificaciones")).json()["items"][0]

    assert item["tipo"] == "CONDICION_URGENTE"
    assert {"codigoCondicion", "descripcion"} <= set(item)
    assert "productoId" not in item


# ---------- listado vacío (criterio 7) ----------


def test_listado_vacio_con_mensaje(client, llaves):
    r = client.get(URL, headers=headers(llaves, "inventario"))

    assert r.status_code == 200
    assert r.json() == {
        "items": [],
        "pagina": 1,
        "tamano": 20,
        "totalPaginas": 0,
        "total": 0,
        "mensaje": "No hay notificaciones registradas",
    }


# ---------- paginación (criterio 3) ----------


def test_paginacion_por_defecto_devuelve_20(client, llaves):
    crear_stock(client, llaves, 25)

    cuerpo = client.get(URL, headers=headers(llaves, "notificaciones")).json()

    assert len(cuerpo["items"]) == 20
    assert (cuerpo["pagina"], cuerpo["tamano"]) == (1, 20)
    assert (cuerpo["total"], cuerpo["totalPaginas"]) == (25, 2)


def test_paginas_sucesivas_no_repiten_ni_pierden_items(client, llaves):
    crear_stock(client, llaves, 5)
    h = headers(llaves, "notificaciones")

    paginas = [
        client.get(URL, params={"pagina": p, "tamano": 2}, headers=h).json() for p in (1, 2, 3)
    ]

    assert [len(p["items"]) for p in paginas] == [2, 2, 1]
    assert all(p["totalPaginas"] == 3 and p["total"] == 5 for p in paginas)
    ids = [i["id"] for p in paginas for i in p["items"]]
    assert len(ids) == len(set(ids)) == 5


def test_pagina_fuera_de_rango_devuelve_items_vacios(client, llaves):
    crear_stock(client, llaves, 3)

    r = client.get(
        URL, params={"pagina": 9, "tamano": 2}, headers=headers(llaves, "notificaciones")
    )

    assert r.status_code == 200
    assert r.json()["items"] == []
    assert r.json()["total"] == 3


# ---------- filtro por rol (criterios 1 y 6) ----------


def test_cada_rol_ve_solo_su_destino_y_admin_ve_todas(client, llaves):
    crear_stock(client, llaves, 3)
    crear_condicion(client, llaves, 2)

    def listar(rol):
        return client.get(URL, params={"tamano": 100}, headers=headers(llaves, rol)).json()

    admin = listar("notificaciones")
    inv, fab = listar("inventario"), listar("fabricacion")

    assert admin["total"] == 5
    assert all(i["destino"] == "inventario" for i in inv["items"])
    assert all(i["destino"] == "fabricacion" for i in fab["items"])
    assert inv["total"] + fab["total"] == admin["total"]
    assert {i["id"] for i in inv["items"]}.isdisjoint({i["id"] for i in fab["items"]})


# ---------- 401 (criterio 9) ----------


@pytest.mark.parametrize("hdrs", [{}, {"X-API-Key": "llave-invalida"}, {"X-API-Key": ""}])
def test_sin_llave_o_invalida_responde_401(client, llaves, hdrs):
    crear_stock(client, llaves, 1)

    r = client.get(URL, headers=hdrs)

    assert r.status_code == 401
    assert "Acceso denegado" in r.text
    assert "items" not in r.text


# ---------- 422 (criterio 8) ----------


@pytest.mark.parametrize(
    "params",
    [
        {"pagina": 0},
        {"pagina": -1},
        {"pagina": "abc"},
        {"pagina": 1.5},
        {"tamano": 0},
        {"tamano": 101},
        {"tamano": "abc"},
        {"tamano": 2.5},
        {"tipo": "DESCONOCIDO"},
        {"estado": "DESCONOCIDO"},
        {"desde": "2026-12-01"},
        {"hasta": "2026-12-01T00:00:00+01:00"},
        {"desde": "2026-12-02T00:00:00Z", "hasta": "2026-12-01T00:00:00Z"},
        {"productoId": "INS_001"},
        {"leida": "1"},
    ],
)
def test_parametros_invalidos_responden_422(client, llaves, params):
    r = client.get(URL, params=params, headers=headers(llaves, "notificaciones"))

    assert r.status_code == 422
    assert MSG_422 in r.text


@pytest.mark.parametrize("params", [{"pagina": 1}, {"tamano": 1}, {"tamano": 100}])
def test_limites_validos_responden_200(client, llaves, params):
    r = client.get(URL, params=params, headers=headers(llaves, "notificaciones"))
    assert r.status_code == 200


def test_filtros_combinados_con_rango_inclusivo(client, llaves):
    crear_stock(client, llaves, 2)
    credenciales = headers(llaves, "inventario")
    items = client.get(URL, headers=credenciales).json()["items"]
    objetivo = next(item for item in items if item["productoId"] == "INS-000")
    filtros = {
        "tipo": objetivo["tipo"],
        "estado": objetivo["estado"],
        "desde": objetivo["fechaRegistro"],
        "hasta": objetivo["fechaRegistro"],
        "productoId": "INS-000",
        "leida": "false",
        "tamano": 1,
    }

    respuesta = client.get(URL, params=filtros, headers=credenciales)
    assert respuesta.status_code == 200
    listado = respuesta.json()
    assert listado["items"] == [objetivo]
    assert listado["total"] == listado["totalPaginas"] == 1

    respuesta = client.get(URL, params={**filtros, "leida": "true"}, headers=credenciales)
    assert respuesta.status_code == 200
    assert respuesta.json()["items"] == []
    assert respuesta.json()["mensaje"] == "No hay notificaciones que cumplan el filtro"


@pytest.fixture
def notificaciones_para_filtros(client, llaves, postgres):
    crear_stock(client, llaves, 2)
    crear_condicion(client, llaves, 1)
    respuesta = client.get(URL, headers=headers(llaves, "notificaciones"))
    assert respuesta.status_code == 200
    ids = {
        item.get("productoId") or item["codigoCondicion"]: item["id"]
        for item in respuesta.json()["items"]
    }
    antigua = datetime(2026, 12, 1, 9, tzinfo=UTC)
    reciente = datetime(2026, 12, 1, 10, tzinfo=UTC)
    with postgres.begin() as conexion:
        conexion.execute(
            update(Notificacion)
            .where(Notificacion.id == UUID(ids["INS-000"]))
            .values(creada_at=antigua, publicada_at=antigua, entregada_at=None, leida_at=None)
        )
        conexion.execute(
            update(Notificacion)
            .where(Notificacion.id == UUID(ids["INS-001"]))
            .values(
                creada_at=reciente, publicada_at=reciente, entregada_at=reciente, leida_at=reciente
            )
        )
    return ids


@pytest.mark.parametrize(
    ("parametros", "rol", "coincidencias"),
    [
        ({"tipo": "STOCK_BAJO_INSUMO"}, "notificaciones", ["INS-001", "INS-000"]),
        ({"estado": "publicada"}, "inventario", ["INS-000"]),
        ({"desde": "2026-12-01T10:00:00Z"}, "inventario", ["INS-001"]),
        ({"hasta": "2026-12-01T09:00:00Z"}, "inventario", ["INS-000"]),
        ({"productoId": "INS-001"}, "inventario", ["INS-001"]),
        ({"leida": "true"}, "inventario", ["INS-001"]),
        ({"leida": "false"}, "inventario", ["INS-000"]),
    ],
)
def test_cada_filtro_por_separado(
    client, llaves, notificaciones_para_filtros, parametros, rol, coincidencias
):
    respuesta = client.get(URL, params=parametros, headers=headers(llaves, rol))

    assert respuesta.status_code == 200, respuesta.text
    listado = respuesta.json()
    assert [item["id"] for item in listado["items"]] == [
        notificaciones_para_filtros[clave] for clave in coincidencias
    ]
    assert listado["total"] == len(coincidencias)
    assert listado["totalPaginas"] == 1


def test_filtro_por_tipo_respeta_el_destino(client, llaves):
    crear_condicion(client, llaves, 1)
    parametros = {"tipo": "CONDICION_URGENTE"}
    autorizada = client.get(URL, params=parametros, headers=headers(llaves, "fabricacion"))
    assert autorizada.status_code == 200
    assert autorizada.json()["total"] == 1

    respuesta = client.get(URL, params=parametros, headers=headers(llaves, "inventario"))
    assert respuesta.status_code == 200, respuesta.text
    listado = respuesta.json()
    assert listado["items"] == []
    assert listado["total"] == listado["totalPaginas"] == 0
    assert listado["mensaje"] == "No hay notificaciones que cumplan el filtro"


# ---------- 500 (criterio 10) ----------


def test_falla_tecnica_responde_500_sin_datos_parciales(app, llaves):
    from fastapi.testclient import TestClient

    # raise_server_exceptions=False: el cliente recibe la respuesta 500 en vez de la excepción.
    cliente = TestClient(app, raise_server_exceptions=False)
    with patch(
        "app.domain.notificacion_service.ServicioNotificaciones.listar_estado",
        side_effect=RuntimeError("db caída"),
    ):
        r = cliente.get(URL, headers=headers(llaves, "notificaciones"))

    assert r.status_code == 500
    assert MSG_500 in r.text
    assert "items" not in r.text
    assert "db caída" not in r.text  # no se filtran detalles internos


# ---------- tiempo de respuesta (criterio 4) ----------


def test_100_notificaciones_responden_en_menos_de_2_segundos(client, llaves):
    crear_stock(client, llaves, 100)
    h = headers(llaves, "notificaciones")

    inicio = time.perf_counter()
    r = client.get(URL, params={"tamano": 100}, headers=h)
    duracion = time.perf_counter() - inicio

    assert r.status_code == 200
    assert len(r.json()["items"]) == 100
    assert duracion <= 2.0, f"tardó {duracion:.2f} s"

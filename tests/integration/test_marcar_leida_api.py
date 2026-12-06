from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.infrastructure.models import Notificacion
from app.infrastructure.repositories import NotificacionRepo
from tests.integration.test_listar_notificaciones_api import crear_stock, headers

MENSAJE_EXITO = {"mensaje": "Notificación marcada como leída"}


def ruta(id_notificacion):
    return f"/notificaciones/estado/{id_notificacion}/leida"


def fecha_lectura(postgres, id_notificacion):
    with postgres.connect() as conexion:
        return conexion.execute(
            select(Notificacion.leida_at).where(Notificacion.id == id_notificacion)
        ).scalar_one()


@pytest.fixture
def notificacion(client, llaves, postgres):
    crear_stock(client, llaves, 1)
    with postgres.connect() as conexion:
        return conexion.execute(select(Notificacion.id, Notificacion.equipo_destino_id)).one()


@pytest.fixture
def roles(client, llaves, notificacion):
    id_notificacion, _ = notificacion
    visibles = {}
    for rol in ("inventario", "fabricacion"):
        respuesta = client.get("/notificaciones/estado", headers=headers(llaves, rol))
        assert respuesta.status_code == 200
        visibles[rol] = any(
            UUID(item["id"]) == id_notificacion for item in respuesta.json()["items"]
        )
    assert sum(visibles.values()) == 1
    (dueno,) = (rol for rol, visible in visibles.items() if visible)
    (otro,) = (rol for rol, visible in visibles.items() if not visible)
    return dueno, otro


def test_dueno_marca_como_leida_y_conserva_la_fecha(client, llaves, postgres, notificacion, roles):
    id_notificacion, _ = notificacion
    dueno, _ = roles
    assert fecha_lectura(postgres, id_notificacion) is None

    primera = client.patch(ruta(id_notificacion), headers=headers(llaves, dueno))
    assert primera.status_code == 200
    assert primera.json() == MENSAJE_EXITO
    fecha = fecha_lectura(postgres, id_notificacion)
    assert fecha is not None
    assert fecha.utcoffset() == timedelta(0)

    repetida = client.patch(ruta(id_notificacion), headers=headers(llaves, dueno))
    assert repetida.status_code == 200
    assert repetida.json() == MENSAJE_EXITO
    assert fecha_lectura(postgres, id_notificacion) == fecha


def test_administracion_puede_marcar_notificacion(client, llaves, postgres, notificacion):
    id_notificacion, _ = notificacion
    respuesta = client.patch(ruta(id_notificacion), headers=headers(llaves, "notificaciones"))

    assert respuesta.status_code == 200
    assert respuesta.json() == MENSAJE_EXITO
    assert fecha_lectura(postgres, id_notificacion) is not None


def test_id_inexistente_responde_404(client, llaves):
    respuesta = client.patch(ruta(uuid4()), headers=headers(llaves, "notificaciones"))

    assert respuesta.status_code == 404
    assert respuesta.json() == {"mensaje": "Notificación no encontrada"}


def test_otro_equipo_recibe_404_sin_modificar(client, llaves, postgres, notificacion, roles):
    id_notificacion, _ = notificacion
    _, otro = roles
    respuesta = client.patch(ruta(id_notificacion), headers=headers(llaves, otro))

    assert respuesta.status_code == 404
    assert respuesta.json() == {"mensaje": "Notificación no encontrada"}
    assert fecha_lectura(postgres, id_notificacion) is None


def test_uuid_invalido_responde_422(client, llaves):
    respuesta = client.patch(ruta("id-invalido"), headers=headers(llaves, "notificaciones"))

    assert respuesta.status_code == 422
    assert respuesta.json()["mensaje"] == "Solicitud inválida: verifique los parámetros enviados"
    assert any(error["campo"] == "id" for error in respuesta.json()["errores"])


@pytest.mark.parametrize("cabeceras", [{}, {"X-API-Key": "invalida"}], ids=["ausente", "invalida"])
def test_llave_ausente_o_invalida_responde_401(client, postgres, notificacion, cabeceras):
    id_notificacion, _ = notificacion
    respuesta = client.patch(ruta(id_notificacion), headers=cabeceras)

    assert respuesta.status_code == 401
    assert respuesta.json() == {"mensaje": "Acceso denegado"}
    assert fecha_lectura(postgres, id_notificacion) is None


def test_falla_despues_del_update_revierte_el_cambio(
    app, llaves, postgres, notificacion, monkeypatch
):
    id_notificacion, _ = notificacion
    marcar_leida = NotificacionRepo.marcar_leida
    actualizaciones = []

    def actualizar_y_fallar(repo, id_, ahora):
        marcar_leida(repo, id_, ahora)
        actualizaciones.append(id_)
        raise RuntimeError("Fallo después del UPDATE")

    monkeypatch.setattr(NotificacionRepo, "marcar_leida", actualizar_y_fallar)
    cliente = TestClient(app, raise_server_exceptions=False)
    respuesta = cliente.patch(ruta(id_notificacion), headers=headers(llaves, "notificaciones"))

    assert actualizaciones == [id_notificacion]
    assert respuesta.status_code == 500
    assert respuesta.json() == {
        "mensaje": "No fue posible marcar la notificación, intente de nuevo"
    }
    assert fecha_lectura(postgres, id_notificacion) is None

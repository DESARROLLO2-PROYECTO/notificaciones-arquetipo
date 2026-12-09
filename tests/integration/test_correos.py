import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from unittest.mock import Mock
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api import deps
from app.infrastructure.brevo import EnviadorBrevo
from app.infrastructure.models import Destinatario, EnvioCorreo, Notificacion
from scripts import planificador

STOCK = "STOCK_BAJO_INSUMO"
CUERPO = {
    "tipo": STOCK,
    "productoId": "CORREO-001",
    "nombre": "Acero",
    "stockActual": 0,
    "stockMinimo": 10,
}


@pytest.fixture
def proveedor(monkeypatch):
    entregas = []
    estados = {}

    def responder(request):
        cuerpo = json.loads(request.content)
        entregas.append(cuerpo)
        destino = cuerpo["to"][0]["email"]
        estado = estados.get(destino, 201)
        return httpx.Response(estado, json={"messageId": "prueba"} if estado == 201 else {})

    def adaptador(ajustes):
        configuracion = ajustes.model_copy(
            update={
                "brevo_api_key": SecretStr("test"),
                "brevo_remitente_email": "alertas@example.com",
            }
        )
        return EnviadorBrevo(configuracion, httpx.MockTransport(responder))

    monkeypatch.setattr(deps, "EnviadorBrevo", adaptador)
    publicador = Mock()
    monkeypatch.setattr(deps, "obtener_publicador", lambda: publicador)
    return entregas, estados, publicador


def _destinatario(client, llaves, correo, tipo=STOCK):
    respuesta = client.post(
        "/notificaciones/destinatarios",
        headers={"X-API-Key": llaves["notificaciones"]},
        json={"correo": correo, "nombre": correo.split("@")[0], "tipos": [tipo]},
    )
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()["id"]


def _registrar(client, llaves):
    return client.post("/notificaciones", headers={"X-API-Key": llaves["inventario"]}, json=CUERPO)


def test_envia_el_correo_de_stock_con_las_cantidades_redondeadas(client, llaves, proveedor):
    solicitudes, _, _ = proveedor
    correo = "decimal@example.com"
    _destinatario(client, llaves, correo)
    inventario = {"X-API-Key": llaves["inventario"]}

    respuesta = client.post(
        "/notificaciones",
        headers=inventario,
        json={**CUERPO, "stockActual": 4.123456, "stockMinimo": 10.50001},
    )

    assert respuesta.status_code == 201, respuesta.text
    (solicitud,) = solicitudes
    assert solicitud["to"][0]["email"] == correo
    assert "Existencia actual: 4.1235" in solicitud["textContent"].splitlines()
    assert "Mínimo: 10.5" in solicitud["textContent"].splitlines()

    detalle = client.get(f"/notificaciones/estado/{respuesta.json()['id']}", headers=inventario)
    assert detalle.status_code == 200, detalle.text
    (envio,) = detalle.json()["correos"]
    assert envio["intentos"] == 1
    assert envio["fechaEnvio"] is not None


def test_patch_desactiva_y_reanuda_correos_sin_borrar_historial(
    client, llaves, postgres, proveedor
):
    entregas, _, _ = proveedor
    correo = "turno@example.com"
    id = _destinatario(client, llaves, correo)
    ruta = f"/notificaciones/destinatarios/{id}"
    admin = {"X-API-Key": llaves["notificaciones"]}

    def notificar(producto):
        respuesta = client.post(
            "/notificaciones",
            headers={"X-API-Key": llaves["inventario"]},
            json={**CUERPO, "productoId": producto},
        )
        assert respuesta.status_code == 201
        return UUID(respuesta.json()["id"])

    primera = notificar("PATCH-ANTES")
    assert client.patch(ruta, headers=admin, json={"activo": False}).status_code == 200
    segunda = notificar("PATCH-INACTIVO")
    assert [entrega["to"][0]["email"] for entrega in entregas] == [correo]
    assert _envios(postgres, segunda) == {}

    assert client.patch(ruta, headers=admin, json={"activo": True}).status_code == 200
    tercera = notificar("PATCH-REACTIVADO")

    assert [entrega["to"][0]["email"] for entrega in entregas] == [correo, correo]
    assert set(_envios(postgres, primera)) == {id}
    assert set(_envios(postgres, tercera)) == {id}


def _envios(postgres, id_notificacion):
    with Session(postgres) as session:
        filas = session.scalars(
            select(EnvioCorreo).where(EnvioCorreo.notificacion_id == id_notificacion)
        ).all()
        return {fila.destinatario_id: fila for fila in filas}


def _vencer_reintento(postgres, id_notificacion, destinatario_id):
    with postgres.begin() as conexion:
        conexion.execute(
            update(EnvioCorreo)
            .where(
                EnvioCorreo.notificacion_id == id_notificacion,
                EnvioCorreo.destinatario_id == destinatario_id,
            )
            .values(proximo_intento_at=datetime.now(UTC) - timedelta(seconds=1))
        )


def test_envio_inmediato_reintentos_y_fallo_independiente(
    client, llaves, postgres, proveedor, caplog
):
    solicitudes, estados, publicador = proveedor
    fallido = _destinatario(client, llaves, "rechazado@example.com")
    exitoso = _destinatario(client, llaves, "activo@example.com")
    recuperado = _destinatario(client, llaves, "recuperado@example.com")
    inactivo = _destinatario(client, llaves, "inactivo@example.com")
    _destinatario(client, llaves, "urgente@example.com", tipo="CONDICION_URGENTE")
    with postgres.begin() as conexion:
        conexion.execute(
            update(Destinatario).where(Destinatario.id == inactivo).values(activo=False)
        )
    estados.update({"rechazado@example.com": 400, "recuperado@example.com": 503})
    caplog.set_level(logging.INFO, logger="notificaciones")

    antes = datetime.now(UTC)
    respuesta = _registrar(client, llaves)
    despues = datetime.now(UTC)
    assert respuesta.status_code == 201, respuesta.text
    id_notificacion = UUID(respuesta.json()["id"])
    publicador.publicar.assert_called_once()
    with Session(postgres) as session:
        assert session.get(Notificacion, id_notificacion).publicada_at is not None
    assert _registrar(client, llaves).status_code == 200
    assert [solicitud["to"][0]["email"] for solicitud in solicitudes] == [
        "rechazado@example.com",
        "activo@example.com",
        "recuperado@example.com",
    ]

    filas = _envios(postgres, id_notificacion)
    assert set(filas) == {fallido, exitoso, recuperado}
    assert filas[exitoso].intentos == 1
    assert antes <= filas[exitoso].enviado_at <= despues
    assert filas[exitoso].enviado_at.utcoffset() == timedelta(0)
    assert filas[exitoso].proximo_intento_at is None
    assert f"Correo de la notificación {id_notificacion} enviado correctamente" in caplog.messages
    espera = timedelta(minutes=5)
    for destinatario_id in (fallido, recuperado):
        assert filas[destinatario_id].intentos == 1
        assert antes + espera <= filas[destinatario_id].proximo_intento_at <= despues + espera
    assert planificador.main(["--una-vez"]) == 0
    assert len(solicitudes) == 3

    for destinatario_id in (fallido, recuperado):
        _vencer_reintento(postgres, id_notificacion, destinatario_id)
    estados["recuperado@example.com"] = 201
    assert planificador.main(["--una-vez"]) == 0
    filas = _envios(postgres, id_notificacion)
    assert filas[recuperado].enviado_at is not None and filas[recuperado].intentos == 2
    assert filas[fallido].intentos == 2 and not filas[fallido].fallido

    _vencer_reintento(postgres, id_notificacion, fallido)
    assert planificador.main(["--una-vez"]) == 0
    assert planificador.main(["--una-vez"]) == 0
    filas = _envios(postgres, id_notificacion)
    assert filas[fallido].intentos == 3 and filas[fallido].fallido
    assert filas[fallido].enviado_at is None and filas[fallido].proximo_intento_at is None
    assert len(solicitudes) == 6
    claves_rechazadas = {
        envio["headers"]["IdempotencyKey"]
        for envio in solicitudes
        if envio["to"][0]["email"] == "rechazado@example.com"
    }
    assert len(claves_rechazadas) == 1
    assert (
        f"Correo de la notificación {id_notificacion} no enviado tras 3 intentos" in caplog.messages
    )


def test_sin_destinatarios_registra_y_publica(client, llaves, postgres, proveedor, caplog):
    solicitudes, _, publicador = proveedor
    caplog.set_level(logging.INFO, logger="notificaciones")

    respuesta = _registrar(client, llaves)

    assert respuesta.status_code == 201
    id_notificacion = UUID(respuesta.json()["id"])
    assert not _envios(postgres, id_notificacion) and not solicitudes
    publicador.publicar.assert_called_once()
    assert (
        f"Sin destinatarios registrados para el tipo {STOCK}, "
        f"no se envió la notificación {id_notificacion}"
    ) in caplog.messages


def test_reprocesar_y_ciclos_concurrentes_no_duplican_el_envio(client, llaves, postgres, proveedor):
    solicitudes, estados, _ = proveedor
    destinatario_id = _destinatario(client, llaves, "activo@example.com")
    estados["activo@example.com"] = 503
    respuesta = _registrar(client, llaves)
    assert respuesta.status_code == 201
    id_notificacion = UUID(respuesta.json()["id"])
    _vencer_reintento(postgres, id_notificacion, destinatario_id)

    inicio = Event()
    terminar = Event()

    def enviar(_):
        inicio.set()
        assert terminar.wait(10)

    adaptador = Mock()
    adaptador.enviar.side_effect = enviar
    servicio = deps.ServicioCorreo(deps._uow, adaptador)
    with ThreadPoolExecutor(max_workers=2) as pool:
        primer_ciclo = pool.submit(servicio.reintentar)
        try:
            assert inicio.wait(5)
            assert pool.submit(servicio.reintentar).result(timeout=5) == 0
        finally:
            terminar.set()
        assert primer_ciclo.result(timeout=5) == 1

    with deps._uow() as uow:
        registro = uow.notificaciones.obtener(id_notificacion)
        assert registro is not None
        cantidad = servicio.programar(uow, registro)
        uow.commit()
    servicio.enviar_nueva(registro, cantidad)
    adaptador.enviar.assert_called_once()
    assert len(solicitudes) == 1
    fila = _envios(postgres, id_notificacion)[destinatario_id]
    assert fila.intentos == 2 and fila.enviado_at is not None

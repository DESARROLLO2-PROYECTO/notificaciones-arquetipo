"""HU-NOT-06: Inventario reporta una acumulación de pedidos (una sola alerta activa del tipo)."""

from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api import deps
from app.domain.puertos import MensajeNotificacion
from app.infrastructure.brevo import EnviadorBrevo
from app.infrastructure.models import Alerta, EnvioCorreo, Notificacion
from app.infrastructure.repositories import AlertaRepo

TIPO = "ACUMULACION_PEDIDOS"
CUERPO = {"tipo": TIPO, "cantidadPedidos": 120, "umbral": 100}
INVALIDA = "Información de pedidos incompleta o inválida"


@pytest.fixture
def canales(monkeypatch):
    """Cola y proveedor de correo falsos: guardan lo que la API les entrega."""
    publicador = Mock()
    monkeypatch.setattr(deps, "obtener_publicador", lambda: publicador)
    correos: list[dict] = []

    def responder(request: httpx.Request) -> httpx.Response:
        correos.append(httpx.Response(200, content=request.content).json())
        return httpx.Response(201, json={"messageId": "prueba"})

    def enviador(ajustes):
        configuracion = ajustes.model_copy(
            update={
                "brevo_api_key": SecretStr("test"),
                "brevo_remitente_email": "alertas@example.com",
            }
        )
        return EnviadorBrevo(configuracion, httpx.MockTransport(responder))

    monkeypatch.setattr(deps, "EnviadorBrevo", enviador)
    return publicador, correos


def _post(client, llaves, cuerpo, rol="inventario"):
    return client.post("/notificaciones", headers={"X-API-Key": llaves[rol]}, json=cuerpo)


def _contar(postgres, modelo) -> int:
    with Session(postgres) as session:
        return session.scalar(select(func.count()).select_from(modelo))


# --- Criterios 1 y 2: registro, alerta activa y 201 ---------------------------------------


def test_registra_la_notificacion_y_deja_activa_la_alerta(client, llaves, postgres, canales):
    r = _post(client, llaves, CUERPO)

    assert r.status_code == 201
    id = UUID(r.json()["id"])
    assert r.json()["mensaje"] == "Notificación registrada correctamente"
    with Session(postgres) as session:
        n = session.get(Notificacion, id)
        assert n.tipo == TIPO
        assert n.payload["cantidadPedidos"] == 120 and n.payload["umbral"] == 100
        assert "mensaje" not in n.payload
        assert n.creada_at.utcoffset() == timedelta(0)
        alerta = session.scalars(select(Alerta).where(Alerta.notificacion_id == id)).one()
        assert alerta.clave == "-" and alerta.cerrada_at is None
        # Criterio 4: vence a los 60 minutos por defecto
        assert alerta.expira_at - alerta.creada_at == timedelta(minutes=60)


def test_evento_por_defecto_es_detectada(client, llaves, canales):
    assert "evento" not in CUERPO
    assert _post(client, llaves, CUERPO).status_code == 201


# --- Criterio 3: una sola alerta activa del tipo ------------------------------------------


def test_detectada_con_alerta_activa_responde_200_con_el_id_original(client, llaves, canales):
    creada = _post(client, llaves, CUERPO).json()

    r = _post(client, llaves, {**CUERPO, "cantidadPedidos": 300, "evento": "DETECTADA"})

    assert r.status_code == 200
    assert r.json() == {
        "id": creada["id"],
        "duplicada": True,
        "mensaje": "Ya existe una alerta activa de acumulación de pedidos",
    }


# --- Criterio 4: resolución por emisor o por expiración ------------------------------------


@pytest.mark.parametrize("evento", ["RESUELTA", "REPUESTO"])
def test_resolver_cierra_la_alerta_y_una_nueva_acumulacion_se_registra(
    client, llaves, canales, evento
):
    primera = _post(client, llaves, CUERPO).json()

    resuelta = _post(client, llaves, {**CUERPO, "evento": evento})
    nueva = _post(client, llaves, CUERPO)

    assert resuelta.status_code == 200
    assert resuelta.json() == {"mensaje": "Alerta resuelta correctamente"}
    assert nueva.status_code == 201
    assert nueva.json()["id"] != primera["id"]


def test_alerta_vencida_deja_registrar_una_nueva(client, llaves, postgres, canales):
    primera = _post(client, llaves, CUERPO).json()
    with postgres.begin() as conexion:
        conexion.execute(
            text("UPDATE alertas SET expira_at = now() - interval '1 second' WHERE tipo = :t"),
            {"t": TIPO},
        )

    nueva = _post(client, llaves, CUERPO)

    assert nueva.status_code == 201
    assert nueva.json()["id"] != primera["id"]
    with Session(postgres) as session:
        vieja = session.scalars(
            select(Alerta).where(Alerta.notificacion_id == UUID(primera["id"]))
        ).one()
        assert vieja.motivo_resolucion == "EXPIRACION"


# --- Criterio 5: validación ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("cambios", "campo"),
    [
        ({"cantidadPedidos": None}, "cantidadPedidos"),
        ({"umbral": None}, "umbral"),
        ({"cantidadPedidos": "120"}, "cantidadPedidos"),
        ({"cantidadPedidos": 12.5}, "cantidadPedidos"),
        ({"cantidadPedidos": 12.0}, "cantidadPedidos"),
        ({"cantidadPedidos": True}, "cantidadPedidos"),
        ({"umbral": -1}, "umbral"),
        ({"cantidadPedidos": 1_000_001}, "cantidadPedidos"),
        ({"productoId": "INS-1"}, "productoId"),
    ],
)
def test_datos_invalidos_422_sin_registrar(client, llaves, postgres, canales, cambios, campo):
    cuerpo = {**CUERPO, **cambios}
    for clave, valor in cambios.items():
        if valor is None:
            del cuerpo[clave]

    r = _post(client, llaves, cuerpo)

    assert r.status_code == 422
    assert r.json()["mensaje"] == INVALIDA
    assert [e["campo"] for e in r.json()["errores"]] == [campo]
    assert _contar(postgres, Notificacion) == 0
    assert _contar(postgres, Alerta) == 0


@pytest.mark.parametrize("valor", [0, 1_000_000])
def test_limites_validos(client, llaves, canales, valor):
    r = _post(client, llaves, {**CUERPO, "cantidadPedidos": valor, "umbral": valor})

    assert r.status_code == 201


def test_422_deja_la_clave_unica_en_el_log(client, llaves, canales, caplog):
    _post(client, llaves, {**CUERPO, "umbral": "alto"})

    assert any(
        "resultado=RECHAZADA tipo='ACUMULACION_PEDIDOS'" in m and "clave='-'" in m
        for m in caplog.messages
    )


# --- Criterio 6: no compara cantidadPedidos con umbral -------------------------------------


def test_cantidad_menor_que_el_umbral_tambien_se_registra(client, llaves, canales):
    r = _post(client, llaves, {**CUERPO, "cantidadPedidos": 5, "umbral": 100})

    assert r.status_code == 201


# --- Criterio 7: falla interna sin registros parciales -------------------------------------


def test_falla_interna_500_sin_registros_parciales(app, client, llaves, postgres, monkeypatch):
    def fallar(*_args, **_kwargs):
        raise RuntimeError("falla simulada")

    monkeypatch.setattr(AlertaRepo, "crear", fallar)
    with TestClient(app, raise_server_exceptions=False) as c:
        r = _post(c, llaves, CUERPO)

    assert r.status_code == 500
    assert r.json() == {"mensaje": "No fue posible registrar la notificación, intente de nuevo"}
    assert _contar(postgres, Notificacion) == 0
    assert _contar(postgres, Alerta) == 0


# --- Permisos -------------------------------------------------------------------------------


def test_solo_inventario_la_emite(client, llaves, postgres, canales):
    r = _post(client, llaves, CUERPO, rol="fabricacion")

    assert r.status_code == 403
    assert _contar(postgres, Notificacion) == 0


# --- Criterio 8: cola, correo, listado y detalle --------------------------------------------


def test_se_publica_se_envia_por_correo_y_se_puede_consultar(client, llaves, postgres, canales):
    publicador, correos = canales
    destinatario = client.post(
        "/notificaciones/destinatarios",
        headers={"X-API-Key": llaves["inventario"]},
        json={"correo": "despachos@example.com", "nombre": "Despachos", "tipos": [TIPO]},
    )
    assert destinatario.status_code == 201

    id = _post(client, llaves, CUERPO).json()["id"]

    publicador.publicar.assert_called_once_with(
        MensajeNotificacion(notificacion_id=UUID(id), tipo=TIPO, destino="inventario")
    )
    assert [c["to"][0]["email"] for c in correos] == ["despachos@example.com"]
    assert correos[0]["subject"] == "Acumulación de pedidos"
    assert "Cantidad de pedidos: 120" in correos[0]["textContent"]
    with Session(postgres) as session:
        envio = session.scalars(select(EnvioCorreo)).one()
        assert envio.enviado_at is not None

    cabecera = {"X-API-Key": llaves["inventario"]}
    listado = client.get("/notificaciones/estado", params={"tipo": TIPO}, headers=cabecera)
    assert listado.status_code == 200
    (item,) = listado.json()["items"]
    assert item["id"] == id and item["destino"] == "inventario"
    assert item["cantidadPedidos"] == 120 and item["umbral"] == 100
    assert "120" in item["mensaje"]

    detalle = client.get(f"/notificaciones/estado/{id}", headers=cabecera)
    assert detalle.status_code == 200
    assert detalle.json()["alerta"]["clave"] == "-"
    assert detalle.json()["correos"][0]["correo"] == "despachos@example.com"

    otro = {"X-API-Key": llaves["fabricacion"]}
    assert client.get(f"/notificaciones/estado/{id}", headers=otro).status_code == 404


# --- Migración --------------------------------------------------------------------------------


def test_migracion_0011_siembra_el_tipo_y_su_bajada_lo_quita(client, postgres):
    # `client` vacía las tablas: sin suscripciones ni notificaciones del tipo
    consulta = text(
        "SELECT t.campo_clave, t.ttl_alerta_min, e.nombre, d.nombre, t.activo, "
        "t.schema::text FROM tipos_notificacion t "
        "JOIN equipos e ON e.id = t.equipo_emisor_id "
        "JOIN equipos d ON d.id = t.equipo_destino_id WHERE t.codigo = :t"
    )

    def filas():
        with postgres.connect() as conexion:
            return [tuple(f) for f in conexion.execute(consulta, {"t": TIPO})]

    assert filas() == [
        (None, 60, "inventario", "inventario", True, '["cantidadPedidos", "umbral"]')
    ]
    config = Config("alembic.ini")
    with postgres.begin() as conexion:
        conexion.execute(text("DELETE FROM alertas WHERE tipo = :t"), {"t": TIPO})
        conexion.execute(text("DELETE FROM notificaciones WHERE tipo = :t"), {"t": TIPO})
    try:
        command.downgrade(config, "0010_envios_correo")
        assert filas() == []
    finally:
        command.upgrade(config, "head")
    assert len(filas()) == 1

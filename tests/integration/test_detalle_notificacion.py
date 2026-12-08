# tests/integration/test_detalle_notificacion.py
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.domain.notificacion_service import ServicioNotificaciones
from app.infrastructure import models as m  # AJUSTAR si los modelos viven en otro módulo
from app.infrastructure.db import transaccion

URL = "/notificaciones/estado"
MENSAJE_500 = "No fue posible consultar las notificaciones, intente de nuevo"
PAYLOAD = {"productoId": "INS-001", "nombre": "Acero", "stockActual": 4, "stockMinimo": 10}


def _headers(llave: str | None) -> dict[str, str]:
    return {} if llave is None else {"X-API-Key": llave}


@pytest.fixture
def notificacion(client) -> UUID:
    """STOCK_BAJO_INSUMO publicada, con una alerta activa. Devuelve su id."""
    ahora = datetime.now(UTC)
    with transaccion() as session:
        tipo = session.get(m.TipoNotificacion, "STOCK_BAJO_INSUMO")
        n = m.Notificacion(
            tipo=tipo.codigo,
            creada_at=ahora - timedelta(hours=1),
            intentos_publicacion=1,
            intentos_entrega=1,
            publicada_at=ahora - timedelta(minutes=50),
            proximo_intento_entrega_at=ahora + timedelta(minutes=5),
            equipo_emisor_id=tipo.equipo_emisor_id,
            equipo_destino_id=tipo.equipo_destino_id,
            payload=PAYLOAD,
        )
        session.add(n)
        session.flush()
        session.add(
            m.Alerta(
                tipo=tipo.codigo,
                clave="INS-001",
                notificacion_id=n.id,
                creada_at=n.creada_at,
                expira_at=ahora + timedelta(hours=23),
            )
        )
        return n.id


@pytest.fixture
def client_500(app, client):
    """Cliente que devuelve el 500 del handler en vez de relanzar la excepción.

    Depende de `client` para que la BD quede vaciada antes de sembrar datos.
    """
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


# --- Criterio 1: 200 con todos los campos --------------------------------------------------


def test_200_con_todos_los_campos(client, llaves, notificacion) -> None:
    r = client.get(f"{URL}/{notificacion}", headers=_headers(llaves["inventario"]))

    assert r.status_code == 200
    cuerpo = r.json()
    # campos del listado (HU-NOT-07)
    assert cuerpo["id"] == str(notificacion)
    assert cuerpo["tipo"] == "STOCK_BAJO_INSUMO"
    assert cuerpo["estado"] == "publicada"
    assert cuerpo["leida"] is False
    assert cuerpo["productoId"] == "INS-001"
    assert cuerpo["nombre"] == "Acero"
    assert cuerpo["stockActual"] == 4
    assert cuerpo["stockMinimo"] == 10
    assert {"destino", "mensaje", "fechaRegistro"} <= cuerpo.keys()
    # campos del detalle
    assert cuerpo["fechaPublicacion"] is not None
    assert cuerpo["intentosPublicacion"] == 1
    assert cuerpo["intentosEntrega"] == 1
    assert cuerpo["proximoIntentoEntrega"] is not None
    # vacíos: presentes como null, no omitidos
    assert "fechaEntrega" in cuerpo and cuerpo["fechaEntrega"] is None
    assert "fechaLectura" in cuerpo and cuerpo["fechaLectura"] is None
    assert cuerpo["correos"] == []  # sin destinatarios registrados
    assert cuerpo["alerta"]["clave"] == "INS-001"
    assert cuerpo["alerta"]["activa"] is True
    assert cuerpo["alerta"]["fechaExpiracion"] is not None
    assert cuerpo["alerta"]["fechaResolucion"] is None
    assert cuerpo["alerta"]["motivoResolucion"] is None
    # campos de otros tipos no aparecen
    assert "codigoCondicion" not in cuerpo
    assert "umbral" not in cuerpo


def test_200_admin_ve_cualquier_destino(client, llaves, notificacion) -> None:
    r = client.get(f"{URL}/{notificacion}", headers=_headers(llaves["notificaciones"]))

    assert r.status_code == 200
    assert r.json()["id"] == str(notificacion)


def test_alerta_resuelta_por_emisor(client, llaves, notificacion) -> None:
    with transaccion() as session:
        alerta = session.query(m.Alerta).filter_by(notificacion_id=notificacion).one()
        alerta.cerrada_at = datetime.now(UTC)
        alerta.motivo_resolucion = "EMISOR"

    cuerpo = client.get(f"{URL}/{notificacion}", headers=_headers(llaves["inventario"])).json()

    assert cuerpo["alerta"]["activa"] is False
    assert cuerpo["alerta"]["motivoResolucion"] == "EMISOR"
    assert cuerpo["alerta"]["fechaResolucion"] is not None


def test_alerta_vencida_sin_barrer_se_presenta_expirada(client, llaves, notificacion) -> None:
    with transaccion() as session:
        alerta = session.query(m.Alerta).filter_by(notificacion_id=notificacion).one()
        alerta.expira_at = datetime.now(UTC) - timedelta(minutes=5)

    cuerpo = client.get(f"{URL}/{notificacion}", headers=_headers(llaves["inventario"])).json()

    assert cuerpo["alerta"]["activa"] is False
    assert cuerpo["alerta"]["motivoResolucion"] == "EXPIRACION"


def test_notificacion_sin_alerta(client, llaves, notificacion) -> None:
    with transaccion() as session:
        session.query(m.Alerta).filter_by(notificacion_id=notificacion).delete()

    cuerpo = client.get(f"{URL}/{notificacion}", headers=_headers(llaves["inventario"])).json()

    assert cuerpo["alerta"] is None


def test_notificacion_entregada_y_leida(client, llaves, notificacion) -> None:
    ahora = datetime.now(UTC)
    with transaccion() as session:
        n = session.get(m.Notificacion, notificacion)
        n.entregada_at = ahora
        n.proximo_intento_entrega_at = None
        n.leida_at = ahora

    cuerpo = client.get(f"{URL}/{notificacion}", headers=_headers(llaves["inventario"])).json()

    assert cuerpo["estado"] == "entregada"
    assert cuerpo["leida"] is True
    assert cuerpo["fechaEntrega"] is not None
    assert cuerpo["fechaLectura"] is not None
    assert cuerpo["proximoIntentoEntrega"] is None


# --- Criterio 2: 422 -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "id_malo",
    [
        "no-es-un-uuid",
        "123",
        "0b6f1c7e5f4e4d629c1a3f6d0f2f9a11",  # 32 hex sin guiones: no son 36 caracteres
        "0b6f1c7e-5f4e-4d62-9c1a-3f6d0f2f9a1",  # 35 caracteres
    ],
)
def test_422_si_el_id_no_es_uuid(client, llaves, id_malo) -> None:
    r = client.get(f"{URL}/{id_malo}", headers=_headers(llaves["inventario"]))

    assert r.status_code == 422
    assert r.json()["mensaje"] == "Solicitud inválida: verifique los parámetros enviados"


# --- Criterios 3 y 4: 404 idénticos --------------------------------------------------------


def test_404_si_no_existe(client, llaves) -> None:
    r = client.get(f"{URL}/{uuid4()}", headers=_headers(llaves["inventario"]))

    assert r.status_code == 404, r.text
    assert r.json() == {"mensaje": "Notificación no encontrada"}


def test_404_de_otro_destino_es_igual_que_inexistente(client, llaves, notificacion) -> None:
    ajena = client.get(f"{URL}/{notificacion}", headers=_headers(llaves["fabricacion"]))
    inexistente = client.get(f"{URL}/{uuid4()}", headers=_headers(llaves["fabricacion"]))

    assert ajena.status_code == 404
    assert ajena.json() == {"mensaje": "Notificación no encontrada"}
    assert ajena.status_code == inexistente.status_code
    assert ajena.json() == inexistente.json()  # no revela que existe
    assert str(notificacion) not in ajena.text
    assert "STOCK_BAJO_INSUMO" not in ajena.text  # no devuelve información de la notificación


# --- Criterio 5: el GET no marca como leída ---------------------------------------------------


def test_get_no_marca_como_leida(client, llaves, notificacion) -> None:
    for _ in range(2):  # una segunda consulta tampoco la marca
        r = client.get(f"{URL}/{notificacion}", headers=_headers(llaves["inventario"]))
        assert r.status_code == 200
        assert r.json()["leida"] is False
        assert r.json()["fechaLectura"] is None

    with transaccion() as session:
        assert session.get(m.Notificacion, notificacion).leida_at is None


# --- Criterio 6: 401 y 500 -----------------------------------------------------------------


def test_401_sin_llave(client, notificacion) -> None:
    r = client.get(f"{URL}/{notificacion}")

    assert r.status_code == 401
    assert r.json()["mensaje"] == "Acceso denegado"


def test_401_con_llave_invalida(client, notificacion) -> None:
    r = client.get(f"{URL}/{notificacion}", headers=_headers("llave-que-no-existe"))

    assert r.status_code == 401
    assert r.json()["mensaje"] == "Acceso denegado"


def test_401_tiene_prioridad_sobre_422(client) -> None:
    r = client.get(f"{URL}/no-es-un-uuid")

    assert r.status_code == 401


def test_500_sin_informacion_parcial(client_500, llaves, notificacion, monkeypatch) -> None:
    def falla(*args, **kwargs):
        raise RuntimeError("falla técnica")

    monkeypatch.setattr(ServicioNotificaciones, "consultar_detalle", falla)

    r = client_500.get(f"{URL}/{notificacion}", headers=_headers(llaves["inventario"]))

    assert r.status_code == 500
    assert r.json() == {"mensaje": MENSAJE_500}
    assert "falla técnica" not in r.text
    assert str(notificacion) not in r.text


def test_500_si_el_payload_guardado_es_invalido(client_500, llaves, notificacion) -> None:
    with transaccion() as session:
        session.get(m.Notificacion, notificacion).payload = ["no", "es", "dict"]

    r = client_500.get(f"{URL}/{notificacion}", headers=_headers(llaves["inventario"]))

    assert r.status_code == 500
    assert r.json() == {"mensaje": MENSAJE_500}


def test_200_incluye_el_estado_del_correo_por_destinatario(client, llaves, notificacion) -> None:
    enviado_at = datetime.now(UTC) - timedelta(minutes=40)
    with transaccion() as session:
        destinatarios = [
            m.Destinatario(
                equipo_id=1,
                nombre=nombre,
                email=f"{nombre}@example.com",
                activo=True,
                creado_at=enviado_at,
            )
            for nombre in ("ana", "luis")
        ]
        session.add_all(destinatarios)
        session.flush()
        session.add_all(
            [
                m.EnvioCorreo(
                    notificacion_id=notificacion,
                    destinatario_id=destinatarios[0].id,
                    enviado_at=enviado_at,
                    intentos=1,
                    fallido=False,
                ),
                m.EnvioCorreo(
                    notificacion_id=notificacion,
                    destinatario_id=destinatarios[1].id,
                    intentos=3,
                    fallido=True,
                ),
            ]
        )

    r = client.get(f"{URL}/{notificacion}", headers=_headers(llaves["inventario"]))

    assert r.status_code == 200
    correos = r.json()["correos"]
    assert [c["correo"] for c in correos] == ["ana@example.com", "luis@example.com"]
    assert datetime.fromisoformat(correos[0]["fechaEnvio"]) == enviado_at
    assert correos[0]["intentos"] == 1 and correos[0]["fallido"] is False
    assert correos[1] == {
        "correo": "luis@example.com",
        "fechaEnvio": None,
        "intentos": 3,
        "fallido": True,
    }

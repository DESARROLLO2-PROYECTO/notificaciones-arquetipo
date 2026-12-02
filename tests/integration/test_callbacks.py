import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.api.aplicacion import construir_app
from app.api.deps import get_resolutor
from app.domain.api_key_service import ApiKeyService
from app.infrastructure.db import get_engine
from app.infrastructure.models import Callback, Equipo
from app.infrastructure.repositories import ApiKeyRepo

RUTA = "/notificaciones/callbacks"
INVENTARIO = "inventario"
FABRICACION = "fabricacion"
ADMINISTRACION = "notificaciones"
URL = "https://equipo.example.com/hook"
MENSAJE_URL = "La URL del callback no es válida: debe ser una dirección https pública"
SIN_CALLBACK = {"mensaje": "El equipo no tiene un callback registrado"}
DIRECCIONES = {"equipo.example.com": ["93.184.216.34"], "interno.example.com": ["10.0.0.5"]}


class Resolutor:
    """DNS de mentira: las pruebas no dependen de la red."""

    def resolver(self, nombre):
        if nombre not in DIRECCIONES:
            raise OSError("no resuelve")
        return DIRECCIONES[nombre]


@pytest.fixture
def llaves(postgres):
    with Session(postgres) as session, session.begin():
        servicio = ApiKeyService(ApiKeyRepo(session))
        llaves = {rol: servicio.generar(rol) for rol in (INVENTARIO, FABRICACION, ADMINISTRACION)}
    yield llaves
    with Session(postgres) as session, session.begin():
        for llave in llaves.values():
            ApiKeyRepo(session).desactivar(llave.id)


@pytest.fixture
def api(postgres, llaves):
    with postgres.begin() as conexion:
        conexion.execute(text("TRUNCATE callbacks RESTART IDENTITY"))
    app = construir_app()
    app.dependency_overrides[get_resolutor] = Resolutor
    client = TestClient(app, raise_server_exceptions=False)

    def llamar(metodo, cuerpo=None, llave=INVENTARIO, **parametros):
        headers = {"X-API-Key": llaves[llave].llave} if llave is not None else {}
        return client.request(metodo, RUTA, json=cuerpo, headers=headers, params=parametros)

    yield llamar
    client.close()


def filas(postgres):
    with Session(postgres) as session:
        return session.scalars(select(Callback).order_by(Callback.id)).all()


def test_el_primer_registro_responde_201_con_un_secreto_que_se_guarda_en_claro(api, postgres):
    respuesta = api("PUT", {"url": URL})

    assert respuesta.status_code == 201
    cuerpo = respuesta.json()
    assert set(cuerpo) == {"id", "url", "secreto", "mensaje"}
    assert cuerpo["url"] == URL
    assert cuerpo["mensaje"] == "Callback registrado correctamente"
    assert len(cuerpo["secreto"]) >= 32
    (registro,) = filas(postgres)
    assert registro.id == cuerpo["id"]
    assert registro.secreto == cuerpo["secreto"]  # HU-NOT-17 lo necesita para firmar
    assert registro.activo
    assert registro.url == URL
    assert registro.actualizado_at.utcoffset() == timedelta(0)
    with Session(postgres) as session:
        assert session.get(Equipo, registro.equipo_id).nombre == INVENTARIO


def test_actualizar_cambia_la_url_y_conserva_el_secreto_sin_mostrarlo(api, postgres):
    creado = api("PUT", {"url": URL}).json()
    antes = filas(postgres)[0]

    respuesta = api("PUT", {"url": "https://equipo.example.com/nuevo"})

    assert respuesta.status_code == 200
    assert respuesta.json() == {
        "id": creado["id"],
        "url": "https://equipo.example.com/nuevo",
        "mensaje": "Callback actualizado correctamente",
    }
    (despues,) = filas(postgres)
    assert despues.url == "https://equipo.example.com/nuevo"
    assert despues.secreto == creado["secreto"]
    assert despues.actualizado_at > antes.actualizado_at


def test_regenerar_el_secreto_devuelve_uno_nuevo_una_sola_vez_e_invalida_el_anterior(api, postgres):
    creado = api("PUT", {"url": URL}).json()

    respuesta = api("PUT", {"url": URL, "regenerarSecreto": True})

    assert respuesta.status_code == 200
    nuevo = respuesta.json()["secreto"]
    assert len(nuevo) >= 32 and nuevo != creado["secreto"]
    assert filas(postgres)[0].secreto == nuevo
    assert "secreto" not in api("PUT", {"url": URL}).json()  # la siguiente ya no lo muestra


def test_consultar_nunca_devuelve_el_secreto(api):
    secreto = api("PUT", {"url": URL}).json()["secreto"]

    respuesta = api("GET")

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert set(cuerpo) == {"url", "activo", "actualizadoAt"}
    assert cuerpo["url"] == URL and cuerpo["activo"] is True
    assert cuerpo["actualizadoAt"].endswith(("Z", "+00:00"))
    assert secreto not in respuesta.text


def test_consultar_sin_callback_responde_404(api):
    respuesta = api("GET")

    assert respuesta.status_code == 404
    assert respuesta.json() == SIN_CALLBACK


def test_desactivar_no_borra_y_reactivar_lo_deja_como_estaba(api, postgres):
    creado = api("PUT", {"url": URL}).json()

    desactivado = api("PATCH", {"activo": False})

    assert desactivado.status_code == 200
    assert desactivado.json() == {"mensaje": "Callback desactivado"}
    assert api("GET").json()["activo"] is False
    (registro,) = filas(postgres)
    assert not registro.activo and registro.secreto == creado["secreto"]

    reactivado = api("PATCH", {"activo": True})

    assert reactivado.json() == {"mensaje": "Callback activado"}
    assert api("GET").json()["activo"] is True


def test_actualizar_la_url_de_un_callback_desactivado_no_lo_reactiva(api):
    api("PUT", {"url": URL})
    api("PATCH", {"activo": False})

    api("PUT", {"url": "https://equipo.example.com/otra"})

    assert api("GET").json()["activo"] is False


def test_cambiar_el_estado_sin_callback_responde_404(api):
    respuesta = api("PATCH", {"activo": False})

    assert respuesta.status_code == 404
    assert respuesta.json() == SIN_CALLBACK


def test_cada_equipo_tiene_su_propio_callback(api, postgres):
    api("PUT", {"url": URL})
    api("PUT", {"url": "https://equipo.example.com/fabricacion"}, FABRICACION)

    assert api("GET").json()["url"] == URL
    assert api("GET", llave=FABRICACION).json()["url"] == "https://equipo.example.com/fabricacion"
    assert len(filas(postgres)) == 2


def test_un_servicio_no_puede_administrar_el_callback_de_otro_equipo(api, postgres):
    api("PUT", {"url": URL})

    # el campo rol no se acepta con una llave de servicio: se usa siempre el rol de la llave
    respuesta = api(
        "PUT", {"url": "https://equipo.example.com/propio", "rol": INVENTARIO}, FABRICACION
    )

    assert respuesta.status_code == 201
    assert api("GET").json()["url"] == URL
    assert api("GET", llave=FABRICACION).json()["url"].endswith("/propio")
    assert len(filas(postgres)) == 2


def test_administracion_indica_el_equipo_del_callback(api):
    creado = api("PUT", {"url": URL, "rol": FABRICACION}, ADMINISTRACION)

    assert creado.status_code == 201
    assert api("GET", llave=FABRICACION).json()["url"] == URL
    assert api("GET", llave=ADMINISTRACION, rol=FABRICACION).json()["url"] == URL
    assert api("GET", llave=ADMINISTRACION).status_code == 422  # sin rol no sabe de cuál equipo
    assert api("GET", llave=ADMINISTRACION, rol=INVENTARIO).status_code == 404
    assert api("PATCH", {"activo": False, "rol": FABRICACION}, ADMINISTRACION).status_code == 200
    assert api("GET", llave=FABRICACION).json()["activo"] is False


@pytest.mark.parametrize(
    "cuerpo", [{"url": URL}, {"url": URL, "rol": ADMINISTRACION}, {"url": URL, "rol": "otro"}]
)
def test_administracion_debe_indicar_inventario_o_fabricacion(api, postgres, cuerpo):
    respuesta = api("PUT", cuerpo, ADMINISTRACION)

    assert respuesta.status_code == 422
    assert respuesta.json()["mensaje"] == (
        "Debe indicar el rol (inventario o fabricacion) al que pertenece el callback"
    )
    assert respuesta.json()["errores"][0]["campo"] == "rol"
    assert filas(postgres) == []


@pytest.mark.parametrize(
    ("url", "motivo"),
    [
        ("http://equipo.example.com/hook", "https"),
        ("https://localhost/hook", "localhost"),
        ("https://127.0.0.1/hook", "pública"),
        ("https://192.168.1.5/hook", "pública"),
        ("https://[::1]/hook", "pública"),
        ("https://interno.example.com/hook", "pública"),
        ("https://no-existe.example.com/hook", "no resuelve"),
        ("https://usuario:clave@equipo.example.com/hook", "usuario"),
        ("equipo.example.com/hook", "https"),
        ("https://equipo.example.com/" + "p" * 2048, "2048"),
    ],
)
def test_rechaza_urls_que_no_son_https_publicas_sin_guardar(api, postgres, url, motivo):
    respuesta = api("PUT", {"url": url})

    assert respuesta.status_code == 422
    assert respuesta.json()["mensaje"] == MENSAJE_URL
    assert respuesta.json()["errores"][0]["campo"] == "url"
    assert motivo in respuesta.json()["errores"][0]["error"]
    assert filas(postgres) == []


@pytest.mark.parametrize(
    "cuerpo", [{}, {"url": ""}, {"url": None}, {"url": 5}, {"url": "p" * 2049}]
)
def test_una_url_ausente_vacia_o_demasiado_larga_responde_el_mismo_422(api, postgres, cuerpo):
    respuesta = api("PUT", cuerpo)

    assert respuesta.status_code == 422
    assert respuesta.json()["mensaje"] == MENSAJE_URL
    assert filas(postgres) == []


@pytest.mark.parametrize(
    "cuerpo",
    [{"url": URL, "regenerarSecreto": "si"}, {"url": URL, "campoExtra": 1}],
)
def test_otros_campos_invalidos_responden_422_con_el_mensaje_general(api, postgres, cuerpo):
    respuesta = api("PUT", cuerpo)

    assert respuesta.status_code == 422
    assert respuesta.json()["mensaje"] == "Los datos enviados no cumplen las reglas establecidas"
    assert filas(postgres) == []


@pytest.mark.parametrize("valor", [None, "false", 0, "si"])
def test_activo_debe_ser_booleano(api, valor):
    api("PUT", {"url": URL})

    respuesta = api("PATCH", {"activo": valor})

    assert respuesta.status_code == 422
    assert api("GET").json()["activo"] is True


@pytest.mark.parametrize("metodo", ["PUT", "GET", "PATCH"])
def test_rechaza_llaves_ausentes_invalidas_o_desactivadas(api, postgres, llaves, metodo):
    cuerpo = {"url": URL} if metodo == "PUT" else {"activo": False} if metodo == "PATCH" else None
    sin_llave = api(metodo, cuerpo, None)
    with Session(postgres) as session, session.begin():
        ApiKeyRepo(session).desactivar(llaves[INVENTARIO].id)
    desactivada = api(metodo, cuerpo)

    for respuesta in (sin_llave, desactivada):
        assert respuesta.status_code == 401
        assert respuesta.json() == {"mensaje": "Acceso denegado"}
    assert filas(postgres) == []


def test_falla_al_guardar_responde_500_sin_dejar_un_registro_parcial(api, postgres):
    def fallar(conn, cursor, statement, parameters, context, executemany):
        if "INSERT INTO callbacks" in statement:
            raise RuntimeError("falla de escritura simulada")

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", fallar)
    try:
        respuesta = api("PUT", {"url": URL})
    finally:
        event.remove(engine, "before_cursor_execute", fallar)

    assert respuesta.status_code == 500
    assert respuesta.json() == {"mensaje": "No fue posible procesar el callback, intente de nuevo"}
    assert filas(postgres) == []


def test_falla_al_actualizar_deja_el_callback_como_estaba(api, postgres):
    api("PUT", {"url": URL})
    antes = filas(postgres)[0]

    def fallar(conn, cursor, statement, parameters, context, executemany):
        if "UPDATE callbacks" in statement:
            raise RuntimeError("falla de escritura simulada")

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", fallar)
    try:
        respuesta = api("PUT", {"url": "https://equipo.example.com/otra", "regenerarSecreto": True})
    finally:
        event.remove(engine, "before_cursor_execute", fallar)

    assert respuesta.status_code == 500
    (despues,) = filas(postgres)
    assert (despues.url, despues.secreto, despues.actualizado_at) == (
        antes.url,
        antes.secreto,
        antes.actualizado_at,
    )


def test_solicitudes_simultaneas_dejan_un_solo_callback(api, postgres):
    barrera = Barrier(4)

    def registrar(i):
        barrera.wait(timeout=10)
        return api("PUT", {"url": f"https://equipo.example.com/{i}"})

    with ThreadPoolExecutor(max_workers=4) as pool:
        respuestas = list(pool.map(registrar, range(4)))

    assert sorted(r.status_code for r in respuestas) == [200, 200, 200, 201]
    assert len(filas(postgres)) == 1
    assert sum("secreto" in r.json() for r in respuestas) == 1  # solo la creación lo muestra


def test_el_secreto_nunca_queda_en_los_logs(api, caplog):
    caplog.set_level(logging.DEBUG)
    creado = api("PUT", {"url": URL}).json()
    regenerado = api("PUT", {"url": URL, "regenerarSecreto": True}).json()
    api("GET")
    api("PATCH", {"activo": False})

    for secreto in (creado["secreto"], regenerado["secreto"]):
        assert secreto not in caplog.text

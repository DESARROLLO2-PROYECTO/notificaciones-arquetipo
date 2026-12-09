from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text, update
from sqlalchemy.orm import Session

from app.api.aplicacion import construir_app
from app.domain.api_key_service import ApiKeyService
from app.domain.errores import CorreoDestinatarioActivo
from app.infrastructure.db import get_engine
from app.infrastructure.models import Destinatario, DestinatarioTipo, Equipo
from app.infrastructure.repositories import ApiKeyRepo, DestinatarioRepo

RUTA = "/notificaciones/destinatarios"
INVENTARIO = "inventario"
FABRICACION = "fabricacion"
ADMINISTRACION = "notificaciones"
STOCK = "STOCK_BAJO_INSUMO"
URGENTE = "CONDICION_URGENTE"
CUERPO = {"correo": "equipo@example.com", "nombre": "Operaciones", "tipos": [STOCK]}
VALIDACION = (
    "Los datos enviados no cumplen las reglas establecidas. "
    "Debe contener: correo, nombre y al menos un tipo de notificación"
)


@pytest.fixture
def llaves(postgres):
    with Session(postgres) as session, session.begin():
        repo = ApiKeyRepo(session)
        servicio = ApiKeyService(repo)
        llaves = {rol: servicio.generar(rol) for rol in (INVENTARIO, FABRICACION, ADMINISTRACION)}
    yield llaves
    with Session(postgres) as session, session.begin():
        for llave in llaves.values():
            ApiKeyRepo(session).desactivar(llave.id)


@pytest.fixture
def enviar(postgres, llaves):
    with postgres.begin() as conexion:
        conexion.execute(
            text("TRUNCATE envios_correo, destinatario_tipos, destinatarios RESTART IDENTITY")
        )
    client = TestClient(construir_app(), raise_server_exceptions=False)

    def registrar(cuerpo, rol=INVENTARIO):
        headers = {"X-API-Key": llaves[rol].llave} if rol is not None else {}
        return client.post(RUTA, json=cuerpo, headers=headers)

    yield registrar
    client.close()


def assert_sin_registros(postgres):
    with Session(postgres) as session:
        for tabla in (Destinatario, DestinatarioTipo):
            assert session.scalar(select(func.count()).select_from(tabla)) == 0


@pytest.mark.parametrize(
    ("rol", "tipos"),
    [(INVENTARIO, [STOCK, STOCK]), (ADMINISTRACION, [STOCK, URGENTE])],
)
def test_registra_destinatario_activo_con_propietario_fecha_y_tipos(enviar, postgres, rol, tipos):
    respuesta = enviar({**CUERPO, "tipos": tipos}, rol)

    assert respuesta.status_code == 201
    id = respuesta.json()["id"]
    assert isinstance(id, int)
    assert respuesta.json() == {"id": id, "mensaje": "Destinatario registrado correctamente"}
    with Session(postgres) as session:
        registro = session.get(Destinatario, id)
        assert registro is not None
        assert registro.email == CUERPO["correo"]
        assert registro.nombre == CUERPO["nombre"]
        assert registro.activo
        assert registro.creado_at.utcoffset() == timedelta(0)
        assert session.get(Equipo, registro.equipo_id).nombre == rol
        assert set(
            session.scalars(
                select(DestinatarioTipo.tipo_codigo).where(DestinatarioTipo.destinatario_id == id)
            )
        ) == set(tipos)


def test_rechaza_tipos_de_otro_equipo_sin_guardar_ninguno(enviar, postgres):
    respuesta = enviar({**CUERPO, "tipos": [URGENTE, STOCK]}, FABRICACION)

    assert respuesta.status_code == 403
    assert respuesta.json() == {"mensaje": "Acceso denegado"}
    assert_sin_registros(postgres)


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("correo", None),
        ("correo", "no-es-correo"),
        ("correo", "correo@" + "a" * 244 + ".com"),
        ("nombre", None),
        ("nombre", ""),
        ("nombre", " \t "),
        ("nombre", "N" * 121),
        ("tipos", None),
        ("tipos", []),
        ("tipos", ["FUERA_DEL_CATALOGO"]),
    ],
)
def test_rechaza_datos_invalidos_sin_guardar(enviar, postgres, campo, valor):
    cuerpo = CUERPO.copy()
    if valor is None:
        cuerpo.pop(campo)
    else:
        cuerpo[campo] = valor

    respuesta = enviar(cuerpo)

    assert respuesta.status_code == 422
    assert respuesta.json()["mensaje"] == VALIDACION
    assert campo in {error["campo"] for error in respuesta.json()["errores"]}
    assert_sin_registros(postgres)


def test_rechaza_llaves_ausentes_invalidas_o_desactivadas(enviar, postgres, llaves):
    sin_llave = enviar(CUERPO, None)
    client = TestClient(construir_app(), raise_server_exceptions=False)
    with client:
        invalida = client.post(RUTA, json=CUERPO, headers={"X-API-Key": "llave-invalida"})
    with Session(postgres) as session, session.begin():
        ApiKeyRepo(session).desactivar(llaves[INVENTARIO].id)
    desactivada = enviar(CUERPO)

    for respuesta in (sin_llave, invalida, desactivada):
        assert respuesta.status_code == 401
        assert respuesta.json() == {"mensaje": "Acceso denegado"}
    assert_sin_registros(postgres)


def test_correo_activo_es_unico_entre_equipos_y_admite_alta_si_quedo_inactivo(enviar, postgres):
    original = enviar(CUERPO)
    duplicado = enviar({**CUERPO, "correo": "EQUIPO@EXAMPLE.COM", "tipos": [URGENTE]}, FABRICACION)

    assert original.status_code == 201
    assert duplicado.status_code == 409
    id = original.json()["id"]
    assert duplicado.json() == {"id": id, "mensaje": "El destinatario ya está registrado"}
    with Session(postgres) as session, session.begin():
        session.execute(update(Destinatario).where(Destinatario.id == id).values(activo=False))

    nuevo = enviar(CUERPO)

    assert nuevo.status_code == 201
    assert nuevo.json()["id"] != id
    with Session(postgres) as session:
        assert session.scalars(select(Destinatario.activo).order_by(Destinatario.id)).all() == [
            False,
            True,
        ]


def test_solicitudes_simultaneas_devuelven_el_id_de_un_solo_registro(enviar, postgres):
    barrera = Barrier(4)

    def registrar(_):
        barrera.wait(timeout=10)
        return enviar(CUERPO)

    with ThreadPoolExecutor(max_workers=4) as pool:
        respuestas = list(pool.map(registrar, range(4)))

    assert sorted(r.status_code for r in respuestas) == [201, 409, 409, 409]
    with Session(postgres) as session:
        id = session.scalars(select(Destinatario.id)).one()
        assert session.scalars(select(DestinatarioTipo.destinatario_id)).one() == id
    assert {r.json()["id"] for r in respuestas} == {id}


def test_falla_al_guardar_tipos_revierte_destinatario_y_responde_500(enviar, postgres):
    def fallar_en_asociaciones(conn, cursor, statement, parameters, context, executemany):
        if "INSERT INTO destinatario_tipos" in statement:
            raise RuntimeError("falla de escritura simulada")

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", fallar_en_asociaciones)
    try:
        respuesta = enviar(CUERPO)
    finally:
        event.remove(engine, "before_cursor_execute", fallar_en_asociaciones)

    assert respuesta.status_code == 500
    assert respuesta.json() == {
        "mensaje": "No fue posible registrar el destinatario, intente de nuevo"
    }
    assert_sin_registros(postgres)


def test_actualizacion_parcial_del_repositorio_y_conflicto_de_reactivacion(enviar, postgres):
    id = enviar(CUERPO).json()["id"]
    with Session(postgres) as session, session.begin():
        repo = DestinatarioRepo(session)
        registro = session.get(Destinatario, id)
        assert registro is not None
        assert repo.obtener_equipo_id(id) == registro.equipo_id
        assert repo.obtener_equipo_id(-1) is None
        repo.actualizar(id, activo=False)
        assert registro.nombre == CUERPO["nombre"]
        assert not registro.activo

    assert enviar(CUERPO).status_code == 201
    with Session(postgres) as session, session.begin():
        repo = DestinatarioRepo(session)
        repo.actualizar(id, nombre="Editado", tipos=("ACUMULACION_PEDIDOS",))
        with pytest.raises(CorreoDestinatarioActivo):
            repo.actualizar(id, nombre="Revertido", tipos=(STOCK,), activo=True)

        registro = session.get(Destinatario, id)
        assert registro is not None
        assert registro.nombre == "Editado"
        assert not registro.activo
        assert session.scalars(
            select(DestinatarioTipo.tipo_codigo).where(DestinatarioTipo.destinatario_id == id)
        ).all() == ["ACUMULACION_PEDIDOS"]

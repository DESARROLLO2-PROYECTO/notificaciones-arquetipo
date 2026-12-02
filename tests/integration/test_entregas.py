"""HU-NOT-17: el servicio de entrega con PostgreSQL real y un destino simulado."""

from datetime import UTC, datetime, timedelta
from threading import Event, Thread
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.domain.entrega_service import ResultadoEntrega, ServicioEntregas
from app.domain.errores import ErrorEntrega
from app.domain.notificacion_service import ServicioNotificaciones
from app.domain.puertos import Notificacion
from app.infrastructure.models import Equipo
from app.infrastructure.models import Notificacion as NotificacionFila
from app.infrastructure.repositories import (
    CallbackRepo,
    EquipoRepo,
    NotificacionRepo,
    SqlAlchemyUnitOfWork,
)

AHORA = datetime(2026, 12, 2, 15, 0, 0, tzinfo=UTC)
URL = "https://inventario.example.com/hook"
DATOS = {"productoId": "INS-001", "nombre": "Acero 304", "stockActual": 4, "stockMinimo": 10}


class Resolutor:
    def resolver(self, nombre):
        return ["93.184.216.34"]


class Destino:
    """Destino simulado: responde lo que se le diga y recuerda lo que recibió."""

    def __init__(self, respuesta=200):
        self.respuesta = respuesta
        self.recibidos = []

    def enviar(self, url, cuerpo, cabeceras, timeout_s):
        self.recibidos.append((url, cuerpo, cabeceras))
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        return self.respuesta


@pytest.fixture
def base(postgres):
    with postgres.begin() as conexion:
        conexion.execute(
            text("TRUNCATE alertas, notificaciones, callbacks RESTART IDENTITY CASCADE")
        )
    return postgres


def equipo_id(session, nombre):
    return session.scalar(select(Equipo.id).where(Equipo.nombre == nombre))


def preparar(postgres, *, callback=True, activo=True, **cambios):
    with Session(postgres) as session, session.begin():
        inventario = equipo_id(session, "inventario")
        n = NotificacionRepo(session).crear(
            Notificacion(
                tipo="STOCK_BAJO_INSUMO",
                equipo_emisor_id=inventario,
                equipo_destino_id=inventario,
                payload=DATOS,
                **{"publicada_at": AHORA, **cambios},
            )
        )
        if callback:
            repo = CallbackRepo(session)
            repo.crear(inventario, URL, "s" * 40, AHORA)
            if not activo:
                repo.actualizar(inventario, AHORA, activo=False)
    return n.id


def entregar(postgres, id, destino):
    """Una entrega, como la hace el worker: una transacción por notificación."""
    with Session(postgres) as session, session.begin():
        servicio = ServicioEntregas(
            NotificacionRepo(session),
            EquipoRepo(session),
            CallbackRepo(session),
            Resolutor(),
            destino,
            ahora=lambda: AHORA,
        )
        return servicio.entregar(id)


def fila(postgres, id):
    with Session(postgres) as session:
        return session.get(NotificacionFila, id)


def test_2xx_guarda_la_fecha_de_entrega_y_limpia_el_proximo_intento(base):
    id = preparar(base, proximo_intento_entrega_at=AHORA, ultimo_error_entrega="antes falló")
    destino = Destino(200)

    assert entregar(base, id, destino) == ResultadoEntrega.ENTREGADA

    f = fila(base, id)
    assert f.entregada_at == AHORA
    assert f.proximo_intento_entrega_at is None and f.ultimo_error_entrega is None
    assert f.intentos_entrega == 0
    assert len(destino.recibidos) == 1


@pytest.mark.parametrize("respuesta", [500, 404, ErrorEntrega("el destino no respondió a tiempo")])
def test_un_fallo_suma_un_intento_guarda_el_motivo_y_agenda_a_5_minutos(base, respuesta):
    id = preparar(base)

    assert entregar(base, id, Destino(respuesta)) == ResultadoEntrega.REINTENTARA

    f = fila(base, id)
    assert f.entregada_at is None and f.intentos_entrega == 1
    assert f.proximo_intento_entrega_at == AHORA + timedelta(minutes=5)
    assert f.ultimo_error_entrega == (
        respuesta.mensaje
        if isinstance(respuesta, Exception)
        else f"el destino respondió {respuesta}"
    )


def test_tres_fallos_dejan_entrega_fallida_y_no_se_vuelve_a_enviar(base):
    id = preparar(base)
    destino = Destino(503)

    resultados = [entregar(base, id, destino) for _ in range(3)]
    cuarto = entregar(base, id, destino)

    assert resultados == [
        ResultadoEntrega.REINTENTARA,
        ResultadoEntrega.REINTENTARA,
        ResultadoEntrega.ENTREGA_FALLIDA,
    ]
    assert cuarto == ResultadoEntrega.ENTREGA_FALLIDA
    f = fila(base, id)
    assert f.intentos_entrega == 3 and f.entregada_at is None
    assert f.proximo_intento_entrega_at is None
    assert len(destino.recibidos) == 3  # el cuarto no llamó al destino


def test_una_entregada_no_se_reenvia(base):
    id = preparar(base)
    destino = Destino(200)

    primero = entregar(base, id, destino)
    segundo = entregar(base, id, destino)

    assert (primero, segundo) == (ResultadoEntrega.ENTREGADA, ResultadoEntrega.YA_ENTREGADA)
    assert len(destino.recibidos) == 1


@pytest.mark.parametrize("config", [{"callback": False}, {"activo": False}])
def test_sin_callback_o_desactivado_queda_pendiente_sin_contar_intentos(base, config):
    id = preparar(base, **config)
    destino = Destino(200)

    assert entregar(base, id, destino) == ResultadoEntrega.SIN_CALLBACK

    f = fila(base, id)
    assert f.intentos_entrega == 0 and f.entregada_at is None
    assert destino.recibidos == []


def test_al_reactivar_el_callback_la_notificacion_pendiente_se_entrega(base):
    id = preparar(base, activo=False)
    destino = Destino(200)
    entregar(base, id, destino)
    with Session(base) as session, session.begin():
        equipo = equipo_id(session, "inventario")
        CallbackRepo(session).actualizar(equipo, AHORA, activo=True)

    assert entregar(base, id, destino) == ResultadoEntrega.ENTREGADA


def test_una_notificacion_inexistente_se_ignora(base):
    assert entregar(base, uuid4(), Destino()) == ResultadoEntrega.NO_ENCONTRADA


def test_el_cuerpo_y_la_firma_llegan_completos(base):
    id = preparar(base)
    destino = Destino(200)

    entregar(base, id, destino)

    url, cuerpo, cabeceras = destino.recibidos[0]
    assert url == URL and str(id).encode() in cuerpo
    assert cabeceras["X-Notification-Id"] == str(id)
    assert len(cabeceras["X-Signature"]) == 64


def test_dos_workers_a_la_vez_envian_la_notificacion_una_sola_vez(base):
    """La fila queda bloqueada mientras el primero habla con el destino."""
    id = preparar(base)
    dentro, soltar = Event(), Event()
    llamadas = []

    class DestinoLento:
        def enviar(self, url, cuerpo, cabeceras, timeout_s):
            llamadas.append(1)
            dentro.set()
            soltar.wait(timeout=10)
            return 200

    resultados = []
    primero = Thread(target=lambda: resultados.append(entregar(base, id, DestinoLento())))
    primero.start()
    assert dentro.wait(timeout=10)
    segundo = Thread(target=lambda: resultados.append(entregar(base, id, DestinoLento())))
    segundo.start()
    segundo.join(timeout=0.5)
    assert segundo.is_alive()  # espera el bloqueo del primero
    soltar.set()
    primero.join(timeout=10)
    segundo.join(timeout=10)

    assert sorted(resultados) == [ResultadoEntrega.ENTREGADA, ResultadoEntrega.YA_ENTREGADA]
    assert len(llamadas) == 1


def ids_tomados(postgres, ahora=AHORA):
    with Session(postgres) as session, session.begin():
        repo = NotificacionRepo(session)
        tomadas = []
        while (id := repo.tomar_pendiente_entrega(ahora, tomadas)) is not None:
            tomadas.append(id)
        return tomadas


def test_toma_las_pendientes_vencidas_por_orden_de_registro(base):
    nueva = preparar(base, proximo_intento_entrega_at=AHORA, creada_at=AHORA - timedelta(minutes=1))
    vieja = preparar(base, proximo_intento_entrega_at=AHORA, creada_at=AHORA - timedelta(hours=1))

    assert ids_tomados(base) == [vieja, nueva]


def test_no_toma_entregadas_agotadas_sin_vencer_ni_sin_publicar(base):
    vencida = preparar(base, proximo_intento_entrega_at=AHORA)
    preparar(base, proximo_intento_entrega_at=AHORA, entregada_at=AHORA)
    preparar(base, proximo_intento_entrega_at=AHORA, intentos_entrega=3)
    preparar(base, proximo_intento_entrega_at=AHORA + timedelta(seconds=1))
    preparar(base, proximo_intento_entrega_at=AHORA, publicada_at=None)

    assert ids_tomados(base) == [vencida]


@pytest.mark.parametrize("config", [{"callback": False}, {"activo": False}])
def test_no_toma_las_de_un_destino_sin_callback_activo(base, config):
    preparar(base, proximo_intento_entrega_at=AHORA, **config)

    assert ids_tomados(base) == []


def test_la_fila_tomada_por_otra_transaccion_se_salta(base):
    primera = preparar(base, proximo_intento_entrega_at=AHORA, creada_at=AHORA - timedelta(hours=1))
    segunda = preparar(base, proximo_intento_entrega_at=AHORA, creada_at=AHORA)

    with Session(base) as a, a.begin(), Session(base) as b, b.begin():
        assert NotificacionRepo(a).tomar_pendiente_entrega(AHORA) == primera
        assert NotificacionRepo(b).tomar_pendiente_entrega(AHORA) == segunda
        assert NotificacionRepo(b).tomar_pendiente_entrega(AHORA, [segunda]) is None


@pytest.fixture
def destino(monkeypatch):
    from app.infrastructure import entregas

    falso = Destino(200)
    monkeypatch.setattr(entregas, "ClienteWebhookHttpx", lambda: falso)
    monkeypatch.setattr(entregas, "ResolutorDnsSistema", Resolutor)
    return falso


def vencida():
    return {"proximo_intento_entrega_at": datetime.now(UTC) - timedelta(minutes=1)}


def test_el_ciclo_entrega_las_pendientes_y_cuenta_las_entregadas(base, destino):
    from app.infrastructure.entregas import reintentar_entregas

    ids = [preparar(base, **vencida()) for _ in range(3)]

    assert reintentar_entregas() == 3

    assert all(fila(base, id).entregada_at is not None for id in ids)
    assert len(destino.recibidos) == 3
    assert reintentar_entregas() == 0  # ya no queda nada pendiente


def test_el_ciclo_con_destino_caido_suma_un_intento_y_no_repite_en_la_misma_pasada(base, destino):
    from app.infrastructure.entregas import reintentar_entregas

    destino.respuesta = 503
    id = preparar(base, **vencida())

    assert reintentar_entregas() == 0

    f = fila(base, id)
    assert f.intentos_entrega == 1 and f.entregada_at is None
    assert f.proximo_intento_entrega_at > datetime.now(UTC)
    assert len(destino.recibidos) == 1


def test_el_ciclo_sin_callback_la_deja_pendiente_sin_bloquear_a_las_demas(base, destino):
    from app.infrastructure.entregas import reintentar_entregas

    sin_callback = preparar(base, callback=False, **vencida())

    assert reintentar_entregas() == 0  # termina aunque la fila siga vencida
    assert fila(base, sin_callback).intentos_entrega == 0

    with Session(base) as session, session.begin():
        CallbackRepo(session).crear(equipo_id(session, "inventario"), URL, "s" * 40, AHORA)

    assert reintentar_entregas() == 1
    assert fila(base, sin_callback).entregada_at is not None


def test_entregar_de_la_infraestructura_usa_su_propia_transaccion(base, destino):
    from app.infrastructure.entregas import entregar as entregar_en_su_transaccion

    id = preparar(base)

    assert entregar_en_su_transaccion(id) == ResultadoEntrega.ENTREGADA
    assert fila(base, id).entregada_at is not None


def test_el_ciclo_sigue_con_las_demas_si_una_falla_de_forma_inesperada(base, destino, monkeypatch):
    from app.infrastructure.entregas import reintentar_entregas

    primera, segunda = (preparar(base, **vencida()) for _ in range(2))
    enviar = destino.enviar

    def falla_la_primera(url, cuerpo, cabeceras, timeout_s):
        if str(primera).encode() in cuerpo:
            raise RuntimeError("fallo inesperado")
        return enviar(url, cuerpo, cabeceras, timeout_s)

    monkeypatch.setattr(destino, "enviar", falla_la_primera)

    assert reintentar_entregas() == 1
    assert fila(base, primera).intentos_entrega == 0
    assert fila(base, segunda).entregada_at is not None


def test_el_registro_no_espera_la_entrega_aunque_el_worker_se_adelante(base):
    """Criterio 8: el worker recibe el mensaje antes de que la API confirme la publicación."""
    with Session(base) as session, session.begin():
        inventario = equipo_id(session, "inventario")
        CallbackRepo(session).crear(inventario, URL, "s" * 40, AHORA)
    responder = Event()

    class DestinoLento(Destino):
        def enviar(self, url, cuerpo, cabeceras, timeout_s):
            responder.wait(5)
            return super().enviar(url, cuerpo, cabeceras, timeout_s)

    destino = DestinoLento()
    hilos = []

    class PublicadorConWorkerRapido:
        def publicar(self, mensaje):
            hilos.append(Thread(target=entregar, args=(base, mensaje.notificacion_id, destino)))
            hilos[0].start()
            hilos[0].join(0.5)  # le da tiempo de buscar la fila antes del commit

    servicio = ServicioNotificaciones(
        lambda: SqlAlchemyUnitOfWork(lambda: Session(base)), PublicadorConWorkerRapido()
    )
    antes = datetime.now(UTC)

    resultado = servicio.registrar_notificacion(
        tipo_codigo="STOCK_BAJO_INSUMO",
        evento="DETECTADA",
        datos={"tipo": "STOCK_BAJO_INSUMO", "evento": "DETECTADA", **DATOS},
        equipo_emisor_id=inventario,
    )
    tardo = datetime.now(UTC) - antes
    responder.set()
    hilos[0].join(10)

    assert tardo < timedelta(seconds=3)
    assert len(destino.recibidos) == 1
    assert fila(base, resultado.notificacion_id).entregada_at is not None

# tests/unit/test_consultar_detalle.py
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.domain import puertos
from app.domain.errores import NotificacionNoEncontrada
from app.domain.notificacion_service import (
    ServicioNotificaciones,
    _a_alerta_detalle,
    _utc,
)
from app.domain.puertos import ResolucionAlerta

AHORA = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
PAYLOAD = {"productoId": "P-1", "nombre": "Harina", "stockActual": 2, "stockMinimo": 10}


class FakeNotificaciones:
    def __init__(self, visibles: dict[UUID, puertos.Notificacion]) -> None:
        self._visibles = visibles
        self.llamadas: list[tuple[UUID, int | None]] = []

    def obtener_visible(self, id: UUID, equipo_destino_id: int | None):
        self.llamadas.append((id, equipo_destino_id))
        n = self._visibles.get(id)
        if n is None:
            return None
        if equipo_destino_id is not None and n.equipo_destino_id != equipo_destino_id:
            return None  # mismo comportamiento que el repo real
        return n


class FakeAlertas:
    def __init__(self, alerta: puertos.Alerta | None = None) -> None:
        self._alerta = alerta
        self.consultas: list[UUID] = []

    def obtener_por_notificacion(self, notificacion_id: UUID):
        self.consultas.append(notificacion_id)
        return self._alerta


class FakeEquipos:
    def __init__(self, nombres: dict[int, str]) -> None:
        self._nombres = nombres

    def obtener(self, id: int):
        nombre = self._nombres.get(id)
        return None if nombre is None else SimpleNamespace(nombre=nombre)


class FakeEnvios:
    def __init__(self, correos: list[puertos.EstadoCorreo]) -> None:
        self._correos = correos

    def listar_por_notificacion(self, notificacion_id: UUID) -> list[puertos.EstadoCorreo]:
        return self._correos


class FakeUow:
    def __init__(self, notificaciones, alertas, equipos, correos=()) -> None:
        self.notificaciones = notificaciones
        self.alertas = alertas
        self.equipos = equipos
        self.envios_correo = FakeEnvios(list(correos))
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def commit(self) -> None:
        self.commits += 1


def _notificacion(**cambios) -> puertos.Notificacion:
    base = puertos.Notificacion(
        id=uuid4(),
        tipo="STOCK_BAJO_PRODUCTO",
        creada_at=AHORA - timedelta(hours=1),
        equipo_emisor_id=1,
        equipo_destino_id=2,
        payload=PAYLOAD,
    )
    return replace(base, **cambios)


def _servicio(
    notificacion: puertos.Notificacion | None = None,
    alerta: puertos.Alerta | None = None,
    equipos: dict[int, str] | None = None,
    correos: tuple[puertos.EstadoCorreo, ...] = (),
) -> tuple[ServicioNotificaciones, FakeUow]:
    visibles = {} if notificacion is None else {notificacion.id: notificacion}
    uow = FakeUow(
        FakeNotificaciones(visibles),
        FakeAlertas(alerta),
        FakeEquipos({2: "Inventario"} if equipos is None else equipos),
        correos,
    )
    servicio = ServicioNotificaciones(lambda: uow, publicador=None)  # type: ignore[arg-type]
    return servicio, uow


def _alerta(**cambios) -> puertos.Alerta:
    base = puertos.Alerta(
        tipo="STOCK_BAJO_PRODUCTO",
        clave="P-1",
        notificacion_id=uuid4(),
        creada_at=AHORA - timedelta(hours=1),
        expira_at=datetime(2999, 1, 1, tzinfo=UTC),
        id=7,
    )
    return replace(base, **cambios)


# --- Criterio 1: detalle completo ---------------------------------------------------------


def test_devuelve_campos_del_listado_dentro_del_detalle() -> None:
    n = _notificacion()
    servicio, _ = _servicio(n)

    detalle = servicio.consultar_detalle(n.id, equipo_destino_id=2)

    assert detalle.item.id == n.id
    assert detalle.item.tipo == "STOCK_BAJO_PRODUCTO"
    assert detalle.item.destino == "Inventario"
    assert detalle.item.estado == "pendiente_publicacion"
    assert detalle.item.leida is False
    assert detalle.item.datos == PAYLOAD
    assert detalle.correos == []


def test_admin_consulta_cualquier_destino() -> None:
    n = _notificacion(equipo_destino_id=2)
    servicio, uow = _servicio(n)

    detalle = servicio.consultar_detalle(n.id, equipo_destino_id=None)

    assert detalle.item.id == n.id
    assert uow.notificaciones.llamadas == [(n.id, None)]


def test_fechas_y_contadores_con_valores_en_utc() -> None:
    bogota = timezone(timedelta(hours=-5))
    publicada = datetime(2026, 12, 7, 8, 0, tzinfo=bogota)
    entregada = datetime(2026, 12, 7, 8, 5, tzinfo=bogota)
    leida = datetime(2026, 12, 7, 8, 10, tzinfo=bogota)
    n = _notificacion(
        publicada_at=publicada,
        entregada_at=entregada,
        leida_at=leida,
        intentos_publicacion=2,
        intentos_entrega=1,
    )
    servicio, _ = _servicio(n)

    d = servicio.consultar_detalle(n.id, equipo_destino_id=2)

    assert d.fecha_publicacion == publicada
    assert d.fecha_publicacion is not None and d.fecha_publicacion.utcoffset() == timedelta(0)
    assert d.fecha_entrega == entregada
    assert d.fecha_lectura == leida
    assert d.intentos_publicacion == 2
    assert d.intentos_entrega == 1
    assert d.item.estado == "entregada"
    assert d.item.leida is True


def test_campos_pendientes_vienen_vacios() -> None:
    n = _notificacion(publicada_at=AHORA, proximo_intento_entrega_at=AHORA + timedelta(minutes=5))
    servicio, _ = _servicio(n)

    d = servicio.consultar_detalle(n.id, equipo_destino_id=2)

    assert d.fecha_entrega is None
    assert d.fecha_lectura is None
    assert d.proximo_intento_entrega == AHORA + timedelta(minutes=5)


def test_sin_proximo_intento_ni_alerta() -> None:
    n = _notificacion()
    servicio, uow = _servicio(n, alerta=None)

    d = servicio.consultar_detalle(n.id, equipo_destino_id=2)

    assert d.proximo_intento_entrega is None
    assert d.alerta is None
    assert uow.alertas.consultas == [n.id]


def test_destino_desconocido_si_el_equipo_no_existe() -> None:
    n = _notificacion()
    servicio, _ = _servicio(n, equipos={})

    d = servicio.consultar_detalle(n.id, equipo_destino_id=2)

    assert d.item.destino == "desconocido"


# --- Criterios 3 y 4: no existe / otro destino -> misma excepción -------------------------


def test_id_inexistente_lanza_no_encontrada() -> None:
    servicio, uow = _servicio(notificacion=None)

    with pytest.raises(NotificacionNoEncontrada):
        servicio.consultar_detalle(uuid4(), equipo_destino_id=2)

    assert uow.alertas.consultas == []


def test_destino_ajeno_lanza_la_misma_excepcion_que_inexistente() -> None:
    n = _notificacion(equipo_destino_id=2)
    servicio, uow = _servicio(n)

    with pytest.raises(NotificacionNoEncontrada):
        servicio.consultar_detalle(n.id, equipo_destino_id=3)

    assert uow.alertas.consultas == []  # no filtra información de la notificación


# --- Criterio 5: solo lectura -------------------------------------------------------------


def test_consultar_no_modifica_estado_de_lectura_ni_confirma() -> None:
    n = _notificacion(leida_at=None)
    servicio, uow = _servicio(n)

    servicio.consultar_detalle(n.id, equipo_destino_id=2)

    assert n.leida_at is None
    assert uow.commits == 0


# --- Criterio 6: fallas técnicas suben para que el router responda 500 --------------------


def test_payload_invalido_propaga_error() -> None:
    n = _notificacion(payload=["no", "es", "dict"])
    servicio, _ = _servicio(n)

    with pytest.raises(ValueError, match="Payload inválido"):
        servicio.consultar_detalle(n.id, equipo_destino_id=2)


# --- Alerta ---------------------------------------------------------------------------------


def test_alerta_activa_en_el_detalle() -> None:
    n = _notificacion()
    a = _alerta(notificacion_id=n.id)
    servicio, _ = _servicio(n, alerta=a)

    d = servicio.consultar_detalle(n.id, equipo_destino_id=2)

    assert d.alerta is not None
    assert d.alerta.clave == "P-1"
    assert d.alerta.activa is True
    assert d.alerta.fecha_resolucion is None
    assert d.alerta.motivo_resolucion is None


def test_alerta_resuelta_por_emisor() -> None:
    cerrada = AHORA - timedelta(minutes=10)
    a = _alerta(cerrada_at=cerrada, motivo_resolucion=ResolucionAlerta.EMISOR)

    r = _a_alerta_detalle(a, AHORA)

    assert r.activa is False
    assert r.fecha_resolucion == cerrada
    assert r.motivo_resolucion == ResolucionAlerta.EMISOR
    assert r.fecha_expiracion == a.expira_at


def test_alerta_expirada_ya_barrida() -> None:
    cerrada = AHORA - timedelta(minutes=1)
    a = _alerta(
        expira_at=AHORA - timedelta(minutes=5),
        cerrada_at=cerrada,
        motivo_resolucion=ResolucionAlerta.EXPIRACION,
    )

    r = _a_alerta_detalle(a, AHORA)

    assert r.activa is False
    assert r.fecha_resolucion == cerrada
    assert r.motivo_resolucion == ResolucionAlerta.EXPIRACION


def test_alerta_vencida_sin_barrer_se_presenta_expirada() -> None:
    vencimiento = AHORA - timedelta(minutes=5)
    a = _alerta(expira_at=vencimiento)  # cerrada_at None: el ciclo aún no la cerró

    r = _a_alerta_detalle(a, AHORA)

    assert r.activa is False
    assert r.fecha_expiracion == vencimiento
    assert r.fecha_resolucion == vencimiento
    assert r.motivo_resolucion == ResolucionAlerta.EXPIRACION


def test_alerta_sin_expiracion_y_sin_cerrar_sigue_activa() -> None:
    a = _alerta(expira_at=None)

    r = _a_alerta_detalle(a, AHORA)

    assert r.activa is True
    assert r.fecha_expiracion is None


# --- _utc -----------------------------------------------------------------------------------


def test_utc_none_y_con_valor() -> None:
    assert _utc(None) is None
    local = datetime(2026, 12, 7, 7, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert _utc(local) == datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def test_incluye_el_estado_del_correo_de_cada_destinatario_en_utc() -> None:
    n = _notificacion()
    bogota = timezone(timedelta(hours=-5))
    enviado = puertos.EstadoCorreo(
        "ana@example.com", datetime(2026, 12, 7, 7, 0, tzinfo=bogota), 1, False
    )
    fallido = puertos.EstadoCorreo("luis@example.com", None, 3, True)
    servicio, _ = _servicio(n, correos=(enviado, fallido))

    detalle = servicio.consultar_detalle(n.id, equipo_destino_id=2)

    assert detalle.correos == [
        replace(enviado, fecha_envio=datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        fallido,
    ]
    assert detalle.correos[0].fecha_envio.tzinfo is UTC

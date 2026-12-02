from datetime import UTC, datetime, timedelta, timezone
from math import ceil
from uuid import uuid4

import pytest

from app.domain import puertos
from app.domain.notificacion_service import (  # ajusta el módulo
    ServicioNotificaciones,
    _construir_mensaje,
    _datos_por_tipo,
)

ADMIN, INVENTARIO, FABRICACION = None, 2, 3
AHORA = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)

PAYLOAD_STOCK = {
    "tipo": "STOCK_BAJO_INSUMO",
    "evento": "DETECTADA",
    "productoId": "INS-001",
    "nombre": "Acero inoxidable 304",
    "stockActual": 4,
    "stockMinimo": 10,
}
PAYLOAD_CONDICION = {"codigoCondicion": "C-1", "descripcion": "Máquina detenida"}
PAYLOAD_ACUMULACION = {"cantidadPedidos": 25, "umbral": 20}


def hacer_notificacion(**kw) -> puertos.Notificacion:
    base = dict(
        id=uuid4(),
        tipo="STOCK_BAJO_INSUMO",
        creada_at=AHORA,
        intentos_publicacion=0,
        intentos_entrega=0,
        publicada_at=None,
        entregada_at=None,
        ultimo_error_publicacion=None,
        proximo_intento_entrega_at=None,
        ultimo_error_entrega=None,
        leida_at=None,
        equipo_emisor_id=ADMIN,
        equipo_destino_id=INVENTARIO,
        payload=PAYLOAD_STOCK,
    )
    base.update(kw)
    return puertos.Notificacion(**base)


class FakeNotificacionRepo:
    def __init__(self, datos: list[puertos.Notificacion]) -> None:
        self._datos = datos
        self.llamadas: list[tuple] = []

    def listar(self, equipo_destino_id, pagina, tamano, **filtros):
        activos = {nombre: valor for nombre, valor in filtros.items() if valor is not None}
        self.llamadas.append((equipo_destino_id, pagina, tamano, activos))
        filtradas = [
            n
            for n in self._datos
            if equipo_destino_id is None or n.equipo_destino_id == equipo_destino_id
        ]
        filtradas.sort(key=lambda n: n.creada_at, reverse=True)
        inicio = (pagina - 1) * tamano
        return filtradas[inicio : inicio + tamano], len(filtradas)


class FakeEquipoRepo:
    def __init__(self) -> None:
        self._equipos = {
            ADMIN: puertos.Equipo("notificaciones", True, ADMIN),
            INVENTARIO: puertos.Equipo("inventario", False, INVENTARIO),
            FABRICACION: puertos.Equipo("fabricacion", False, FABRICACION),
        }

    def obtener(self, id: int):
        return self._equipos.get(id)


class FakeUow:
    def __init__(self, datos: list[puertos.Notificacion]) -> None:
        self.notificaciones = FakeNotificacionRepo(datos)
        self.equipos = FakeEquipoRepo()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def crear_servicio(datos: list[puertos.Notificacion]):
    uow = FakeUow(datos)
    return ServicioNotificaciones(lambda: uow, publicador=object()), uow  # type: ignore[arg-type]


# ---------- filtrado por rol y orden (criterios 1 y 6) ----------


def test_admin_ve_todas_y_ordenadas_de_mas_reciente_a_mas_antigua():
    viejas = hacer_notificacion(creada_at=AHORA - timedelta(hours=2))
    nuevas = hacer_notificacion(
        creada_at=AHORA,
        equipo_destino_id=FABRICACION,
        tipo="CONDICION_URGENTE",
        payload=PAYLOAD_CONDICION,
    )
    servicio, uow = crear_servicio([viejas, nuevas])

    r = servicio.listar_estado(ADMIN, 1, 20)

    assert [i.id for i in r.items] == [nuevas.id, viejas.id]
    assert r.total == 2
    assert uow.notificaciones.llamadas == [(None, 1, 20, {})]  # admin => sin filtro


def test_listar_estado_envia_filtros_al_repositorio():
    servicio, uow = crear_servicio([])
    filtros = {
        "tipo": "STOCK_BAJO_INSUMO",
        "desde": AHORA - timedelta(hours=1),
        "hasta": AHORA,
        "leida": False,
        "producto_id": "INS-001",
        "estado": "publicada",
    }

    resultado = servicio.listar_estado(INVENTARIO, **filtros)

    assert uow.notificaciones.llamadas == [(INVENTARIO, 1, 20, filtros)]
    assert resultado.total == resultado.total_paginas == 0
    assert resultado.mensaje == "No hay notificaciones que cumplan el filtro"


def test_rol_no_admin_solo_ve_su_destino():
    inv = hacer_notificacion()
    fab = hacer_notificacion(
        equipo_destino_id=FABRICACION, tipo="CONDICION_URGENTE", payload=PAYLOAD_CONDICION
    )
    servicio, _ = crear_servicio([inv, fab])

    r = servicio.listar_estado(INVENTARIO, 1, 20)

    assert [i.id for i in r.items] == [inv.id]
    assert all(i.destino == "inventario" for i in r.items)


# ---------- paginación (criterio 3) ----------


@pytest.mark.parametrize("total,tamano,esperadas", [(5, 2, 3), (4, 2, 2), (1, 100, 1)])
def test_total_paginas(total, tamano, esperadas):
    datos = [hacer_notificacion(creada_at=AHORA - timedelta(minutes=i)) for i in range(total)]
    servicio, _ = crear_servicio(datos)

    r = servicio.listar_estado(ADMIN, 1, tamano)

    assert r.total_paginas == esperadas == ceil(total / tamano)
    assert (r.pagina, r.tamano, r.total) == (1, tamano, total)


def test_segunda_pagina_devuelve_el_resto():
    datos = [hacer_notificacion(creada_at=AHORA - timedelta(minutes=i)) for i in range(3)]
    servicio, _ = crear_servicio(datos)

    r = servicio.listar_estado(ADMIN, 2, 2)

    assert len(r.items) == 1
    assert r.pagina == 2


# ---------- lista vacía (criterio 7) ----------


def test_sin_notificaciones_devuelve_estructura_vacia_con_mensaje():
    servicio, _ = crear_servicio([])

    r = servicio.listar_estado(INVENTARIO, 1, 20)

    assert r.items == []
    assert (r.total, r.total_paginas) == (0, 0)
    assert r.mensaje == "No hay notificaciones registradas"


def test_con_notificaciones_no_hay_mensaje():
    servicio, _ = crear_servicio([hacer_notificacion()])
    assert servicio.listar_estado(ADMIN, 1, 20).mensaje is None


# ---------- campos del item (criterio 2) ----------


def test_item_stock_bajo():
    servicio, _ = crear_servicio([hacer_notificacion()])

    item = servicio.listar_estado(ADMIN, 1, 20).items[0]

    assert item.tipo == "STOCK_BAJO_INSUMO"
    assert item.destino == "inventario"
    assert item.datos == {
        "productoId": "INS-001",
        "nombre": "Acero inoxidable 304",
        "stockActual": 4,
        "stockMinimo": 10,
    }
    assert "Acero inoxidable 304" in item.mensaje
    assert item.fecha_registro == AHORA
    assert item.leida is False


def test_item_stock_bajo_producto():
    n = hacer_notificacion(tipo="STOCK_BAJO_PRODUCTO")
    servicio, _ = crear_servicio([n])
    assert "producto" in servicio.listar_estado(ADMIN, 1, 20).items[0].mensaje


def test_item_condicion_urgente():
    n = hacer_notificacion(
        tipo="CONDICION_URGENTE", equipo_destino_id=FABRICACION, payload=PAYLOAD_CONDICION
    )
    servicio, _ = crear_servicio([n])

    item = servicio.listar_estado(ADMIN, 1, 20).items[0]

    assert item.destino == "fabricacion"
    assert item.datos == PAYLOAD_CONDICION
    assert "C-1" in item.mensaje


def test_item_acumulacion_pedidos():
    n = hacer_notificacion(
        tipo="ACUMULACION_PEDIDOS", equipo_destino_id=FABRICACION, payload=PAYLOAD_ACUMULACION
    )
    servicio, _ = crear_servicio([n])

    item = servicio.listar_estado(ADMIN, 1, 20).items[0]

    assert item.datos == PAYLOAD_ACUMULACION
    assert "25" in item.mensaje


def test_leida_es_verdadero_cuando_hay_leida_at():
    servicio, _ = crear_servicio([hacer_notificacion(leida_at=AHORA)])
    assert servicio.listar_estado(ADMIN, 1, 20).items[0].leida is True


def test_mensaje_nunca_supera_200_caracteres():
    n = hacer_notificacion(
        tipo="CONDICION_URGENTE",
        equipo_destino_id=FABRICACION,
        payload={"codigoCondicion": "C-1", "descripcion": "x" * 500},
    )
    servicio, _ = crear_servicio([n])

    assert len(servicio.listar_estado(ADMIN, 1, 20).items[0].mensaje) == 200


def test_fecha_registro_se_devuelve_en_utc():
    bogota = datetime(2026, 12, 1, 10, 0, tzinfo=timezone(timedelta(hours=-5)))
    servicio, _ = crear_servicio([hacer_notificacion(creada_at=bogota)])

    fecha = servicio.listar_estado(ADMIN, 1, 20).items[0].fecha_registro

    assert fecha.utcoffset() == timedelta(0)
    assert fecha == bogota


# ---------- estado calculado (criterio 2) ----------


@pytest.mark.parametrize(
    "campos,esperado",
    [
        ({}, "pendiente_publicacion"),
        ({"intentos_publicacion": puertos.MAX_INTENTOS_PUBLICACION}, "publicacion_fallida"),
        ({"publicada_at": AHORA}, "publicada"),
        ({"publicada_at": AHORA, "entregada_at": AHORA}, "entregada"),
        (
            {"publicada_at": AHORA, "intentos_entrega": puertos.MAX_INTENTOS_ENTREGA},
            "entrega_fallida",
        ),
    ],
)
def test_estado_se_calcula_a_partir_de_fechas_e_intentos(campos, esperado):
    servicio, _ = crear_servicio([hacer_notificacion(**campos)])
    assert servicio.listar_estado(ADMIN, 1, 20).items[0].estado == esperado


# ---------- fallas: nada parcial (criterio 10) ----------


def test_payload_invalido_hace_fallar_todo_el_listado():
    buena = hacer_notificacion()
    mala = hacer_notificacion(payload=["no", "es", "dict"])
    servicio, _ = crear_servicio([buena, mala])

    with pytest.raises(ValueError):
        servicio.listar_estado(ADMIN, 1, 20)


def test_payload_sin_claves_requeridas_falla():
    servicio, _ = crear_servicio([hacer_notificacion(payload={"productoId": "X"})])
    with pytest.raises(KeyError):
        servicio.listar_estado(ADMIN, 1, 20)


def test_tipo_desconocido_falla():
    servicio, _ = crear_servicio([hacer_notificacion(tipo="OTRO")])
    with pytest.raises(ValueError):
        servicio.listar_estado(ADMIN, 1, 20)


def test_payload_nulo_falla():
    servicio, _ = crear_servicio([hacer_notificacion(payload=None)])
    with pytest.raises(ValueError):
        servicio.listar_estado(None, 1, 20)


def test_equipo_destino_inexistente_falla():
    servicio, _ = crear_servicio([hacer_notificacion(equipo_destino_id=999)])
    with pytest.raises(ValueError):
        servicio.listar_estado(None, 1, 20)


def test_datos_por_tipo_desconocido():

    with pytest.raises(ValueError, match="Tipo desconocido"):
        _datos_por_tipo("OTRO", {})


def test_mensaje_tipo_desconocido():
    with pytest.raises(ValueError, match="Tipo desconocido"):
        _construir_mensaje("OTRO", {})

from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock

import pytest

from app.domain.autenticacion_service import Identidad
from app.domain.destinatario_service import ServicioDestinatarios
from app.domain.errores import (
    DestinatarioDuplicado,
    NoAutorizado,
    NoEncontrado,
    TipoDestinatarioInvalido,
)
from app.domain.puertos import DestinatarioRepository, TipoNotificacion, TipoNotificacionRepository

INVENTARIO = Identidad(equipo_id=1, rol="inventario")
ADMINISTRACION = Identidad(equipo_id=3, rol="notificaciones")
STOCK = TipoNotificacion(
    codigo="STOCK_BAJO_INSUMO",
    equipo_emisor_id=2,
    equipo_destino_id=INVENTARIO.equipo_id,
    campo_clave="productoId",
    ttl_alerta_min=1440,
    activo=True,
)
URGENTE = replace(STOCK, codigo="CONDICION_URGENTE", equipo_destino_id=2)


@pytest.fixture
def repositorios():
    destinatarios = Mock(spec=DestinatarioRepository)
    destinatarios.crear.return_value = 7
    tipos = Mock(spec=TipoNotificacionRepository)
    catalogo = {tipo.codigo: tipo for tipo in (STOCK, URGENTE)}
    tipos.obtener_por_codigo.side_effect = catalogo.get
    return destinatarios, ServicioDestinatarios(destinatarios, tipos)


def test_registra_los_tipos_destinados_al_equipo_una_sola_vez(repositorios):
    repo, servicio = repositorios

    assert servicio.registrar(INVENTARIO, "equipo@example.com", "Equipo", [STOCK.codigo] * 2) == 7
    nuevo = repo.crear.call_args.args[0]
    assert nuevo.equipo_id == INVENTARIO.equipo_id
    assert nuevo.correo == "equipo@example.com"
    assert nuevo.nombre == "Equipo"
    assert nuevo.tipos == (STOCK.codigo,)
    assert nuevo.creado_at.utcoffset() == timedelta(0)


def test_administracion_puede_registrar_tipos_de_varios_equipos(repositorios):
    repo, servicio = repositorios

    servicio.registrar(
        ADMINISTRACION, "equipo@example.com", "Equipo", [STOCK.codigo, URGENTE.codigo]
    )

    nuevo = repo.crear.call_args.args[0]
    assert nuevo.equipo_id == ADMINISTRACION.equipo_id
    assert nuevo.tipos == (STOCK.codigo, URGENTE.codigo)


def test_tipo_de_otro_destino_impide_el_registro_completo(repositorios):
    repo, servicio = repositorios

    with pytest.raises(NoAutorizado, match="Acceso denegado"):
        servicio.registrar(
            INVENTARIO, "equipo@example.com", "Equipo", [STOCK.codigo, URGENTE.codigo]
        )

    repo.crear.assert_not_called()


def test_tipo_ausente_del_catalogo_impide_el_registro_incluso_a_administracion(repositorios):
    repo, servicio = repositorios

    with pytest.raises(TipoDestinatarioInvalido, match="SIN_CATALOGO"):
        servicio.registrar(
            ADMINISTRACION, "equipo@example.com", "Equipo", [STOCK.codigo, "SIN_CATALOGO"]
        )

    repo.crear.assert_not_called()


def test_valida_el_catalogo_antes_de_comprobar_los_destinos(repositorios):
    repo, servicio = repositorios

    with pytest.raises(TipoDestinatarioInvalido, match="SIN_CATALOGO"):
        servicio.registrar(
            INVENTARIO, "equipo@example.com", "Equipo", [URGENTE.codigo, "SIN_CATALOGO"]
        )

    repo.crear.assert_not_called()


def test_registro_sin_tipos_se_rechaza_en_el_servicio(repositorios):
    repo, servicio = repositorios

    with pytest.raises(TipoDestinatarioInvalido, match="al menos un tipo"):
        servicio.registrar(ADMINISTRACION, "equipo@example.com", "Equipo", [])

    repo.crear.assert_not_called()


def test_correo_duplicado_conserva_el_id_del_existente(repositorios):
    repo, servicio = repositorios
    repo.crear.side_effect = DestinatarioDuplicado(12)

    with pytest.raises(DestinatarioDuplicado) as error:
        servicio.registrar(INVENTARIO, "equipo@example.com", "Equipo", [STOCK.codigo])

    assert error.value.destinatario_id == 12


def test_listar_filtra_por_equipo_y_estado_y_calcula_la_paginacion(repositorios):
    repo, servicio = repositorios
    repo.listar.return_value = ([], 25)

    listado = servicio.listar(INVENTARIO, pagina=3, tamano=20, activo=False)

    repo.listar.assert_called_once_with(
        equipo_id=INVENTARIO.equipo_id, activo=False, limite=20, desplazamiento=40
    )
    assert listado.items == []
    assert listado.pagina == 3
    assert listado.tamano == 20
    assert listado.total == 25
    assert listado.total_paginas == 2
    assert listado.mensaje is None


def test_listar_administracion_sin_resultados(repositorios):
    repo, servicio = repositorios
    repo.listar.return_value = ([], 0)

    listado = servicio.listar(ADMINISTRACION, pagina=1, tamano=20)

    repo.listar.assert_called_once_with(equipo_id=None, activo=None, limite=20, desplazamiento=0)
    assert listado.items == []
    assert listado.total == 0
    assert listado.total_paginas == 0
    assert listado.mensaje == "No hay destinatarios registrados"


def test_actualizar_conserva_ometidos_y_admite_false(repositorios):
    repo, servicio = repositorios
    repo.obtener_equipo_id.return_value = INVENTARIO.equipo_id

    servicio.actualizar(INVENTARIO, 7, activo=False)

    repo.actualizar.assert_called_once_with(7, nombre=None, tipos=None, activo=False)


def test_administracion_actualiza_otro_equipo_con_tipos_sin_duplicados(repositorios):
    repo, servicio = repositorios
    repo.obtener_equipo_id.return_value = INVENTARIO.equipo_id

    servicio.actualizar(ADMINISTRACION, 7, nombre="Turno B", tipos=[URGENTE.codigo] * 2)

    repo.actualizar.assert_called_once_with(
        7, nombre="Turno B", tipos=(URGENTE.codigo,), activo=None
    )


@pytest.mark.parametrize(
    ("equipo", "tipos", "error"),
    [
        (None, None, NoEncontrado),
        (2, None, NoAutorizado),
        (1, [URGENTE.codigo], NoAutorizado),
        (1, ["SIN_CATALOGO"], TipoDestinatarioInvalido),
        (1, [], TipoDestinatarioInvalido),
    ],
)
def test_actualizar_rechaza_antes_de_guardar(repositorios, equipo, tipos, error):
    repo, servicio = repositorios
    repo.obtener_equipo_id.return_value = equipo

    with pytest.raises(error):
        servicio.actualizar(INVENTARIO, 7, nombre="Rechazado", tipos=tipos)

    repo.actualizar.assert_not_called()

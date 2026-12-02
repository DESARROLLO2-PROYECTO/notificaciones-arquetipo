from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from app.domain.autenticacion_service import Identidad
from app.domain.callback_service import CallbackGuardado, ServicioCallbacks
from app.domain.errores import CallbackNoRegistrado, RolCallbackInvalido, UrlCallbackInvalida
from app.domain.puertos import Callback, CallbackRepository, Equipo, EquipoRepository

INVENTARIO = Identidad(equipo_id=1, rol="inventario")
FABRICACION = Identidad(equipo_id=2, rol="fabricacion")
ADMINISTRACION = Identidad(equipo_id=3, rol="notificaciones")
URL = "https://inventario.example.com/hook"
EQUIPOS = {
    "inventario": Equipo(id=1, nombre="inventario", es_admin=False),
    "fabricacion": Equipo(id=2, nombre="fabricacion", es_admin=False),
    "notificaciones": Equipo(id=3, nombre="notificaciones", es_admin=True),
}


class Resolutor:
    def __init__(self, direcciones=("93.184.216.34",)):
        self.direcciones = list(direcciones)

    def resolver(self, nombre):
        return self.direcciones


def callback(equipo_id=1, **cambios):
    base = Callback(
        id=9,
        equipo_id=equipo_id,
        url=URL,
        secreto="secreto-existente",
        activo=True,
        actualizado_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    return replace(base, **cambios)


@pytest.fixture
def repos():
    callbacks = Mock(spec=CallbackRepository)
    callbacks.obtener_por_equipo.return_value = None
    callbacks.crear.side_effect = lambda equipo_id, url, secreto, ahora: callback(
        equipo_id, url=url, secreto=secreto, actualizado_at=ahora
    )
    callbacks.actualizar.side_effect = lambda equipo_id, ahora, **cambios: callback(
        equipo_id, actualizado_at=ahora, **{k: v for k, v in cambios.items() if v is not None}
    )
    equipos = Mock(spec=EquipoRepository)
    equipos.obtener_por_nombre.side_effect = EQUIPOS.get
    return callbacks, ServicioCallbacks(callbacks, equipos, Resolutor())


def test_el_primer_registro_crea_un_callback_activo_con_un_secreto_largo(repos):
    callbacks, servicio = repos

    resultado = servicio.guardar(INVENTARIO, None, URL, regenerar_secreto=False)

    assert isinstance(resultado, CallbackGuardado)
    assert resultado.creado
    assert resultado.secreto is not None and len(resultado.secreto) >= 32
    equipo_id, url, secreto, ahora = callbacks.crear.call_args.args
    assert (equipo_id, url, secreto) == (1, URL, resultado.secreto)
    assert ahora.utcoffset() == timedelta(0)
    assert resultado.callback.activo
    callbacks.actualizar.assert_not_called()


def test_cada_registro_genera_un_secreto_distinto(repos):
    _, servicio = repos

    secretos = {servicio.guardar(INVENTARIO, None, URL, False).secreto for _ in range(20)}

    assert len(secretos) == 20


def test_actualizar_cambia_la_url_y_conserva_el_secreto(repos):
    callbacks, servicio = repos
    callbacks.obtener_por_equipo.return_value = callback()

    resultado = servicio.guardar(INVENTARIO, None, URL + "2", regenerar_secreto=False)

    assert not resultado.creado
    assert resultado.secreto is None
    callbacks.crear.assert_not_called()
    llamada = callbacks.actualizar.call_args
    assert llamada.args[0] == 1
    assert llamada.kwargs == {"url": URL + "2", "secreto": None}


def test_regenerar_secreto_devuelve_uno_nuevo_y_lo_guarda(repos):
    callbacks, servicio = repos
    callbacks.obtener_por_equipo.return_value = callback()

    resultado = servicio.guardar(INVENTARIO, None, URL, regenerar_secreto=True)

    assert not resultado.creado
    assert resultado.secreto is not None and len(resultado.secreto) >= 32
    assert callbacks.actualizar.call_args.kwargs["secreto"] == resultado.secreto


def test_una_solicitud_simultanea_que_creo_primero_convierte_esta_en_actualizacion(repos):
    callbacks, servicio = repos
    callbacks.crear.side_effect = None
    callbacks.crear.return_value = None

    resultado = servicio.guardar(INVENTARIO, None, URL, regenerar_secreto=False)

    assert not resultado.creado
    assert resultado.secreto is None
    callbacks.actualizar.assert_called_once()


def test_una_url_invalida_no_toca_la_base(repos):
    callbacks, servicio = repos

    with pytest.raises(UrlCallbackInvalida):
        servicio.guardar(INVENTARIO, None, "http://inventario.example.com", False)

    callbacks.obtener_por_equipo.assert_not_called()
    callbacks.crear.assert_not_called()
    callbacks.actualizar.assert_not_called()


def test_una_url_que_resuelve_a_una_direccion_privada_se_rechaza(repos):
    callbacks, _ = repos
    servicio = ServicioCallbacks(callbacks, Mock(spec=EquipoRepository), Resolutor(["10.0.0.7"]))

    with pytest.raises(UrlCallbackInvalida):
        servicio.guardar(INVENTARIO, None, URL, False)

    callbacks.crear.assert_not_called()


def test_un_servicio_siempre_administra_el_callback_de_su_propio_equipo(repos):
    callbacks, servicio = repos

    servicio.guardar(FABRICACION, "inventario", URL, False)  # el rol enviado no se acepta

    assert callbacks.crear.call_args.args[0] == FABRICACION.equipo_id


def test_administracion_indica_el_equipo_con_el_rol(repos):
    callbacks, servicio = repos

    servicio.guardar(ADMINISTRACION, "fabricacion", URL, False)

    assert callbacks.crear.call_args.args[0] == 2


@pytest.mark.parametrize("rol", [None, "", "notificaciones", "no-existe"])
def test_administracion_debe_indicar_un_equipo_de_servicio(repos, rol):
    callbacks, servicio = repos

    with pytest.raises(RolCallbackInvalido) as error:
        servicio.guardar(ADMINISTRACION, rol, URL, False)

    assert "inventario o fabricacion" in error.value.mensaje
    callbacks.crear.assert_not_called()


def test_consultar_devuelve_el_callback_del_equipo(repos):
    callbacks, servicio = repos
    callbacks.obtener_por_equipo.return_value = callback()

    assert servicio.consultar(INVENTARIO, None) == callback()
    callbacks.obtener_por_equipo.assert_called_once_with(1)


def test_consultar_sin_callback_responde_no_registrado(repos):
    _, servicio = repos

    with pytest.raises(CallbackNoRegistrado) as error:
        servicio.consultar(INVENTARIO, None)

    assert error.value.mensaje == "El equipo no tiene un callback registrado"


@pytest.mark.parametrize("activo", [True, False])
def test_cambiar_estado_solo_modifica_activo(repos, activo):
    callbacks, servicio = repos
    callbacks.obtener_por_equipo.return_value = callback()

    resultado = servicio.cambiar_estado(INVENTARIO, None, activo)

    assert resultado.activo is activo
    llamada = callbacks.actualizar.call_args
    assert llamada.kwargs == {"activo": activo}


def test_cambiar_estado_sin_callback_responde_no_registrado(repos):
    callbacks, servicio = repos

    with pytest.raises(CallbackNoRegistrado):
        servicio.cambiar_estado(INVENTARIO, None, False)

    callbacks.actualizar.assert_not_called()


def test_administracion_consulta_y_cambia_el_callback_del_equipo_indicado(repos):
    callbacks, servicio = repos
    callbacks.obtener_por_equipo.return_value = callback(equipo_id=2)

    servicio.consultar(ADMINISTRACION, "fabricacion")
    servicio.cambiar_estado(ADMINISTRACION, "fabricacion", False)

    assert callbacks.obtener_por_equipo.call_args_list[0].args == (2,)
    assert callbacks.actualizar.call_args.args[0] == 2

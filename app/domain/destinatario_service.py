from dataclasses import dataclass

from app.domain.autenticacion_service import Identidad
from app.domain.errores import NoAutorizado, NoEncontrado, TipoDestinatarioInvalido
from app.domain.puertos import (
    DestinatarioListado,
    DestinatarioRepository,
    NuevoDestinatario,
    TipoNotificacionRepository,
)


@dataclass(frozen=True)
class ListadoDestinatarios:
    items: list[DestinatarioListado]
    pagina: int
    tamano: int
    total_paginas: int
    total: int
    mensaje: str | None


class ServicioDestinatarios:
    def __init__(
        self, destinatarios: DestinatarioRepository, tipos: TipoNotificacionRepository
    ) -> None:
        self._destinatarios = destinatarios
        self._tipos = tipos

    def registrar(self, identidad: Identidad, correo: str, nombre: str, tipos: list[str]) -> int:
        codigos = self._validar_tipos(identidad, tipos)
        return self._destinatarios.crear(
            NuevoDestinatario(
                equipo_id=identidad.equipo_id, nombre=nombre, correo=correo, tipos=codigos
            )
        )

    def actualizar(
        self,
        identidad: Identidad,
        id: int,
        *,
        nombre: str | None = None,
        tipos: list[str] | None = None,
        activo: bool | None = None,
    ) -> None:
        equipo_id = self._destinatarios.obtener_equipo_id(id)
        if equipo_id is None:
            raise NoEncontrado("Destinatario no encontrado")
        if identidad.rol != "notificaciones" and equipo_id != identidad.equipo_id:
            raise NoAutorizado("destinatario de otro equipo")

        codigos = self._validar_tipos(identidad, tipos) if tipos is not None else None
        self._destinatarios.actualizar(id, nombre=nombre, tipos=codigos, activo=activo)

    def _validar_tipos(self, identidad: Identidad, tipos: list[str]) -> tuple[str, ...]:
        codigos = tuple(dict.fromkeys(tipos))
        if not codigos:
            raise TipoDestinatarioInvalido("Debe enviar al menos un tipo de notificación")

        destinos = set()
        for codigo in codigos:
            tipo = self._tipos.obtener_por_codigo(codigo)
            if tipo is None:
                raise TipoDestinatarioInvalido(f"Tipo fuera del catálogo: {codigo}")
            destinos.add(tipo.equipo_destino_id)

        if identidad.rol != "notificaciones" and destinos != {identidad.equipo_id}:
            raise NoAutorizado("tipo de otro equipo")

        return codigos

    def listar(
        self,
        identidad: Identidad,
        *,
        pagina: int,
        tamano: int,
        activo: bool | None = None,
    ) -> ListadoDestinatarios:
        equipo_id = None if identidad.rol == "notificaciones" else identidad.equipo_id
        items, total = self._destinatarios.listar(
            equipo_id=equipo_id,
            activo=activo,
            limite=tamano,
            desplazamiento=(pagina - 1) * tamano,
        )
        return ListadoDestinatarios(
            items=items,
            pagina=pagina,
            tamano=tamano,
            total_paginas=(total + tamano - 1) // tamano,
            total=total,
            mensaje="No hay destinatarios registrados" if total == 0 else None,
        )

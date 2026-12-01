from app.domain.autenticacion_service import Identidad
from app.domain.errores import NoAutorizado, TipoDestinatarioInvalido
from app.domain.puertos import DestinatarioRepository, NuevoDestinatario, TipoNotificacionRepository


class ServicioDestinatarios:
    def __init__(
        self, destinatarios: DestinatarioRepository, tipos: TipoNotificacionRepository
    ) -> None:
        self._destinatarios = destinatarios
        self._tipos = tipos

    def registrar(self, identidad: Identidad, correo: str, nombre: str, tipos: list[str]) -> int:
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

        return self._destinatarios.crear(
            NuevoDestinatario(
                equipo_id=identidad.equipo_id, nombre=nombre, correo=correo, tipos=codigos
            )
        )

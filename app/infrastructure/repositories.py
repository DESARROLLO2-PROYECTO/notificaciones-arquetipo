"""Repository/DAO: implementa los puertos de app/domain/puertos.py con SQLAlchemy."""

from collections.abc import Callable, Collection
from datetime import datetime
from types import TracebackType
from uuid import UUID

from psycopg.errors import UniqueViolation
from sqlalchemy import and_, case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain import puertos
from app.domain.errores import (
    ClaveDuplicada,
    CorreoDestinatarioActivo,
    DestinatarioDuplicado,
    ErrorConcurrenciaAlerta,
    NoEncontrado,
    NombreDuplicado,
)
from app.infrastructure import models as m


def _a_dominio(r: m.Equipo) -> puertos.Equipo:
    return puertos.Equipo(r.nombre, r.es_admin, r.id)


class EquipoRepo:
    def __init__(self, session: Session) -> None:
        self._s = session

    def crear(self, equipo: puertos.Equipo) -> puertos.Equipo:
        registro = m.Equipo(nombre=equipo.nombre, es_admin=equipo.es_admin)
        try:
            self._s.add(registro)
            self._s.flush()
        except IntegrityError as e:  # el único UNIQUE de la tabla es nombre
            self._s.rollback()
            raise NombreDuplicado("Ya existe un equipo con ese nombre") from e
        return _a_dominio(registro)

    def obtener(self, id: int) -> puertos.Equipo | None:
        r = self._s.get(m.Equipo, id)
        return None if r is None else _a_dominio(r)

    def obtener_por_nombre(self, nombre: str) -> puertos.Equipo | None:
        r = self._s.scalar(select(m.Equipo).where(m.Equipo.nombre == nombre))
        return None if r is None else _a_dominio(r)


class ApiKeyRepo:
    def __init__(self, session: Session) -> None:
        self._s = session

    def bloquear_equipo(self, rol: str) -> int:
        id = self._s.scalar(select(m.Equipo.id).where(m.Equipo.nombre == rol).with_for_update())
        if id is None:
            raise NoEncontrado("Equipo del rol no encontrado; ejecute las migraciones")
        return id

    def contar_activas(self, equipo_id: int) -> int:
        return (
            self._s.scalar(
                select(func.count())
                .select_from(m.ApiKey)
                .where(m.ApiKey.equipo_id == equipo_id, m.ApiKey.activa.is_(True))
            )
            or 0
        )

    def crear(self, llave: puertos.NuevaApiKey) -> int:
        registro = m.ApiKey(
            equipo_id=llave.equipo_id,
            hash=llave.hash,
            prefijo=llave.hash[:8],
            creada_at=llave.creada_at,
            activa=True,
        )
        self._s.add(registro)
        self._s.flush()
        return registro.id

    def desactivar(self, id: int) -> bool:
        actualizado = self._s.scalar(
            update(m.ApiKey).where(m.ApiKey.id == id).values(activa=False).returning(m.ApiKey.id)
        )
        return actualizado is not None

    def listar(self) -> list[puertos.ResumenApiKey]:
        filas = self._s.execute(
            select(
                m.ApiKey.id, m.Equipo.nombre, m.ApiKey.prefijo, m.ApiKey.activa, m.ApiKey.creada_at
            )
            .join(m.Equipo, m.ApiKey.equipo_id == m.Equipo.id)
            .order_by(m.ApiKey.id)
        ).all()
        return [puertos.ResumenApiKey(*fila) for fila in filas]

    def obtener_por_hash(self, hash_llave: str) -> tuple[int, str, bool] | None:
        """Devuelve el equipo, el rol y el estado de la llave identificada por el hash."""
        registro = self._s.execute(
            select(m.Equipo.id, m.Equipo.nombre, m.ApiKey.activa)
            .select_from(m.ApiKey)
            .join(m.Equipo, m.ApiKey.equipo_id == m.Equipo.id)
            .where(m.ApiKey.hash == hash_llave)
        ).one_or_none()
        if registro is None:
            return None
        equipo_id, rol, activa = registro
        return equipo_id, rol, activa


def _tipo_notificacion_a_dominio(r: m.TipoNotificacion) -> puertos.TipoNotificacion:
    return puertos.TipoNotificacion(
        campo_clave=r.campo_clave,
        ttl_alerta_min=r.ttl_alerta_min,
        activo=r.activo,
        codigo=r.codigo,
        equipo_emisor_id=r.equipo_emisor_id,
        equipo_destino_id=r.equipo_destino_id,
        schema=r.schema,
    )


class TipoNotificacionRepo:
    def __init__(self, session: Session) -> None:
        self._s = session

    def crear(self, tipo_notificacion: puertos.TipoNotificacion) -> puertos.TipoNotificacion:
        registro = m.TipoNotificacion(
            codigo=tipo_notificacion.codigo,
            campo_clave=tipo_notificacion.campo_clave,
            ttl_alerta_min=tipo_notificacion.ttl_alerta_min,
            activo=tipo_notificacion.activo,
            equipo_emisor_id=tipo_notificacion.equipo_emisor_id,
            equipo_destino_id=tipo_notificacion.equipo_destino_id,
            schema=tipo_notificacion.schema,
        )
        try:
            self._s.add(registro)
            self._s.flush()
        except IntegrityError as e:  # Si hay repetición de campo_clave
            raise ClaveDuplicada("Ya existe un tipo de notificación con ese campo clave") from e
        return _tipo_notificacion_a_dominio(registro)

    def obtener_por_codigo(self, codigo: str) -> puertos.TipoNotificacion | None:
        r = self._s.get(m.TipoNotificacion, codigo)
        return None if r is None else _tipo_notificacion_a_dominio(r)


class DestinatarioRepo:
    def __init__(self, session: Session) -> None:
        self._s = session

    def buscar_activo_por_correo(self, correo: str) -> int | None:
        tabla = m.Destinatario
        return self._s.scalar(
            select(tabla.id).where(tabla.activo, func.lower(tabla.email) == func.lower(correo))
        )

    def obtener_equipo_id(self, id: int) -> int | None:
        tabla = m.Destinatario
        return self._s.scalar(select(tabla.equipo_id).where(tabla.id == id))

    def actualizar(
        self,
        id: int,
        *,
        nombre: str | None = None,
        tipos: tuple[str, ...] | None = None,
        activo: bool | None = None,
    ) -> None:
        tabla = m.Destinatario
        asociacion = m.DestinatarioTipo
        try:
            with self._s.begin_nested():
                registro = self._s.scalar(select(tabla).where(tabla.id == id).with_for_update())
                if registro is None:
                    raise NoEncontrado("Destinatario no encontrado")
                if nombre is not None:
                    registro.nombre = nombre
                if activo is not None:
                    registro.activo = activo
                if tipos is not None:
                    self._s.execute(delete(asociacion).where(asociacion.destinatario_id == id))
                    self._s.add_all(
                        asociacion(destinatario_id=id, tipo_codigo=codigo) for codigo in tipos
                    )
        except IntegrityError as error:
            if (
                isinstance(error.orig, UniqueViolation)
                and error.orig.diag.constraint_name == "uq_destinatarios_email_activo"
            ):
                raise CorreoDestinatarioActivo() from error
            raise

    def activos_por_tipo(self, tipo: str) -> list[puertos.DestinatarioCorreo]:
        tabla = m.Destinatario
        filas = self._s.scalars(
            select(tabla)
            .join(m.DestinatarioTipo)
            .where(tabla.activo, m.DestinatarioTipo.tipo_codigo == tipo)
            .order_by(tabla.id)
        )
        return [_destinatario_a_dominio(fila) for fila in filas]

    def crear(self, destinatario: puertos.NuevoDestinatario) -> int:
        tabla = m.Destinatario
        insercion = (
            insert(tabla)
            .values(
                equipo_id=destinatario.equipo_id,
                nombre=destinatario.nombre,
                email=destinatario.correo,
                activo=True,
                creado_at=destinatario.creado_at,
            )
            .on_conflict_do_nothing(
                index_elements=[func.lower(tabla.email)], index_where=tabla.activo.expression
            )
            .returning(tabla.id)
        )
        while (destinatario_id := self._s.scalar(insercion)) is None:
            # La siguiente sentencia ve el alta concurrente que ganó el índice único.
            existente = self.buscar_activo_por_correo(destinatario.correo)
            if existente is not None:
                raise DestinatarioDuplicado(existente)
            # Si dejó de estar activo entre ambas sentencias, el correo vuelve a estar libre.

        self._s.add_all(
            m.DestinatarioTipo(destinatario_id=destinatario_id, tipo_codigo=codigo)
            for codigo in destinatario.tipos
        )
        return destinatario_id

    def listar(
        self,
        *,
        equipo_id: int | None,
        activo: bool | None,
        limite: int,
        desplazamiento: int,
    ) -> tuple[list[puertos.DestinatarioListado], int]:
        tabla = m.Destinatario
        filtros = []

        if equipo_id is not None:
            filtros.append(tabla.equipo_id == equipo_id)
        if activo is not None:
            filtros.append(tabla.activo == activo)

        total = self._s.scalar(select(func.count()).select_from(tabla).where(*filtros)) or 0

        filas = self._s.scalars(
            select(tabla)
            .where(*filtros)
            .order_by(tabla.creado_at.desc(), tabla.id.desc())
            .offset(desplazamiento)
            .limit(limite)
        ).all()

        if not filas:
            return [], total

        ids = [fila.id for fila in filas]
        tipo = m.DestinatarioTipo
        filas_tipos = self._s.execute(
            select(tipo.destinatario_id, tipo.tipo_codigo)
            .where(tipo.destinatario_id.in_(ids))
            .order_by(tipo.tipo_codigo)
        )

        tipos_por_id: dict[int, list[str]] = {id_: [] for id_ in ids}
        for destinatario_id, codigo in filas_tipos:
            tipos_por_id[destinatario_id].append(codigo)

        items = [
            puertos.DestinatarioListado(
                id=fila.id,
                nombre=fila.nombre,
                correo=fila.email,
                tipos=tuple(tipos_por_id[fila.id]),
                activo=fila.activo,
                fecha_registro=fila.creado_at,
            )
            for fila in filas
        ]
        return items, total


def _destinatario_a_dominio(fila: m.Destinatario) -> puertos.DestinatarioCorreo:
    return puertos.DestinatarioCorreo(fila.id, fila.nombre, fila.email)


class EnvioCorreoRepo:
    def __init__(self, session: Session) -> None:
        self._s = session

    def listar_por_notificacion(self, notificacion_id: UUID) -> list[puertos.EstadoCorreo]:
        e, d = m.EnvioCorreo, m.Destinatario
        filas = self._s.execute(
            select(d.email, e.enviado_at, e.intentos, e.fallido)
            .join(d, d.id == e.destinatario_id)
            .where(e.notificacion_id == notificacion_id)
            .order_by(d.id)
        ).all()
        return [puertos.EstadoCorreo(*fila) for fila in filas]

    def programar(
        self,
        notificacion_id: UUID,
        destinatarios: list[puertos.DestinatarioCorreo],
        ahora: datetime,
    ) -> None:
        if not destinatarios:
            return
        tabla = m.EnvioCorreo
        self._s.execute(
            insert(tabla)
            .values(
                [
                    {
                        "notificacion_id": notificacion_id,
                        "destinatario_id": destinatario.id,
                        "proximo_intento_at": ahora,
                    }
                    for destinatario in destinatarios
                ]
            )
            .on_conflict_do_nothing(index_elements=[tabla.notificacion_id, tabla.destinatario_id])
        )

    def tomar_pendiente(
        self, ahora: datetime, notificacion_id: UUID | None
    ) -> puertos.EnvioCorreo | None:
        envio, destinatario, tipo = m.EnvioCorreo, m.Destinatario, m.DestinatarioTipo
        consulta = (
            select(envio, destinatario)
            .join(destinatario)
            .join(m.Notificacion)
            .join(
                tipo,
                and_(
                    tipo.destinatario_id == destinatario.id, tipo.tipo_codigo == m.Notificacion.tipo
                ),
            )
            .where(destinatario.activo, envio.proximo_intento_at <= ahora)
            .order_by(envio.proximo_intento_at, envio.notificacion_id, envio.destinatario_id)
            .limit(1)
            .with_for_update(of=envio, skip_locked=True)
        )
        if notificacion_id is not None:
            consulta = consulta.where(envio.notificacion_id == notificacion_id)
        fila = self._s.execute(consulta).one_or_none()
        if fila is None:
            return None
        envio_db, destinatario_db = fila
        return puertos.EnvioCorreo(
            envio_db.notificacion_id, _destinatario_a_dominio(destinatario_db), envio_db.intentos
        )

    def guardar_resultado(
        self,
        envio: puertos.EnvioCorreo,
        *,
        intentos: int,
        enviado_at: datetime | None = None,
        proximo_intento_at: datetime | None = None,
        fallido: bool = False,
    ) -> None:
        tabla = m.EnvioCorreo
        self._s.execute(
            update(tabla)
            .where(
                tabla.notificacion_id == envio.notificacion_id,
                tabla.destinatario_id == envio.destinatario.id,
            )
            .values(
                intentos=intentos,
                enviado_at=enviado_at,
                proximo_intento_at=proximo_intento_at,
                fallido=fallido,
            )
        )


def _callback_a_dominio(r: m.Callback) -> puertos.Callback:
    return puertos.Callback(
        id=r.id,
        equipo_id=r.equipo_id,
        url=r.url,
        secreto=r.secreto,
        activo=r.activo,
        actualizado_at=r.actualizado_at,
    )


class CallbackRepo:
    def __init__(self, session: Session) -> None:
        self._s = session

    def obtener_por_equipo(self, equipo_id: int, bloquear: bool = False) -> puertos.Callback | None:
        consulta = select(m.Callback).where(m.Callback.equipo_id == equipo_id)
        if bloquear:
            consulta = consulta.with_for_update()
        r = self._s.scalar(consulta)
        return None if r is None else _callback_a_dominio(r)

    def crear(
        self, equipo_id: int, url: str, secreto: str, ahora: datetime
    ) -> puertos.Callback | None:
        tabla = m.Callback
        id = self._s.scalar(
            insert(tabla)
            .values(
                equipo_id=equipo_id, url=url, secreto=secreto, activo=True, actualizado_at=ahora
            )
            .on_conflict_do_nothing(index_elements=[tabla.equipo_id])
            .returning(tabla.id)
        )
        if id is None:
            return None
        return puertos.Callback(
            id=id, equipo_id=equipo_id, url=url, secreto=secreto, activo=True, actualizado_at=ahora
        )

    def actualizar(
        self,
        equipo_id: int,
        ahora: datetime,
        *,
        url: str | None = None,
        secreto: str | None = None,
        activo: bool | None = None,
    ) -> puertos.Callback:
        r = self._s.scalars(
            select(m.Callback)
            .where(m.Callback.equipo_id == equipo_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()
        if url is not None:
            r.url = url
        if secreto is not None:
            r.secreto = secreto
        if activo is not None:
            r.activo = activo
        r.actualizado_at = ahora
        self._s.flush()
        return _callback_a_dominio(r)


def _notificacion_a_dominio(r: m.Notificacion) -> puertos.Notificacion:
    return puertos.Notificacion(
        id=r.id,
        tipo=r.tipo,
        creada_at=r.creada_at,
        intentos_publicacion=r.intentos_publicacion,
        intentos_entrega=r.intentos_entrega,
        publicada_at=r.publicada_at,
        entregada_at=r.entregada_at,
        ultimo_error_publicacion=r.ultimo_error_publicacion,
        proximo_intento_entrega_at=r.proximo_intento_entrega_at,
        ultimo_error_entrega=r.ultimo_error_entrega,
        leida_at=r.leida_at,
        equipo_emisor_id=r.equipo_emisor_id,
        equipo_destino_id=r.equipo_destino_id,
        payload=r.payload,
    )


class NotificacionRepo:
    def __init__(self, session: Session) -> None:
        self._s = session

    def crear(self, notificacion: puertos.Notificacion) -> puertos.Notificacion:
        registro = m.Notificacion(
            tipo=notificacion.tipo,
            creada_at=notificacion.creada_at,
            intentos_publicacion=notificacion.intentos_publicacion,
            intentos_entrega=notificacion.intentos_entrega,
            publicada_at=notificacion.publicada_at,
            entregada_at=notificacion.entregada_at,
            ultimo_error_publicacion=notificacion.ultimo_error_publicacion,
            proximo_intento_entrega_at=notificacion.proximo_intento_entrega_at,
            ultimo_error_entrega=notificacion.ultimo_error_entrega,
            leida_at=notificacion.leida_at,
            equipo_emisor_id=notificacion.equipo_emisor_id,
            equipo_destino_id=notificacion.equipo_destino_id,
            payload=notificacion.payload,
        )
        if notificacion.id is not None:
            registro.id = notificacion.id

        self._s.add(registro)
        self._s.flush()
        return _notificacion_a_dominio(registro)

    def obtener(self, id: UUID) -> puertos.Notificacion | None:
        r = self._s.get(m.Notificacion, id)
        return None if r is None else _notificacion_a_dominio(r)

    def bloquear(self, id: UUID) -> None:
        self._s.execute(select(m.Notificacion.id).where(m.Notificacion.id == id).with_for_update())

    def marcar_publicada(self, id: UUID, ahora: datetime) -> None:
        self._s.execute(
            update(m.Notificacion)
            .where(m.Notificacion.id == id)
            .values(
                publicada_at=ahora,
                proximo_intento_entrega_at=ahora + puertos.ESPERA_PRIMERA_ENTREGA,
            )
        )

    def marcar_leida(self, id: UUID, ahora: datetime) -> None:
        self._s.execute(
            update(m.Notificacion)
            .where(
                m.Notificacion.id == id,
                m.Notificacion.leida_at.is_(None),
            )
            .values(leida_at=ahora)
        )

    def registrar_fallo_publicacion(self, id: UUID, error: str) -> int:
        return self._s.execute(
            update(m.Notificacion)
            .where(m.Notificacion.id == id)
            .values(
                intentos_publicacion=m.Notificacion.intentos_publicacion + 1,
                ultimo_error_publicacion=error,
            )
            .returning(m.Notificacion.intentos_publicacion)
        ).scalar_one()

    def tomar_pendientes_publicacion(
        self, ahora: datetime, limite: int
    ) -> list[puertos.Notificacion]:
        # SKIP LOCKED: dos ciclos simultáneos nunca toman la misma notificación.
        filas = self._s.scalars(
            select(m.Notificacion)
            .where(
                m.Notificacion.publicada_at.is_(None),
                m.Notificacion.intentos_publicacion < puertos.MAX_INTENTOS_PUBLICACION,
                m.Notificacion.creada_at <= ahora - puertos.ESPERA_REINTENTO_PUBLICACION,
            )
            .order_by(m.Notificacion.creada_at)
            .limit(limite)
            .with_for_update(skip_locked=True)
        ).all()
        return [_notificacion_a_dominio(r) for r in filas]

    def tomar_pendiente_entrega(
        self, ahora: datetime, excluir: Collection[UUID] = ()
    ) -> UUID | None:
        # SKIP LOCKED: un worker y el ciclo a la vez nunca toman la misma notificación.
        return self._s.scalar(
            select(m.Notificacion.id)
            .where(
                m.Notificacion.publicada_at.is_not(None),
                m.Notificacion.entregada_at.is_(None),
                m.Notificacion.intentos_entrega < puertos.MAX_INTENTOS_ENTREGA,
                m.Notificacion.proximo_intento_entrega_at <= ahora,
                m.Notificacion.id.not_in(excluir),
                # Sin callback activo no hay a quién entregar: no ocupan el lote del ciclo.
                select(m.Callback.id)
                .where(
                    m.Callback.equipo_id == m.Notificacion.equipo_destino_id,
                    m.Callback.activo.is_(True),
                )
                .exists(),
            )
            .order_by(m.Notificacion.creada_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )

    def listar(
        self,
        equipo_destino_id: int | None,
        pagina: int,
        tamano: int,
        tipo: str | None = None,
        desde: datetime | None = None,
        hasta: datetime | None = None,
        leida: bool | None = None,
        producto_id: str | None = None,
        estado: str | None = None,
    ) -> tuple[list[puertos.Notificacion], int]:
        filtros = []
        if equipo_destino_id is not None:  # None = API Key de administración
            filtros.append(m.Notificacion.equipo_destino_id == equipo_destino_id)

        if tipo is not None:
            filtros.append(m.Notificacion.tipo == tipo)

        if desde is not None:
            filtros.append(m.Notificacion.creada_at >= desde)

        if hasta is not None:
            filtros.append(m.Notificacion.creada_at <= hasta)

        if leida is True:
            filtros.append(m.Notificacion.leida_at.is_not(None))
        elif leida is False:
            filtros.append(m.Notificacion.leida_at.is_(None))

        if producto_id is not None:
            filtros.append(m.Notificacion.payload["productoId"].astext == producto_id)

        if estado is not None:
            # Mantener la precedencia de calcular_estado en el servicio.
            estado_calculado = case(
                (m.Notificacion.entregada_at.is_not(None), "entregada"),
                (
                    m.Notificacion.publicada_at.is_not(None)
                    & (m.Notificacion.intentos_entrega >= puertos.MAX_INTENTOS_ENTREGA),
                    "entrega_fallida",
                ),
                (m.Notificacion.publicada_at.is_not(None), "publicada"),
                (
                    m.Notificacion.intentos_publicacion >= puertos.MAX_INTENTOS_PUBLICACION,
                    "publicacion_fallida",
                ),
                else_="pendiente_publicacion",
            )
            filtros.append(estado_calculado == estado)

        total = (
            self._s.scalar(select(func.count()).select_from(m.Notificacion).where(*filtros)) or 0
        )

        filas = self._s.scalars(
            select(m.Notificacion)
            .where(*filtros)
            # id como desempate: sin él, filas con la misma creada_at pueden
            # repetirse o saltarse entre páginas.
            .order_by(m.Notificacion.creada_at.desc(), m.Notificacion.id.desc())
            .offset((pagina - 1) * tamano)
            .limit(tamano)
        ).all()

        return [_notificacion_a_dominio(r) for r in filas], total

    def obtener_para_entrega(self, id: UUID) -> puertos.Notificacion | None:
        r = self._s.scalar(
            select(m.Notificacion)
            .where(m.Notificacion.id == id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return None if r is None else _notificacion_a_dominio(r)

    def marcar_entregada(self, id: UUID, ahora: datetime) -> None:
        self._s.execute(
            update(m.Notificacion)
            .where(m.Notificacion.id == id)
            .values(entregada_at=ahora, proximo_intento_entrega_at=None, ultimo_error_entrega=None)
        )

    def registrar_fallo_entrega(
        self, id: UUID, error: str, proximo_intento_at: datetime | None
    ) -> int:
        return self._s.execute(
            update(m.Notificacion)
            .where(m.Notificacion.id == id)
            .values(
                intentos_entrega=m.Notificacion.intentos_entrega + 1,
                ultimo_error_entrega=error,
                proximo_intento_entrega_at=proximo_intento_at,
            )
            .returning(m.Notificacion.intentos_entrega)
        ).scalar_one()

    def obtener_visible(
        self, id: UUID, equipo_destino_id: int | None
    ) -> puertos.Notificacion | None:
        stmt = select(m.Notificacion).where(m.Notificacion.id == id)
        if equipo_destino_id is not None:  # None = API Key de administración
            stmt = stmt.where(m.Notificacion.equipo_destino_id == equipo_destino_id)
        r = self._s.scalar(stmt)
        return None if r is None else _notificacion_a_dominio(r)


def _alerta_a_dominio(r: m.Alerta) -> puertos.Alerta:
    return puertos.Alerta(
        id=r.id,
        tipo=r.tipo,
        clave=r.clave,
        notificacion_id=r.notificacion_id,
        creada_at=r.creada_at,
        expira_at=r.expira_at,
        motivo_resolucion=(
            None if r.motivo_resolucion is None else puertos.ResolucionAlerta(r.motivo_resolucion)
        ),
        cerrada_at=r.cerrada_at,
    )


class AlertaRepo:
    def __init__(self, session: Session) -> None:
        self._s = session

    def crear(self, alerta: puertos.Alerta) -> puertos.Alerta:
        registro = m.Alerta(
            tipo=alerta.tipo,
            clave=alerta.clave,
            notificacion_id=alerta.notificacion_id,
            creada_at=alerta.creada_at,
            expira_at=alerta.expira_at,
            motivo_resolucion=(
                None if alerta.motivo_resolucion is None else str(alerta.motivo_resolucion)
            ),
        )
        try:
            self._s.add(registro)
            self._s.flush()
        except IntegrityError as exc:
            # Otra solicitud activó la misma alerta justo antes (índice único parcial).
            if "unique" not in str(exc.orig).lower():
                raise
            raise ErrorConcurrenciaAlerta("Ya existe una alerta activa concurrente") from exc
        return _alerta_a_dominio(registro)

    def obtener(self, id: int) -> puertos.Alerta | None:
        r = self._s.get(m.Alerta, id)
        return None if r is None else _alerta_a_dominio(r)

    def obtener_activa(self, tipo: str, clave: str, ahora: datetime) -> puertos.Alerta | None:
        stmt = (
            select(m.Alerta)
            .where(
                m.Alerta.tipo == tipo,
                m.Alerta.clave == clave,
                m.Alerta.cerrada_at.is_(None),
                m.Alerta.expira_at > ahora,
            )
            .with_for_update()
        )
        r = self._s.execute(stmt).scalar_one_or_none()
        return None if r is None else _alerta_a_dominio(r)

    def resolver(self, id: int, motivo: puertos.ResolucionAlerta, ahora: datetime) -> None:
        self._s.execute(
            update(m.Alerta)
            .where(m.Alerta.id == id)
            .values(motivo_resolucion=str(motivo), cerrada_at=ahora)
        )

    def expirar_vencidas(
        self, ahora: datetime, tipo: str | None = None, clave: str | None = None
    ) -> list[puertos.Alerta]:
        # Un solo UPDATE ... RETURNING: dos ciclos simultáneos nunca cierran la misma fila.
        stmt = update(m.Alerta).where(m.Alerta.cerrada_at.is_(None), m.Alerta.expira_at <= ahora)
        if tipo is not None:
            stmt = stmt.where(m.Alerta.tipo == tipo)
        if clave is not None:
            stmt = stmt.where(m.Alerta.clave == clave)
        filas = self._s.scalars(
            stmt.values(
                motivo_resolucion=str(puertos.ResolucionAlerta.EXPIRACION), cerrada_at=ahora
            ).returning(m.Alerta)
        ).all()
        return [_alerta_a_dominio(r) for r in filas]

    def obtener_por_notificacion(self, notificacion_id: UUID) -> puertos.Alerta | None:
        r = self._s.scalar(
            select(m.Alerta)
            .where(m.Alerta.notificacion_id == notificacion_id)
            .order_by(m.Alerta.creada_at.desc())
            .limit(1)
        )
        return None if r is None else _alerta_a_dominio(r)


class SqlAlchemyUnitOfWork:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory
        self._session: Session | None = None

    def __enter__(self) -> "SqlAlchemyUnitOfWork":
        session = self._session_factory()
        self._session = session
        self.equipos: puertos.EquipoRepository = EquipoRepo(session)
        self.tipos: puertos.TipoNotificacionRepository = TipoNotificacionRepo(session)
        self.notificaciones: puertos.NotificacionRepository = NotificacionRepo(session)
        self.alertas: puertos.AlertaRepository = AlertaRepo(session)
        self.destinatarios: puertos.DestinatarioRepository = DestinatarioRepo(session)
        self.envios_correo: puertos.EnvioCorreoRepository = EnvioCorreoRepo(session)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None:
                self.rollback()
        finally:
            self._session.close()
            self._session = None

    def commit(self) -> None:
        if self._session is None:
            raise RuntimeError("UnitOfWork no inicializado")
        try:
            self._session.commit()
        except IntegrityError as exc:
            self.rollback()
            if "uq_alertas_activa" in str(exc.orig) or "unique" in str(exc.orig).lower():
                raise ErrorConcurrenciaAlerta("Ya existe una alerta activa concurrente") from exc
            raise

    def rollback(self) -> None:
        if self._session is not None:
            self._session.rollback()

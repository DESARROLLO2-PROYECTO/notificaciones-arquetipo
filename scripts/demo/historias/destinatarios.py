"""Registro y actualización de destinatarios de notificaciones."""

from typing import Any

from scripts.demo.contexto import Contexto, id_de, mensaje_de
from scripts.demo.historias import comun

RUTA = "/notificaciones/destinatarios"
_MENSAJE_422 = "Los datos enviados no cumplen las reglas establecidas. Debe contener: correo, nombre y al menos un tipo de notificación"  # noqa: E501


def hu_13(c: Contexto) -> None:
    s = c.salida
    comun.encabezado(c, "HU-NOT-13 · Registrar un destinatario", "Como servicio con API Key requiero registrar quién recibe las notificaciones de mi equipo.")  # fmt: skip
    corrida = comun.corrida()
    correo = f"inventario-{corrida}@example.com"
    # STOCK_BAJO_PRODUCTO tiene destino Fabricación: un servicio solo registra tipos de su destino.
    cuerpo: dict[str, Any] = {"correo": correo, "nombre": "Operaciones de Inventario", "tipos": ["STOCK_BAJO_INSUMO"]}  # fmt: skip
    existente: Any = None

    if c.toca(1) or c.toca(2):
        s.criterio(1, "Con correo, nombre y tipos válidos se guarda el destinatario: activo, con su rol propietario y fecha.")  # fmt: skip
        r, ok = comun.pedir(c, "inventario", "POST", RUTA, cuerpo, 201, "Destinatario guardado.")
        existente = id_de(r)
        datos = c.sql(f"select d.id, d.nombre, d.activo, e.nombre, d.creado_at, string_agg(t.tipo_codigo, ',') from destinatarios d join equipos e on e.id = d.equipo_id join destinatario_tipos t on t.destinatario_id = d.id where d.email = '{correo}' group by d.id, e.nombre")  # fmt: skip
        if datos:
            s.evidencia("En la base de datos:", [f"id={datos[0][0]}  activo={datos[0][2]}  rol={datos[0][3]}  tipos={datos[0][5]}"])  # fmt: skip
            s.comprobar("Criterio 1", "activo, con rol propietario inventario", datos[0][2] == "t" and datos[0][3] == "inventario")  # fmt: skip
        s.criterio(2, 'Responde HTTP 201 con el id y "Destinatario registrado correctamente".')
        s.comprobar("Criterio 2", "201 con id y mensaje", ok and isinstance(existente, int) and mensaje_de(r) == "Destinatario registrado correctamente")  # fmt: skip
        s.pausa()

    if c.toca(3):
        s.criterio(3, "Un tipo cuyo destino es otro rol: 403 y no se registra nada. La llave de administración puede registrar cualquiera.")  # fmt: skip
        ajeno = {"correo": f"ajeno-{corrida}@example.com", "nombre": "Ajeno", "tipos": ["STOCK_BAJO_INSUMO"]}  # fmt: skip
        r, ok = comun.pedir(c, "fabricacion", "POST", RUTA, ajeno, 403, "Fabricación no administra tipos de Inventario.")  # fmt: skip
        s.comprobar("Criterio 3", 'responde 403 "Acceso denegado"', ok and mensaje_de(r) == "Acceso denegado")  # fmt: skip
        _, ok = comun.pedir(
            c, "notificaciones", "POST", RUTA, ajeno, 201, "Administración sí puede."
        )
        s.comprobar("Criterio 3", "la llave de administración registra cualquier tipo", ok)
        s.pausa()

    if c.toca(4):
        s.criterio(4, "Datos que no cumplen las reglas: 422 con el mensaje de la historia; no se registra.")  # fmt: skip
        base = {**cuerpo, "correo": f"malo-{corrida}@example.com"}
        casos = [
            ("sin correo", RUTA, {k: v for k, v in base.items() if k != "correo"}),
            ("correo mal formado", RUTA, {**base, "correo": "no-es-un-correo"}),
            ("nombre vacío", RUTA, {**base, "nombre": ""}),
            ("tipos vacíos", RUTA, {**base, "tipos": []}),
            ("tipo fuera del catálogo", RUTA, {**base, "tipos": ["OTRO"]}),
        ]
        comun.rechazos(c, "Criterio 4", "inventario", "POST", casos, _MENSAJE_422)
        s.pausa()

    if c.toca(5):
        s.criterio(5, "Un correo ya registrado y activo: 409 con el id del existente.")
        if existente is None:
            existente = id_de(c.api.enviar("POST", RUTA, comun.llave(c, "inventario"), cuerpo))
        r, ok = comun.pedir(c, "inventario", "POST", RUTA, cuerpo, 409, "No se duplica.")
        s.comprobar("Criterio 5", "409 con el id existente", ok and id_de(r) == existente)
        s.comprobar("Criterio 5", 'mensaje "El destinatario ya está registrado"', mensaje_de(r) == "El destinatario ya está registrado")  # fmt: skip
        s.pausa()

    if c.toca(6):
        s.criterio(6, "Sin API Key válida: 401. Ante una falla interna: 500 controlado y sin registro parcial.")  # fmt: skip
        c.curl("POST", RUTA, cuerpo, None)
        r = c.api.enviar("POST", RUTA, None, cuerpo)
        ok = s.respuesta(r, 401, "Sin llave no entra.")
        s.comprobar("Criterio 6", 'responde 401 "Acceso denegado"', ok and mensaje_de(r) == "Acceso denegado")  # fmt: skip
        falla = {**cuerpo, "correo": f"falla-{corrida}@example.com"}
        comun.falla_interna(c, 6, "Falla interna al registrar el destinatario.", "inventario", "POST", RUTA, falla, "No fue posible registrar el destinatario, intente de nuevo")  # fmt: skip
        n = c.sql(f"select count(*) from destinatarios where email = 'falla-{corrida}@example.com'")
        if n:
            s.comprobar("Criterio 6", "no quedó un registro parcial", n[0][0] == "0")


def hu_14(c: Contexto) -> None:
    s = c.salida
    rol = "inventario"
    corrida = comun.corrida()
    comun.encabezado(
        c,
        "HU-NOT-14 · Actualizar un destinatario",
        "Edita los datos y el estado de un destinatario del equipo.",
    )
    alta = c.api.enviar(
        "POST",
        RUTA,
        comun.llave(c, rol),
        {
            "correo": f"hu14-{corrida}@example.com",
            "nombre": "Turno A",
            "tipos": ["STOCK_BAJO_INSUMO"],
        },
    )
    id_ = id_de(alta)
    creado = alta.estado == 201 and isinstance(id_, int)
    s.comprobar("Preparación", "destinatario registrado", creado)
    if not creado:
        return
    ruta = f"{RUTA}/{id_}"

    if c.toca(1):
        s.criterio(1, "PATCH actualiza solo los campos enviados.")
        r, ok = comun.pedir(
            c, rol, "PATCH", ruta, {"nombre": "Turno B"}, 200, "Actualiza el nombre."
        )
        filas = c.sql(
            "select d.nombre, d.activo, t.tipo_codigo from destinatarios d "
            "join destinatario_tipos t on t.destinatario_id = d.id "
            f"where d.id = {id_}"
        )
        s.comprobar(
            "Criterio 1",
            "200 y nombre nuevo con estado y tipos intactos",
            ok
            and mensaje_de(r) == "Destinatario actualizado correctamente"
            and filas == [["Turno B", "t", "STOCK_BAJO_INSUMO"]],
        )
        s.pausa()

    if c.toca(2):
        s.criterio(2, "Desactivar excluye de nuevos correos y reactivar vuelve a incluir.")
        cambios = ((False, "inactivo"), (True, "reactivado"))
        cantidades = []
        for activo, estado in cambios:
            _, ok = comun.pedir(c, rol, "PATCH", ruta, {"activo": activo}, 200, estado)
            producto = f"HU14-{corrida}-{estado}"
            evento = c.api.enviar("POST", comun.RUTA, comun.llave(c, rol), comun.stock(producto))
            filas = c.sql(
                "select count(*) from envios_correo e join notificaciones n on n.id = e.notificacion_id "
                f"where e.destinatario_id = {id_} and n.payload->>'productoId' = '{producto}'"
            )
            cantidades.append(filas if ok and evento.estado == 201 else [])
        s.comprobar(
            "Criterio 2",
            "cero entregas programadas durante la baja y una tras reactivar",
            cantidades == [[["0"]], [["1"]]],
        )
        s.pausa()

    if c.toca(3):
        s.criterio(3, "El destinatario y los tipos deben corresponder al rol de la llave.")
        for actor, cambio in (
            ("fabricacion", {"nombre": "Ajeno"}),
            (rol, {"nombre": "Ajeno", "tipos": ["CONDICION_URGENTE"]}),
        ):
            r, ok = comun.pedir(c, actor, "PATCH", ruta, cambio, 403, "Se rechaza el cambio.")
            s.comprobar(
                "Criterio 3", "403 con Acceso denegado", ok and mensaje_de(r) == "Acceso denegado"
            )
        filas = c.sql(f"select nombre from destinatarios where id = {id_}")
        s.comprobar(
            "Criterio 3",
            "El nombre original se conserva",
            filas == [["Turno B" if c.toca(1) else "Turno A"]],
        )
        s.pausa()

    if c.toca(4):
        s.criterio(4, "Un identificador inexistente responde 404.")
        r, ok = comun.pedir(c, rol, "PATCH", f"{RUTA}/0", {"activo": False}, 404, "No existe.")
        s.comprobar(
            "Criterio 4",
            "404 con el mensaje esperado",
            ok and mensaje_de(r) == "Destinatario no encontrado",
        )
        s.pausa()

    if c.toca(5):
        s.criterio(5, "Datos inválidos responden 422 con el mensaje de la historia.")
        casos: list[tuple[str, str, dict[str, Any] | None]] = [
            ("nombre vacío", ruta, {"nombre": ""}),
            ("nombre demasiado largo", ruta, {"nombre": "x" * 121}),
            ("tipos vacíos", ruta, {"tipos": []}),
            ("tipo fuera del catálogo", ruta, {"tipos": ["OTRO"]}),
            ("activo no booleano", ruta, {"activo": "false"}),
        ]
        comun.rechazos(
            c,
            "Criterio 5",
            rol,
            "PATCH",
            casos,
            "Los datos enviados no cumplen las reglas establecidas",
        )
        s.pausa()

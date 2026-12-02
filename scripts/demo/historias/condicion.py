"""HU-NOT-05: Fabricación reporta una condición urgente."""

from scripts.demo.cola import Escucha
from scripts.demo.contexto import Contexto, id_de, mensaje_de
from scripts.demo.historias import comun

_MENSAJE_422 = "Información de la condición urgente incompleta o inválida"


def hu_05(c: Contexto) -> None:
    s = c.salida
    comun.encabezado(c, "HU-NOT-05 · Reportar una condición urgente", "Como API de Fabricación requiero reportar una condición urgente.")  # fmt: skip
    corrida = comun.corrida()
    codigo = f"HU05-{corrida}"
    cuerpo = comun.condicion(codigo)
    original = ""

    if c.toca(1) or c.toca(2):
        s.criterio(1, "Fabricación envía CONDICION_URGENTE sin alerta activa: se registra la notificación (destino fabricacion) y queda activa la alerta de ese codigoCondicion.")  # fmt: skip
        r, ok = comun.pedir(c, "fabricacion", "POST", comun.RUTA, cuerpo, 201, "Notificación registrada y alerta activa.")  # fmt: skip
        original = str(id_de(r))
        s.comprobar("Criterio 1", "responde 201 con el id", ok and bool(id_de(r)))
        datos = c.sql(f"select n.tipo, d.nombre, a.clave, a.cerrada_at is null, round(extract(epoch from a.expira_at - a.creada_at) / 60) from notificaciones n join equipos d on d.id = n.equipo_destino_id join alertas a on a.notificacion_id = n.id where n.id = '{original}'")  # fmt: skip
        if datos:
            tipo, destino, clave, activa, minutos = datos[0]
            s.evidencia("En la base de datos:", [f"tipo={tipo}  destino={destino}  alerta={clave}  activa={activa}  expira a los {minutos} min"])  # fmt: skip
            s.comprobar("Criterio 1", "destino fabricacion y alerta activa", destino == "fabricacion" and activa == "t")  # fmt: skip
        s.criterio(
            2, 'La respuesta es HTTP 201 con el id y "Notificación registrada correctamente".'
        )
        s.comprobar("Criterio 2", "mensaje de confirmación", mensaje_de(r) == "Notificación registrada correctamente")  # fmt: skip
        s.pausa()
    original = original or comun.crear(c, cuerpo)

    if c.toca(3):
        s.criterio(3, "Si ya hay una alerta activa para el mismo codigoCondicion, no se crea otra: 200, id original y duplicada.")  # fmt: skip
        r, ok = comun.pedir(c, "fabricacion", "POST", comun.RUTA, cuerpo, 200, "No se duplica la alerta.")  # fmt: skip
        s.comprobar("Criterio 3", "devuelve el id original", ok and id_de(r) == original)
        s.comprobar("Criterio 3", "mensaje de alerta ya activa", mensaje_de(r) == "Ya existe una alerta activa para esta condición")  # fmt: skip
        s.pausa()

    if c.toca(4):
        s.criterio(4, "La alerta se resuelve con RESUELTA o al expirar (60 min); si la condición vuelve, se registra una notificación nueva.")  # fmt: skip
        resolver = comun.condicion(codigo, evento="RESUELTA")
        _, ok = comun.pedir(c, "fabricacion", "POST", comun.RUTA, resolver, 200, "Fabricación avisa que se resolvió.")  # fmt: skip
        s.comprobar("Criterio 4", "RESUELTA cierra la alerta", ok)
        r, ok = comun.pedir(c, "fabricacion", "POST", comun.RUTA, cuerpo, 201, "La condición vuelve: notificación nueva.")  # fmt: skip
        s.comprobar("Criterio 4", "se registra otra notificación", ok and id_de(r) != original)
        if c.entorno.disponible:
            s.nota("Para no esperar 60 minutos se adelanta el vencimiento de la alerta en la base.")
            c.sql(f"update alertas set expira_at = now() - interval '1 second' where clave = '{codigo}' and cerrada_at is null")  # fmt: skip
            r2, ok = comun.pedir(c, "fabricacion", "POST", comun.RUTA, cuerpo, 201, "La alerta vencida ya no cuenta.")  # fmt: skip
            s.comprobar("Criterio 4", "tras expirar se registra otra", ok and id_de(r2) != id_de(r))
        s.pausa()

    if c.toca(5):
        s.criterio(5, f'Datos incompletos o con mal formato: 422 "{_MENSAJE_422}" y la lista de campos; no se registra nada.')  # fmt: skip
        base = comun.condicion(f"HU05X-{corrida}")
        casos = [
            (
                "sin codigoCondicion",
                comun.RUTA,
                {k: v for k, v in base.items() if k != "codigoCondicion"},
            ),  # fmt: skip
            ("sin descripcion", comun.RUTA, {k: v for k, v in base.items() if k != "descripcion"}),
            ("código con espacio", comun.RUTA, {**base, "codigoCondicion": "A B"}),
            ("código de 31 caracteres", comun.RUTA, {**base, "codigoCondicion": "A" * 31}),
            ("descripcion de 101 caracteres", comun.RUTA, {**base, "descripcion": "x" * 101}),
        ]
        comun.rechazos(c, "Criterio 5", "fabricacion", "POST", casos, _MENSAJE_422)
        s.pausa()

    if c.toca(6):
        s.criterio(6, "Fabricación decide qué es urgente: no se compara contra un catálogo de condiciones.")  # fmt: skip
        inventada = comun.condicion(f"NUEVA-{corrida}", descripcion="Una condición nunca vista")
        _, ok = comun.pedir(c, "fabricacion", "POST", comun.RUTA, inventada, 201, "Se acepta tal cual.")  # fmt: skip
        s.comprobar("Criterio 6", "un código cualquiera se registra", ok)
        s.pausa()

    if c.toca(7):
        comun.falla_interna(c, 7, 'Ante una falla interna: 500 "No fue posible registrar la notificación, intente de nuevo", sin datos parciales.', "fabricacion", "POST", comun.RUTA, comun.condicion(f"HU05F-{corrida}"), "No fue posible registrar la notificación, intente de nuevo")  # fmt: skip
        n = c.sql(f"select count(*) from notificaciones where payload->>'codigoCondicion' = 'HU05F-{corrida}'")  # fmt: skip
        if n:
            s.comprobar("Criterio 7", "no quedó nada registrado", n[0][0] == "0")

    if c.toca(8):
        s.criterio(8, "La notificación se publica en la cola del destino y queda consultable (la entrega al callback se ve en HU-NOT-17; el correo es HU-NOT-04, aún pendiente).")  # fmt: skip
        escucha = Escucha(c.config.amqp_url)
        motivo = escucha.abrir()
        try:
            nuevo = comun.crear(c, comun.condicion(f"HU05Q-{corrida}"))
            if motivo:
                s.nota(f"No se puede mirar la cola ({motivo}).")
            else:
                mensaje = escucha.esperar("fabricacion", nuevo)
                s.evidencia("Mensaje en la cola de Fabricación:", [str(mensaje)])
                s.comprobar("Criterio 8", "publicada en la cola de fabricacion", mensaje is not None)  # fmt: skip
            r, _ = comun.resumen_listado(c, "fabricacion", comun.consulta({"tipo": "CONDICION_URGENTE"}), "Fabricación puede consultarla.")  # fmt: skip
            s.comprobar("Criterio 8", "aparece en la consulta", any(i.get("id") == nuevo for i in comun.items(r)))  # fmt: skip
        finally:
            escucha.cerrar()
        s.pausa()

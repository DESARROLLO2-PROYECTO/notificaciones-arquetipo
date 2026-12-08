"""HU-NOT-06: Inventario reporta una acumulación de pedidos."""

from scripts.demo.cola import Escucha
from scripts.demo.contexto import Contexto, id_de, mensaje_de
from scripts.demo.historias import comun

_MENSAJE_422 = "Información de pedidos incompleta o inválida"
_DUPLICADA = "Ya existe una alerta activa de acumulación de pedidos"


def _resolver(c: Contexto) -> None:
    """El tipo tiene una sola alerta: se cierra la que quede de otra corrida, sin mostrarlo."""
    c.api.enviar("POST", comun.RUTA, comun.llave(c, "inventario"), comun.pedidos(evento="RESUELTA"))  # fmt: skip


def hu_06(c: Contexto) -> None:
    s = c.salida
    comun.encabezado(c, "HU-NOT-06 · Reportar una acumulación de pedidos", "Como API de Inventario requiero reportar una acumulación de pedidos.")  # fmt: skip
    cuerpo = comun.pedidos()
    _resolver(c)
    original = ""

    if c.toca(1) or c.toca(2):
        s.criterio(1, "Inventario envía ACUMULACION_PEDIDOS sin alerta activa: se registra la notificación (destino inventario) y queda activa la única alerta del tipo.")  # fmt: skip
        r, ok = comun.pedir(c, "inventario", "POST", comun.RUTA, cuerpo, 201, "Notificación registrada y alerta activa.")  # fmt: skip
        original = str(id_de(r))
        s.comprobar("Criterio 1", "responde 201 con el id", ok and bool(id_de(r)))
        datos = c.sql(f"select n.tipo, d.nombre, a.clave, a.cerrada_at is null, round(extract(epoch from a.expira_at - a.creada_at) / 60), n.payload->>'cantidadPedidos', n.payload->>'umbral' from notificaciones n join equipos d on d.id = n.equipo_destino_id join alertas a on a.notificacion_id = n.id where n.id = '{original}'")  # fmt: skip
        if datos:
            tipo, destino, clave, activa, minutos, cantidad, umbral = datos[0]
            s.evidencia("En la base de datos:", [f"tipo={tipo}  destino={destino}  cantidadPedidos={cantidad}  umbral={umbral}", f"alerta={clave} (única del tipo)  activa={activa}  expira a los {minutos} min"])  # fmt: skip
            s.comprobar("Criterio 1", "destino inventario y alerta activa", destino == "inventario" and activa == "t")  # fmt: skip
        s.criterio(
            2, 'La respuesta es HTTP 201 con el id y "Notificación registrada correctamente".'
        )
        s.comprobar("Criterio 2", "mensaje de confirmación", mensaje_de(r) == "Notificación registrada correctamente")  # fmt: skip
        s.pausa()
    original = original or comun.crear(c, cuerpo)

    if c.toca(3):
        s.criterio(3, "Con la alerta activa, un nuevo DETECTADA no registra otra: 200, id original y duplicada.")  # fmt: skip
        otra = comun.pedidos(cantidadPedidos=300)
        r, ok = comun.pedir(c, "inventario", "POST", comun.RUTA, otra, 200, "No se duplica la alerta, aunque cambien las cantidades.")  # fmt: skip
        s.comprobar("Criterio 3", "devuelve el id original", ok and id_de(r) == original)
        s.comprobar("Criterio 3", "mensaje de alerta ya activa", mensaje_de(r) == _DUPLICADA)
        s.pausa()

    if c.toca(4):
        s.criterio(4, "La alerta se resuelve con RESUELTA o REPUESTO, o al expirar (60 min); si la acumulación vuelve, se registra una notificación nueva.")  # fmt: skip
        resolver = comun.pedidos(evento="RESUELTA")
        _, ok = comun.pedir(c, "inventario", "POST", comun.RUTA, resolver, 200, "Inventario avisa que se resolvió.")  # fmt: skip
        s.comprobar("Criterio 4", "RESUELTA cierra la alerta", ok)
        r, ok = comun.pedir(c, "inventario", "POST", comun.RUTA, cuerpo, 201, "La acumulación vuelve: notificación nueva.")  # fmt: skip
        s.comprobar("Criterio 4", "se registra otra notificación", ok and id_de(r) != original)
        if c.entorno.disponible:
            s.nota("Para no esperar 60 minutos se adelanta el vencimiento de la alerta en la base.")
            c.sql("update alertas set expira_at = now() - interval '1 second' where tipo = 'ACUMULACION_PEDIDOS' and cerrada_at is null")  # fmt: skip
            r2, ok = comun.pedir(c, "inventario", "POST", comun.RUTA, cuerpo, 201, "La alerta vencida ya no cuenta.")  # fmt: skip
            s.comprobar("Criterio 4", "tras expirar se registra otra", ok and id_de(r2) != id_de(r))
        s.pausa()

    if c.toca(5):
        s.criterio(5, f'Datos incompletos o con mal formato: 422 "{_MENSAJE_422}" y la lista de campos; no se registra nada.')  # fmt: skip
        sin = comun.pedidos()
        casos = [
            (
                "sin cantidadPedidos",
                comun.RUTA,
                {k: v for k, v in sin.items() if k != "cantidadPedidos"},
            ),  # fmt: skip
            ("sin umbral", comun.RUTA, {k: v for k, v in sin.items() if k != "umbral"}),
            ("cantidad como texto", comun.RUTA, {**sin, "cantidadPedidos": "120"}),
            ("cantidad con decimales", comun.RUTA, {**sin, "cantidadPedidos": 12.5}),
            ("umbral negativo", comun.RUTA, {**sin, "umbral": -1}),
            ("cantidad mayor a 1.000.000", comun.RUTA, {**sin, "cantidadPedidos": 1_000_001}),
        ]
        comun.rechazos(c, "Criterio 5", "inventario", "POST", casos, _MENSAJE_422)
        s.pausa()

    if c.toca(6):
        _resolver(c)
        s.criterio(6, "Inventario decide cuándo hay acumulación: no se compara cantidadPedidos con umbral.")  # fmt: skip
        menor = comun.pedidos(cantidadPedidos=5, umbral=100)
        _, ok = comun.pedir(c, "inventario", "POST", comun.RUTA, menor, 201, "Se acepta aunque la cantidad esté por debajo del umbral.")  # fmt: skip
        s.comprobar("Criterio 6", "se registra con los datos recibidos", ok)
        s.pausa()

    if c.toca(7):
        _resolver(c)
        comun.falla_interna(c, 7, 'Ante una falla interna: 500 "No fue posible registrar la notificación, intente de nuevo", sin datos parciales.', "inventario", "POST", comun.RUTA, comun.pedidos(), "No fue posible registrar la notificación, intente de nuevo")  # fmt: skip

    if c.toca(8):
        _resolver(c)
        s.criterio(8, "La notificación se publica en la cola de Inventario, se programa su correo y queda consultable en el listado y en el detalle.")  # fmt: skip
        escucha = Escucha(c.config.amqp_url)
        motivo = escucha.abrir()
        try:
            nuevo = comun.crear(c, comun.pedidos())
            if motivo:
                s.nota(f"No se puede mirar la cola ({motivo}).")
            else:
                mensaje = escucha.esperar("inventario", nuevo)
                s.evidencia("Mensaje en la cola de Inventario:", [str(mensaje)])
                s.comprobar("Criterio 8", "publicada en la cola de inventario", mensaje is not None)  # fmt: skip
            r, _ = comun.resumen_listado(c, "inventario", comun.consulta({"tipo": "ACUMULACION_PEDIDOS"}), "Inventario puede consultarla.")  # fmt: skip
            s.comprobar("Criterio 8", "aparece en la consulta", any(i.get("id") == nuevo for i in comun.items(r)))  # fmt: skip
            d, ok = comun.pedir(c, "inventario", "GET", f"{comun.RUTA_ESTADO}/{nuevo}", None, 200, "El detalle muestra la alerta y el estado del correo.")  # fmt: skip
            s.comprobar("Criterio 8", "el detalle responde 200", ok)
        finally:
            escucha.cerrar()
        s.pausa()

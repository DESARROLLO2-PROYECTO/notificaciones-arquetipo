"""HU-NOT-03: publicar cada notificación en el broker de mensajes."""

from scripts.demo.cola import Escucha
from scripts.demo.contexto import Contexto
from scripts.demo.historias import comun


def hu_03(c: Contexto) -> None:
    s = c.salida
    comun.encabezado(c, "HU-NOT-03 · Publicar cada notificación en el broker", "Como API de Notificaciones requiero publicar cada notificación registrada.")  # fmt: skip
    if not comun.requiere_local(c, "HU-NOT-03"):
        return
    escucha = Escucha(c.config.amqp_url)
    motivo = escucha.abrir()
    if motivo:
        s.linea(f"   ✗ No se puede mirar la cola: {motivo}. Use --preparar con el compose local.")
        s.registrar("HU-NOT-03", "requiere acceso al broker local", False)
        escucha.cerrar()
        return
    try:
        _criterios(c, escucha, comun.corrida())
    finally:
        escucha.cerrar()


def _criterios(c: Contexto, escucha: Escucha, corrida: str) -> None:
    s = c.salida
    primero = ""
    if c.toca(1) or c.toca(2) or c.toca(4) or c.toca(5):
        s.criterio(1, "La notificación registrada se publica en el broker en máximo 1 minuto, con su id y su tipo.")  # fmt: skip
        cuerpo = comun.stock(f"HU03-A-{corrida}")
        r, _ = comun.pedir(c, "inventario", "POST", comun.RUTA, cuerpo, 201, "Registrada.")
        primero = str(r.cuerpo.get("id")) if isinstance(r.cuerpo, dict) else ""
        mensaje = escucha.esperar("inventario", primero)
        s.evidencia("Mensaje recibido en la cola:", [str(mensaje)])
        s.comprobar("Criterio 1", "el mensaje lleva id y tipo", bool(mensaje) and {"id", "tipo"} <= set(mensaje or {}))  # fmt: skip
        tarda = comun.fila(c, primero, "round(extract(epoch from publicada_at - creada_at)::numeric, 3)")  # fmt: skip
        if tarda and tarda[0]:
            s.evidencia("Tiempo entre registro y publicación:", [f"{tarda[0]} s"])
            s.comprobar("Criterio 1", "publicada en menos de 60 s", float(tarda[0]) <= 60)

    if c.toca(2):
        s.criterio(2, "La clave de ruteo es el destino: cada destino tiene su propia cola.")
        otro = comun.crear(c, comun.stock(f"HU03-B-{corrida}", tipo="STOCK_BAJO_PRODUCTO", nombre="Cadena 3/8"))  # fmt: skip
        en_fab = escucha.esperar("fabricacion", otro)
        en_inv = escucha.esperar("inventario", otro, espera_s=2)
        s.evidencia("STOCK_BAJO_PRODUCTO (destino fabricacion):", [f"cola fabricacion: {'sí' if en_fab else 'no'}", f"cola inventario: {'sí' if en_inv else 'no'}"])  # fmt: skip
        s.comprobar("Criterio 2", "llega solo a la cola de su destino", bool(en_fab) and not en_inv)
        s.pausa()

    if c.toca(3):
        s.criterio(3, "El broker es de uso interno: solo la API y su worker tienen credenciales; los equipos usan API Keys.")  # fmt: skip
        r = c.api.enviar("GET", "/openapi.json", None)
        s.nota("Es un criterio de configuración: las credenciales viven en el .env del servidor.")
        s.comprobar("Criterio 3", "el contrato público no expone nada del broker", "amqp" not in str(r.cuerpo).lower())  # fmt: skip
        s.pausa()

    if c.toca(4):
        s.criterio(4, "Publicada: estado publicada, fecha de publicación, próximo intento de entrega a 5 minutos y log.")  # fmt: skip
        datos = comun.fila(c, primero, "publicada_at, round(extract(epoch from proximo_intento_entrega_at - publicada_at))")  # fmt: skip
        if datos:
            s.evidencia("En la base de datos:", [f"publicada_at={datos[0]}  próximo intento de entrega: +{datos[1]} s"])  # fmt: skip
            s.comprobar("Criterio 4", "tiene fecha de publicación", bool(datos[0]))
            s.comprobar("Criterio 4", "próximo intento a 5 minutos", datos[1] in ("300", ""))
        lineas = comun.registro(c, f"Notificación {primero} publicada correctamente")
        s.evidencia("Registro de la API:", lineas[:1])
        s.comprobar("Criterio 4", "deja el log de publicación", bool(lineas))
        s.pausa()

    if c.toca(5):
        s.criterio(5, "Una notificación ya publicada no se vuelve a enviar.")
        antes = comun.fila(c, primero, "publicada_at")
        comun.ciclo(c, "El ciclo corre otra vez la publicación.")
        escucha.esperar("inventario", "ninguna", espera_s=2)
        veces = escucha.veces("inventario", primero)
        s.evidencia("Copias del mensaje en la cola:", [str(veces)])
        s.comprobar("Criterio 5", "se publicó una sola vez", veces == 1 and antes == comun.fila(c, primero, "publicada_at"))  # fmt: skip
        s.pausa()

    if c.toca(6) or c.toca(7):
        _sin_cola(c, escucha, corrida)
    if c.toca(8):
        _tres_intentos(c, escucha, corrida)


def _apagar_cola(c: Contexto, criterios: str) -> bool:
    s = c.salida
    if not c.parar_bd:
        s.nota(f"Criterios {criterios} omitidos: exigen apagar RabbitMQ (--sin-parar-bd).")
        return False
    s.nota("Falla provocada: se apaga RabbitMQ (docker compose stop rabbitmq).")
    if not c.entorno.parar("rabbitmq"):
        s.nota(f"No se pudo apagar RabbitMQ: criterios {criterios} omitidos.")
        return False
    return True


def _encender_cola(c: Contexto, escucha: Escucha) -> None:
    c.salida.nota("Se vuelve a encender RabbitMQ.")
    vuelve = c.entorno.iniciar("rabbitmq") and escucha.reabrir()
    c.salida.comprobar("Cola", "RabbitMQ volvió a responder", vuelve)


def _envejecer(c: Contexto, *ids: str) -> None:
    c.salida.nota(
        "El ciclo reintenta las de más de 1 minuto: se retrasa la fecha de registro 2 min."
    )
    lista = ", ".join(f"'{i}'" for i in ids)
    c.sql(f"update notificaciones set creada_at = creada_at - interval '2 minutes' where id in ({lista})")  # fmt: skip


def _sin_cola(c: Contexto, escucha: Escucha, corrida: str) -> None:
    s = c.salida
    s.criterio(6, "Cola no disponible: no se descarta; queda pendiente_publicacion con un intento más, el error guardado y el log.")  # fmt: skip
    if not _apagar_cola(c, "6 y 7"):
        s.pausa()
        return
    try:
        r, ok = comun.pedir(c, "inventario", "POST", comun.RUTA, comun.stock(f"HU03-C-{corrida}"), 201, "El emisor no se entera de la caída: la notificación se registra.")  # fmt: skip
        uno = str(r.cuerpo.get("id")) if isinstance(r.cuerpo, dict) else ""
        dos = comun.crear(c, comun.stock(f"HU03-D-{corrida}"))
        datos = comun.fila(c, uno, "intentos_publicacion, publicada_at is null, ultimo_error_publicacion")  # fmt: skip
        if datos:
            s.evidencia("En la base de datos:", [f"intentos={datos[0]}  sin publicar={datos[1]}  error={datos[2][:80]}"])  # fmt: skip
            s.comprobar("Criterio 6", "un intento y el error guardado", ok and datos[0] == "1" and datos[1] == "t" and bool(datos[2]))  # fmt: skip
        lineas = comun.registro(c, f"Cola no disponible, la notificación {uno}")
        s.evidencia("Registro de la API:", lineas[:1])
        s.comprobar("Criterio 6", "deja el log de cola no disponible", bool(lineas))
        listado, _ = comun.resumen_listado(c, "inventario", comun.consulta({"productoId": f"HU03-C-{corrida}"}), "Consultable como pendiente.")  # fmt: skip
        s.comprobar("Criterio 6", "estado pendiente_publicacion", [i.get("estado") for i in comun.items(listado)] == ["pendiente_publicacion"])  # fmt: skip
    finally:
        _encender_cola(c, escucha)
    s.pausa()
    s.criterio(7, "El ciclo reintenta las pendientes (menos de 3 intentos, más de 1 minuto) en orden de registro y sin duplicar.")  # fmt: skip
    _envejecer(c, uno, dos)
    comun.ciclo(c, "El ciclo publica las pendientes.")
    llegaron = bool(escucha.esperar("inventario", uno)) and bool(escucha.esperar("inventario", dos))
    orden = c.sql(f"select id from notificaciones where id in ('{uno}', '{dos}') order by publicada_at")  # fmt: skip
    s.comprobar("Criterio 7", "las dos llegan a la cola", llegaron)
    s.comprobar("Criterio 7", "se publicaron en orden de registro", [f[0] for f in orden] == [uno, dos])  # fmt: skip
    s.pausa()


def _tres_intentos(c: Contexto, escucha: Escucha, corrida: str) -> None:
    s = c.salida
    s.criterio(8, "Tras 3 intentos sin éxito queda publicacion_fallida, con su log, y se conserva consultable.")  # fmt: skip
    if not _apagar_cola(c, "8"):
        s.pausa()
        return
    try:
        producto = f"HU03-E-{corrida}"
        id_ = comun.crear(c, comun.stock(producto))
        _envejecer(c, id_)
        comun.ciclo(c, "Intento 2, con la cola caída.")
        comun.ciclo(c, "Intento 3, con la cola caída.")
        datos = comun.fila(c, id_, "intentos_publicacion")
        lineas = comun.registro(c, f"La notificación {id_} no pudo publicarse tras 3 intentos")
        s.evidencia("Base de datos y registro:", [f"intentos={datos[0] if datos else '?'}", *lineas[:1]])  # fmt: skip
        s.comprobar("Criterio 8", "llegó a 3 intentos y lo dejó en el log", datos == ["3"] and bool(lineas))  # fmt: skip
        listado, _ = comun.resumen_listado(c, "inventario", comun.consulta({"productoId": producto}), "Se conserva para revisión manual.")  # fmt: skip
        s.comprobar("Criterio 8", "estado publicacion_fallida", [i.get("estado") for i in comun.items(listado)] == ["publicacion_fallida"])  # fmt: skip
    finally:
        _encender_cola(c, escucha)
    s.pausa()

"""HU-NOT-17: entregar cada notificación publicada al callback del equipo destino."""

from typing import Any

from scripts.demo.contexto import Contexto
from scripts.demo.historias import comun
from scripts.demo.historias.callbacks import RUTA as RUTA_CALLBACKS
from scripts.demo.historias.callbacks import borrar, desactivar
from scripts.demo.receptor import Receptor

_CABECERAS = ("x-notification-id", "x-timestamp", "x-signature")
_CUERPO = {"id", "tipo", "equipoEmisor", "equipoDestino", "fechaRegistro", "mensaje", "datos"}


def hu_17(c: Contexto) -> None:
    s = c.salida
    comun.encabezado(c, "HU-NOT-17 · Entregar cada notificación al callback del destino", "Como API de Notificaciones requiero entregar cada notificación publicada, sin que el destino consulte.")  # fmt: skip
    if not comun.requiere_local(c, "HU-NOT-17"):
        return
    receptor = Receptor(c.receptor_puerto) if c.receptor_url else None
    if receptor:
        url = f"{str(c.receptor_url).rstrip('/')}/inventario"
        s.nota(f"Callback de Inventario: {url}  →  receptor local en el puerto {receptor.puerto}.")
    else:
        url = c.url_que_falla
        s.nota("Sin --receptor-url no hay a dónde entregar con éxito: se muestran los fallos y la")
        s.nota(f"cola de pendientes contra una dirección que no responde ({url}).")
    ya_corria = c.entorno.corre("worker")
    try:
        if not (ya_corria or c.entorno.iniciar("worker")):
            s.comprobar("HU-NOT-17", "el worker de entregas está corriendo", False)
            return
        s.nota("Las pendientes de otras escenas se aplazan un día para que no se mezclen.")
        c.sql("update notificaciones set proximo_intento_entrega_at = now() + interval '1 day' where entregada_at is null")  # fmt: skip
        borrar(c, "inventario")
        r, ok = comun.pedir(c, "inventario", "PUT", RUTA_CALLBACKS, {"url": url}, 201, "Inventario registra dónde recibe (HU-NOT-16).")  # fmt: skip
        if not ok or not isinstance(r.cuerpo, dict):
            s.comprobar("HU-NOT-17", "se pudo registrar el callback", False)
            return
        s.pausa()
        _criterios(c, receptor, str(r.cuerpo.get("secreto")), comun.corrida())
    finally:
        desactivar(c, "inventario")
        if not ya_corria:
            c.entorno.parar("worker")
        if receptor:
            receptor.cerrar()


def _intentos(c: Contexto, id_: str) -> str:
    datos = comun.fila(c, id_, "intentos_entrega")
    return datos[0] if datos else ""


def _entregada(c: Contexto, id_: str) -> bool:
    return comun.fila(c, id_, "entregada_at is not null") == ["t"]


def _vencer(c: Contexto, id_: str) -> None:
    c.salida.nota("Para no esperar 5 minutos se adelanta el próximo intento en la base.")
    c.sql(f"update notificaciones set proximo_intento_entrega_at = now() where id = '{id_}'")


def _estado(c: Contexto, producto: str) -> list[Any]:
    return [
        i.get("estado") for i in comun.items(comun.listar(c, "inventario", productoId=producto))
    ]


def _criterios(c: Contexto, receptor: Receptor | None, secreto: str, corrida: str) -> None:
    s = c.salida
    entregada = ""
    sin_receptor = (
        "Omitido: necesita --receptor-url (una URL https pública hacia el receptor local)."
    )

    if c.toca(1) or c.toca(2) or c.toca(7):
        s.criterio(1, "El worker lee la cola del destino y hace POST al callback con el cuerpo de la notificación y las cabeceras X-Notification-Id, X-Timestamp y X-Signature (HMAC SHA-256).")  # fmt: skip
        if receptor is None:
            s.nota(sin_receptor)
        else:
            producto = f"HU17-A-{corrida}"
            r, _ = comun.pedir(c, "inventario", "POST", comun.RUTA, comun.stock(producto), 201, "Inventario reporta stock bajo.")  # fmt: skip
            entregada = str(r.cuerpo.get("id")) if isinstance(r.cuerpo, dict) else ""
            comun.esperar(lambda: bool(receptor.de(entregada)))
            recibidas = receptor.de(entregada)
            s.comprobar("Criterio 1", "el destino recibió el POST", bool(recibidas))
            if recibidas:
                recibida = recibidas[0]
                s.evidencia("Lo que recibió el destino:", [*(f"{k}: {recibida.cabeceras.get(k)}" for k in _CABECERAS), recibida.cuerpo.decode()])  # fmt: skip
                s.comprobar("Criterio 1", "el cuerpo trae todos los campos", _CUERPO <= set(recibida.json()))  # fmt: skip
                s.comprobar("Criterio 1", "la firma HMAC se verifica con el secreto del callback", recibida.firma_valida(secreto))  # fmt: skip
            s.criterio(2, 'Con respuesta 2xx: estado entregada, fecha de entrega y log "Notificación <id> entregada correctamente".')  # fmt: skip
            comun.esperar(lambda: _entregada(c, entregada))
            lineas = comun.registro(
                c, f"Notificación {entregada} entregada correctamente", "worker"
            )
            s.evidencia("Registro del worker:", lineas[:1])
            s.comprobar("Criterio 2", "estado entregada", _estado(c, producto) == ["entregada"])
            s.comprobar("Criterio 2", "deja el log de entrega", bool(lineas))
        s.pausa()

    if c.toca(3) or c.toca(4) or c.toca(5):
        _fallos(c, receptor, corrida)
    if c.toca(6):
        entregada = _sin_callback(c, receptor, corrida) or entregada

    if c.toca(7):
        s.criterio(7, "Una notificación entregada no se reenvía.")
        if receptor is None or not entregada:
            s.nota(sin_receptor)
        else:
            antes = len(receptor.de(entregada))
            _vencer(c, entregada)
            comun.ciclo(c, "El ciclo corre de nuevo las entregas.")
            s.comprobar("Criterio 7", f"el destino la sigue habiendo recibido {antes} vez", len(receptor.de(entregada)) == antes)  # fmt: skip
        s.pausa()

    if c.toca(8):
        s.criterio(8, "POST /notificaciones responde sin esperar la entrega: un destino lento o caído no afecta al emisor.")  # fmt: skip
        c.api.enviar("PATCH", RUTA_CALLBACKS, comun.llave(c, "inventario"), {"activo": True})
        if receptor:
            receptor.codigo, receptor.demora_s = 200, 6.0
            s.nota("El destino ahora tarda 6 segundos en responder.")
        r, ok = comun.pedir(c, "inventario", "POST", comun.RUTA, comun.stock(f"HU17-L-{corrida}"), 201, "Responde de inmediato.")  # fmt: skip
        lenta = str(r.cuerpo.get("id")) if isinstance(r.cuerpo, dict) else ""
        s.comprobar(
            "Criterio 8", f"201 en {r.ms:.0f} ms, sin esperar al destino", ok and r.ms < 3000
        )
        if receptor:
            s.comprobar("Criterio 8", "la entrega termina después, en el worker", comun.esperar(lambda: _entregada(c, lenta), 25))  # fmt: skip
            receptor.demora_s = 0.0
        else:
            comun.esperar(lambda: _intentos(c, lenta) == "1", 25)
        s.pausa()


def _fallos(c: Contexto, receptor: Receptor | None, corrida: str) -> None:
    s = c.salida
    producto = f"HU17-F-{corrida}"
    s.criterio(3, 'Si el destino falla: la notificación sigue publicada, suma un intento, próximo intento a 5 min y log "No fue posible entregar...".')  # fmt: skip
    if receptor:
        receptor.codigo = 500
        s.nota("El destino ahora responde 500.")
    r, _ = comun.pedir(c, "inventario", "POST", comun.RUTA, comun.stock(producto), 201, "El emisor recibe 201 igual.")  # fmt: skip
    id_ = str(r.cuerpo.get("id")) if isinstance(r.cuerpo, dict) else ""
    comun.esperar(lambda: _intentos(c, id_) == "1", 25)
    datos = comun.fila(c, id_, "intentos_entrega, ultimo_error_entrega, round(extract(epoch from proximo_intento_entrega_at - now()) / 60)")  # fmt: skip
    lineas = comun.registro(c, f"No fue posible entregar la notificación {id_}", "worker")
    s.evidencia("Base de datos y registro del worker:", [f"intentos={datos[0]}  error={datos[1]}  próximo intento en ~{datos[2]} min" if datos else "?", *lineas[:1]])  # fmt: skip
    s.comprobar("Criterio 3", "un intento, con el motivo guardado", bool(datos) and datos[0] == "1" and bool(datos[1]))  # fmt: skip
    s.comprobar("Criterio 3", "sigue publicada y deja el log", _estado(c, producto) == ["publicada"] and bool(lineas))  # fmt: skip
    s.pausa()

    s.criterio(4, "El ciclo reintenta las vencidas con menos de 3 intentos, con el mismo id.")
    _vencer(c, id_)
    comun.ciclo(c, "Segundo intento, desde el ciclo.")
    comun.esperar(lambda: _intentos(c, id_) == "2", 25)
    s.comprobar("Criterio 4", "van 2 intentos", _intentos(c, id_) == "2")
    if receptor:
        s.comprobar("Criterio 4", "el destino recibió el mismo id las dos veces", len(receptor.de(id_)) == 2)  # fmt: skip
    s.pausa()

    s.criterio(5, 'Al tercer intento fallido: entrega_fallida, log "no entregada tras 3 intentos" y se conserva consultable.')  # fmt: skip
    _vencer(c, id_)
    comun.ciclo(c, "Tercer y último intento.")
    comun.esperar(lambda: _intentos(c, id_) == "3", 25)
    lineas = comun.registro(c, f"Notificación {id_} no entregada tras 3 intentos")
    s.evidencia("Registro de la API:", lineas[:1])
    listado, _ = comun.resumen_listado(c, "inventario", comun.consulta({"productoId": producto, "estado": "entrega_fallida"}), "El equipo la puede obtener por consulta.")  # fmt: skip
    s.comprobar("Criterio 5", "estado entrega_fallida y consultable", [i.get("id") for i in comun.items(listado)] == [id_])  # fmt: skip
    s.comprobar("Criterio 5", "deja el log del último intento", bool(lineas))
    s.pausa()


def _sin_callback(c: Contexto, receptor: Receptor | None, corrida: str) -> str:
    """Devuelve el id de la notificación si terminó entregada."""
    s = c.salida
    s.criterio(6, "Sin callback activo: queda publicada sin contar intentos y se entrega cuando el destino lo reactive.")  # fmt: skip
    comun.pedir(c, "inventario", "PATCH", RUTA_CALLBACKS, {"activo": False}, 200, "Inventario desactiva su callback.")  # fmt: skip
    id_ = comun.crear(c, comun.stock(f"HU17-S-{corrida}"))
    texto = f"sin callback, la notificación {id_}"
    comun.esperar(lambda: bool(comun.registro(c, texto, "worker")))
    lineas = comun.registro(c, texto, "worker")
    s.evidencia("Registro del worker:", lineas[:1])
    s.comprobar("Criterio 6", "deja el log y no cuenta intentos", bool(lineas) and _intentos(c, id_) == "0")  # fmt: skip
    if receptor is None:
        s.nota("La entrega al reactivar necesita --receptor-url.")
        s.pausa()
        return ""
    receptor.codigo = 200
    comun.pedir(c, "inventario", "PATCH", RUTA_CALLBACKS, {"activo": True}, 200, "Lo reactiva.")
    _vencer(c, id_)
    comun.ciclo(c, "El ciclo entrega la que estaba esperando.")
    ok = comun.esperar(lambda: _entregada(c, id_))
    s.comprobar("Criterio 6", "se entrega al reactivar el callback", ok and bool(receptor.de(id_)))
    s.pausa()
    return id_

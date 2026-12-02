"""HU-NOT-16: administrar la URL donde cada equipo recibe sus notificaciones."""

from typing import Any

from scripts.demo.contexto import Contexto, mensaje_de
from scripts.demo.historias import comun

RUTA = "/notificaciones/callbacks"
_MENSAJE_URL = "La URL del callback no es válida: debe ser una dirección https pública"
_SIN_CALLBACK = "El equipo no tiene un callback registrado"


def _secreto(r: Any) -> str:
    return str(r.cuerpo.get("secreto") or "") if isinstance(r.cuerpo, dict) else ""


def borrar(c: Contexto, rol: str) -> None:
    c.sql(
        f"delete from callbacks where equipo_id = (select id from equipos where nombre = '{rol}')"
    )


def desactivar(c: Contexto, rol: str) -> None:
    c.api.enviar("PATCH", RUTA, comun.llave(c, rol), {"activo": False})


def hu_16(c: Contexto) -> None:
    s = c.salida
    comun.encabezado(c, "HU-NOT-16 · Administrar la URL del callback", "Como servicio con API Key requiero administrar la URL donde mi equipo recibe las notificaciones.")  # fmt: skip
    corrida = comun.corrida()
    if c.entorno.disponible:
        s.nota("Se borran los callbacks locales de Inventario y Fabricación para partir de cero.")
        borrar(c, "inventario")
        borrar(c, "fabricacion")
    try:
        _criterios(c, corrida)
    finally:
        desactivar(c, "inventario")
        desactivar(c, "fabricacion")
        s.nota("Limpieza: los callbacks de la demo quedan desactivados (no se les envía nada).")


def _criterios(c: Contexto, corrida: str) -> None:
    s = c.salida
    url = f"https://example.com/inventario/{corrida}"
    nueva = f"https://example.com/inventario/v2/{corrida}"
    secreto = ""

    if c.toca(1) or c.toca(2):
        s.criterio(1, "Con una url https pública se guarda un único callback por rol, activo y con su fecha.")  # fmt: skip
        r, ok = comun.pedir(c, "inventario", "PUT", RUTA, {"url": url}, 201, "Callback registrado.")
        secreto = _secreto(r)
        s.comprobar("Criterio 1", "se guardó el callback", ok)
        s.criterio(2, "La primera vez responde 201 con un secreto de al menos 32 caracteres, que se muestra una sola vez.")  # fmt: skip
        s.comprobar("Criterio 2", "secreto de 32 o más caracteres", len(secreto) >= 32)
        s.comprobar("Criterio 2", 'mensaje "Callback registrado correctamente"', mensaje_de(r) == "Callback registrado correctamente")  # fmt: skip
        s.pausa()
    else:
        secreto = _secreto(c.api.enviar("PUT", RUTA, comun.llave(c, "inventario"), {"url": url}))

    if c.toca(3):
        s.criterio(3, "Cambiar la url conserva el secreto (200); solo con regenerarSecreto se entrega uno nuevo.")  # fmt: skip
        r, ok = comun.pedir(
            c, "inventario", "PUT", RUTA, {"url": nueva}, 200, "Se actualiza la url."
        )
        s.comprobar("Criterio 3", "200 sin devolver el secreto", ok and not _secreto(r))
        r, ok = comun.pedir(c, "inventario", "PUT", RUTA, {"url": nueva, "regenerarSecreto": True}, 200, "Secreto nuevo; el anterior deja de valer.")  # fmt: skip
        s.comprobar("Criterio 3", "devuelve un secreto distinto", ok and _secreto(r) not in ("", secreto))  # fmt: skip
        s.pausa()

    if c.toca(4):
        s.criterio(4, "No https, localhost, IP privada, nombre que no resuelve o demasiado larga: 422 y no se guarda.")  # fmt: skip
        casos = [
            (descripcion, RUTA, {"url": mala})
            for descripcion, mala in (
                ("sin https", "http://example.com/hook"),
                ("localhost", "https://localhost/hook"),
                ("IP de loopback", "https://127.0.0.1/hook"),
                ("IP privada", "https://10.0.0.5/hook"),
                ("IP de metadatos de la nube", "https://169.254.169.254/latest"),
                ("nombre que no resuelve", f"https://no-existe-{corrida}.invalid/hook"),
                ("más de 2048 caracteres", "https://example.com/" + "a" * 2048),
            )
        ]
        comun.rechazos(c, "Criterio 4", "inventario", "PUT", casos, _MENSAJE_URL)
        s.pausa()

    if c.toca(5):
        s.criterio(5, "La llave de administración debe indicar el rol; con otra llave el campo se ignora y se usa el rol de la llave.")  # fmt: skip
        _, ok = comun.pedir(c, "notificaciones", "PUT", RUTA, {"url": url}, 422, "Administración sin rol: falta decir de quién.")  # fmt: skip
        s.comprobar("Criterio 5", "administración sin rol recibe 422", ok)
        con_rol = {"url": f"https://example.com/fabricacion/{corrida}", "rol": "fabricacion"}
        _, ok = comun.pedir(c, "notificaciones", "PUT", RUTA, con_rol, 201 if c.entorno.disponible else 200, "Registra el de Fabricación.")  # fmt: skip
        s.comprobar("Criterio 5", "administración registra el callback de un rol", ok)
        intruso = {"url": f"https://example.com/intruso/{corrida}", "rol": "fabricacion"}
        comun.pedir(c, "inventario", "PUT", RUTA, intruso, 200, "El campo rol se ignora: cambia el de Inventario.")  # fmt: skip
        r = c.api.enviar("GET", f"{RUTA}?rol=fabricacion", comun.llave(c, "notificaciones"))
        intacta = isinstance(r.cuerpo, dict) and "intruso" not in str(r.cuerpo.get("url"))
        s.comprobar("Criterio 5", "Inventario no pudo tocar el callback de Fabricación", intacta)
        s.pausa()

    if c.toca(6):
        s.criterio(6, "GET devuelve url, activo y fecha, nunca el secreto; sin callback registrado: 404.")  # fmt: skip
        r, ok = comun.pedir(c, "inventario", "GET", RUTA, None, 200, "Sin el secreto.")
        s.comprobar("Criterio 6", "devuelve url y activo, sin secreto", ok and "secreto" not in (r.cuerpo or {}))  # fmt: skip
        if c.entorno.disponible:
            borrar(c, "fabricacion")
            r, ok = comun.pedir(c, "fabricacion", "GET", RUTA, None, 404, "Rol sin callback.")
            s.comprobar(
                "Criterio 6", f'404 "{_SIN_CALLBACK}"', ok and mensaje_de(r) == _SIN_CALLBACK
            )
        s.pausa()

    if c.toca(7):
        s.criterio(7, "Con activo en falso se desactiva sin borrar; con verdadero se reactiva (las pendientes se entregan, ver HU-NOT-17).")  # fmt: skip
        r, ok = comun.pedir(c, "inventario", "PATCH", RUTA, {"activo": False}, 200, "Desactivado.")
        s.comprobar("Criterio 7", 'mensaje "Callback desactivado"', ok and mensaje_de(r) == "Callback desactivado")  # fmt: skip
        r = c.api.enviar("GET", RUTA, comun.llave(c, "inventario"))
        s.comprobar("Criterio 7", "sigue registrado, inactivo", isinstance(r.cuerpo, dict) and r.cuerpo.get("activo") is False)  # fmt: skip
        _, ok = comun.pedir(c, "inventario", "PATCH", RUTA, {"activo": True}, 200, "Reactivado.")
        s.comprobar("Criterio 7", "se reactiva", ok)
        s.pausa()

    if c.toca(8):
        s.criterio(8, "Sin API Key válida: 401. Ante una falla interna: 500 controlado.")
        c.curl("GET", RUTA, None, None)
        r = c.api.enviar("GET", RUTA, None)
        ok = s.respuesta(r, 401, "Sin llave no entra.")
        s.comprobar("Criterio 8", 'responde 401 "Acceso denegado"', ok and mensaje_de(r) == "Acceso denegado")  # fmt: skip
        comun.falla_interna(c, 8, "Falla interna al procesar el callback.", "inventario", "PUT", RUTA, {"url": url}, "No fue posible procesar el callback, intente de nuevo")  # fmt: skip

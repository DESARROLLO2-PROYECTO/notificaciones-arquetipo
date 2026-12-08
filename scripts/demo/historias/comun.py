"""Utilidades que comparten las historias de los Sprints 2 y 3."""

import re
import time
import uuid
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlencode

from scripts.demo.contexto import Contexto, campos_de, id_de, mensaje_de
from scripts.demo.salida import Respuesta

RUTA = "/notificaciones"
RUTA_ESTADO = "/notificaciones/estado"
VAR_INVENTARIO = "DEMO_LLAVE_INVENTARIO"
VAR_FABRICACION = "DEMO_LLAVE_FABRICACION"
VAR_ADMIN = "DEMO_LLAVE_ADMIN"


def corrida() -> str:
    """Sufijo único para que cada ejecución use sus propios datos."""
    return f"{time.strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"


def llave(c: Contexto, rol: str) -> str:
    return c.config.llaves[rol]


def stock(producto: str, tipo: str = "STOCK_BAJO_INSUMO", **cambios: Any) -> dict[str, Any]:
    cuerpo: dict[str, Any] = {
        "tipo": tipo,
        "evento": "DETECTADA",
        "productoId": producto,
        "nombre": "Acero inoxidable 304",
        "stockActual": 4,
        "stockMinimo": 10,
    }
    return {**cuerpo, **cambios}


def condicion(codigo: str, **cambios: Any) -> dict[str, Any]:
    cuerpo: dict[str, Any] = {
        "tipo": "CONDICION_URGENTE",
        "evento": "DETECTADA",
        "codigoCondicion": codigo,
        "descripcion": "Sierra principal detenida",
    }
    return {**cuerpo, **cambios}


def pedidos(**cambios: Any) -> dict[str, Any]:
    cuerpo: dict[str, Any] = {
        "tipo": "ACUMULACION_PEDIDOS",
        "evento": "DETECTADA",
        "cantidadPedidos": 120,
        "umbral": 100,
    }
    return {**cuerpo, **cambios}


def crear(c: Contexto, cuerpo: dict[str, Any]) -> str:
    """Reporta el evento sin mostrarlo: prepara datos para un criterio."""
    rol = "fabricacion" if cuerpo["tipo"] == "CONDICION_URGENTE" else "inventario"
    r = c.api.enviar("POST", RUTA, llave(c, rol), cuerpo)
    return str(id_de(r))


def consulta(filtros: dict[str, Any]) -> str:
    return f"{RUTA_ESTADO}?{urlencode(filtros)}" if filtros else RUTA_ESTADO


def items(r: Respuesta) -> list[dict[str, Any]]:
    return list(r.cuerpo.get("items", [])) if isinstance(r.cuerpo, dict) else []


def listar(c: Contexto, rol: str, **filtros: Any) -> Respuesta:
    return c.api.enviar("GET", consulta(filtros), llave(c, rol))


def pedir(
    c: Contexto,
    rol: str,
    metodo: str,
    ruta: str,
    cuerpo: dict[str, Any] | None,
    esperado: int,
    significado: str,
) -> tuple[Respuesta, bool]:
    """Petición visible (curl, respuesta y qué significa) con la llave de un rol."""
    nombre, variable = {
        "inventario": ("Inventario", VAR_INVENTARIO),
        "fabricacion": ("Fabricación", VAR_FABRICACION),
        "notificaciones": ("Administración", VAR_ADMIN),
    }[rol]
    return c.http(nombre, metodo, ruta, cuerpo, llave(c, rol), variable, esperado, significado)


def resumen_listado(c: Contexto, rol: str, ruta: str, significado: str) -> tuple[Respuesta, bool]:
    """GET del listado mostrando una línea por notificación, no el JSON completo."""
    s = c.salida
    c.curl("GET", ruta, None, VAR_ADMIN if rol == "notificaciones" else f"DEMO_LLAVE_{rol.upper()}")
    r = c.api.enviar("GET", ruta, llave(c, rol))
    cuerpo = r.cuerpo if isinstance(r.cuerpo, dict) else {}
    s.linea(f"   ◀ {r.estado}  ({r.ms:.0f} ms)")
    totales = {k: v for k, v in cuerpo.items() if k != "items"}
    s.linea("     " + "  ·  ".join(f"{k}: {v}" for k, v in totales.items()))
    for i in items(r)[:5]:
        clave = i.get("productoId") or i.get("codigoCondicion") or ""
        if "cantidadPedidos" in i:
            clave = f"{i['cantidadPedidos']} pedidos (umbral {i['umbral']})"
        s.linea(f"     - {i.get('tipo')}  {clave}  destino={i.get('destino')}  estado={i.get('estado')}  leida={i.get('leida')}")  # fmt: skip
    if len(items(r)) > 5:
        s.linea(f"     ... y {len(items(r)) - 5} más")
    s.linea(f"   → {significado}")
    return r, r.estado == 200


def rechazos(
    c: Contexto,
    criterio: str,
    rol: str,
    metodo: str,
    casos: Sequence[tuple[str, str, dict[str, Any] | None]],
    mensaje: str,
) -> None:
    """Varias solicitudes mal formadas: una línea por caso. El primero muestra su curl."""
    s = c.salida
    primero = casos[0]
    c.curl(metodo, primero[1], primero[2], f"DEMO_LLAVE_{rol.upper()}")
    for descripcion, ruta, cuerpo in casos:
        r = c.api.enviar(metodo, ruta, llave(c, rol), cuerpo)
        campos = ", ".join(campos_de(r))
        s.linea(f"   ◀ {r.estado}  {descripcion}" + (f"  [{campos}]" if campos else ""))
        s.comprobar(criterio, f"{descripcion}: 422 con el mensaje esperado", r.estado == 422 and mensaje_de(r) == mensaje)  # fmt: skip
    s.linea(f'   → Mensaje: "{mensaje}"')


def falla_interna(
    c: Contexto,
    criterio: int,
    texto: str,
    rol: str,
    metodo: str,
    ruta: str,
    cuerpo: dict[str, Any] | None,
    mensaje: str,
) -> None:
    """Apaga la base de datos un momento y comprueba el 500 controlado."""
    s = c.salida
    s.criterio(criterio, texto)
    if not (c.entorno.disponible and c.parar_bd):
        s.nota("Escena omitida: provocar la falla exige apagar la base de datos del compose local.")
        s.pausa()
        return
    s.nota("Falla provocada: se apaga la base de datos un momento (docker compose stop db).")
    if not c.entorno.parar_bd():
        s.comprobar(f"Criterio {criterio}", "se pudo apagar la base de datos", False)
        return
    try:
        r, ok = pedir(c, rol, metodo, ruta, cuerpo, 500, "El consumidor recibe un mensaje controlado, sin detalles internos.")  # fmt: skip
        s.comprobar(f"Criterio {criterio}", f'responde 500 con "{mensaje}"', ok and mensaje_de(r) == mensaje)  # fmt: skip
    finally:
        s.nota("Se vuelve a encender la base de datos (docker compose start db).")
        vuelve = c.entorno.iniciar_bd()
    s.comprobar(f"Criterio {criterio}", "la base de datos volvió a responder", vuelve)
    s.pausa()


def ciclo(c: Contexto, significado: str) -> bool:
    _, ok = pedir(c, "notificaciones", "POST", "/notificaciones/ciclo", None, 200, significado)
    return ok


def fila(c: Contexto, id_: str, columnas: str) -> list[str]:
    filas = c.sql(f"select {columnas} from notificaciones where id = '{id_}'")
    return filas[0] if filas else []


def registro(c: Contexto, texto: str, servicio: str = "api") -> list[str]:
    """Líneas del registro del servicio que contienen el texto, sin prefijos."""
    lineas = [x for x in c.entorno.registros(servicio).splitlines() if texto in x]
    lineas = [re.sub(r"^\S+\s+\|\s*", "", x) for x in lineas]
    return [re.sub(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ \w+ \S+ ", "", x)[:150] for x in lineas]


def esperar(condicion_: Callable[[], bool], espera_s: float = 20.0) -> bool:
    limite = time.monotonic() + espera_s
    while True:
        if condicion_():
            return True
        if time.monotonic() >= limite:
            return False
        time.sleep(0.3)


def requiere_local(c: Contexto, historia: str) -> bool:
    if c.entorno.disponible:
        return True
    c.salida.linea("   ✗ Esta historia muestra evidencia en la base de datos y en los registros:")
    c.salida.linea("     necesita el docker compose local (docker compose up --build -d).")
    c.salida.registrar(historia, "requiere el docker compose local", False)
    return False


def encabezado(c: Contexto, titulo: str, enunciado: str) -> None:
    c.salida.titulo(titulo)
    c.salida.nota(enunciado)

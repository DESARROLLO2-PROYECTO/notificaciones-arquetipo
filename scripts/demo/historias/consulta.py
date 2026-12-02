"""HU-NOT-07 y HU-NOT-08: consultar y filtrar el listado de notificaciones."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from scripts.demo.contexto import Contexto, mensaje_de
from scripts.demo.historias import comun

_INVALIDA = "Solicitud inválida: verifique los parámetros enviados"
_SIN_REGISTROS = "No hay notificaciones registradas"
_SIN_FILTRO = "No hay notificaciones que cumplan el filtro"
_CAMPOS = {"id", "tipo", "destino", "mensaje", "fechaRegistro", "estado", "leida"}


def _cuerpo(r: Any) -> dict[str, Any]:
    return r.cuerpo if isinstance(r.cuerpo, dict) else {}


def hu_07(c: Contexto) -> None:
    s = c.salida
    comun.encabezado(c, "HU-NOT-07 · Consultar el listado de notificaciones", "Como consumidor con API Key requiero consultar las alertas registradas para mi equipo.")  # fmt: skip
    corrida = comun.corrida()

    if c.toca(7):
        s.criterio(7, f'Sin notificaciones para el rol: 200 con items vacío, totales en 0 y "{_SIN_REGISTROS}".')  # fmt: skip
        if _cuerpo(comun.listar(c, "fabricacion")).get("total") == 0:
            r, _ = comun.resumen_listado(
                c, "fabricacion", comun.RUTA_ESTADO, "Todavía no hay nada."
            )
            cuerpo = _cuerpo(r)
            s.comprobar("Criterio 7", "listado vacío con su mensaje", cuerpo.get("items") == [] and cuerpo.get("total") == 0 and cuerpo.get("totalPaginas") == 0 and mensaje_de(r) == _SIN_REGISTROS)  # fmt: skip
        else:
            s.nota("Omitido: Fabricación ya tiene notificaciones (use --vaciar para verlo).")
        s.pausa()

    comun.crear(c, comun.stock(f"HU07-A-{corrida}"))
    comun.crear(
        c, comun.stock(f"HU07-B-{corrida}", tipo="STOCK_BAJO_PRODUCTO", nombre="Cadena 3/8")
    )
    comun.crear(c, comun.condicion(f"HU07-C-{corrida}"))

    if c.toca(1) or c.toca(2):
        s.criterio(1, "GET /notificaciones/estado responde 200 con items (más reciente primero), pagina, tamano, totalPaginas y total.")  # fmt: skip
        r, ok = comun.resumen_listado(c, "inventario", comun.RUTA_ESTADO, "Listado de Inventario.")
        fechas = [i.get("fechaRegistro", "") for i in comun.items(r)]
        s.comprobar("Criterio 1", "200 con la estructura de página", ok and {"items", "pagina", "tamano", "totalPaginas", "total"} <= set(_cuerpo(r)))  # fmt: skip
        s.comprobar("Criterio 1", "ordenado de la más reciente a la más antigua", fechas == sorted(fechas, reverse=True))  # fmt: skip
        s.criterio(2, "Cada elemento trae id, tipo, destino, mensaje, fecha, estado, leida y los datos de su tipo.")  # fmt: skip
        primero = comun.items(r)[0] if comun.items(r) else {}
        s.evidencia("Primer elemento:", [f"{k}: {v}" for k, v in primero.items()])
        s.comprobar("Criterio 2", "campos comunes y propios del tipo", _CAMPOS <= set(primero) and "productoId" in primero)  # fmt: skip
        s.pausa()

    if c.toca(3):
        s.criterio(
            3, "Por defecto: página 1 de 20; con pagina y tamano (hasta 100) devuelve lo pedido."
        )
        r = comun.listar(c, "notificaciones")
        s.comprobar("Criterio 3", "sin parámetros: pagina 1, tamano 20", _cuerpo(r).get("pagina") == 1 and _cuerpo(r).get("tamano") == 20)  # fmt: skip
        r, _ = comun.resumen_listado(c, "notificaciones", comun.consulta({"pagina": 2, "tamano": 1}), "Segunda página de a una.")  # fmt: skip
        s.comprobar("Criterio 3", "respeta pagina=2 y tamano=1", _cuerpo(r).get("pagina") == 2 and len(comun.items(r)) == 1)  # fmt: skip
        s.pausa()

    if c.toca(4):
        s.criterio(4, "Una página de hasta 100 notificaciones responde en máximo 2 segundos.")
        total = _cuerpo(comun.listar(c, "inventario")).get("total", 0)
        faltan = max(0, 100 - total)
        s.nota(f"Se registran {faltan} notificaciones más para llenar una página de 100.")
        cuerpos = [comun.stock(f"HU07-P{i}-{corrida}") for i in range(faltan)]
        with ThreadPoolExecutor(max_workers=max(1, min(c.hilos, 10))) as hilos:
            list(hilos.map(lambda x: comun.crear(c, x), cuerpos))
        r, _ = comun.resumen_listado(
            c, "inventario", comun.consulta({"tamano": 100}), "Página llena."
        )
        s.comprobar("Criterio 4", f"100 elementos en {r.ms:.0f} ms (máximo 2000)", len(comun.items(r)) == 100 and r.ms <= 2000)  # fmt: skip
        s.pausa()

    if c.toca(5):
        s.criterio(5, "Una notificación nueva aparece al volver a consultar, con su estado actual.")
        antes = _cuerpo(comun.listar(c, "inventario")).get("total", 0)
        nueva = comun.crear(c, comun.stock(f"HU07-N-{corrida}"))
        r, _ = comun.resumen_listado(c, "inventario", comun.consulta({"tamano": 3}), "Se consulta otra vez.")  # fmt: skip
        s.comprobar("Criterio 5", "la nueva encabeza el listado y el total sube en 1", bool(comun.items(r)) and comun.items(r)[0].get("id") == nueva and _cuerpo(r).get("total") == antes + 1)  # fmt: skip
        s.pausa()

    if c.toca(6):
        s.criterio(
            6, "Un rol que no es de administración solo ve las notificaciones dirigidas a él."
        )
        for rol in ("inventario", "fabricacion"):
            destinos = {i.get("destino") for i in comun.items(comun.listar(c, rol, tamano=100))}
            s.evidencia(f"Destinos que ve {rol}:", [", ".join(sorted(map(str, destinos)))])
            s.comprobar("Criterio 6", f"{rol} solo ve su destino", destinos == {rol})
        por_rol = [
            _cuerpo(comun.listar(c, rol)).get("total", 0) for rol in ("inventario", "fabricacion")
        ]
        r, _ = comun.resumen_listado(c, "notificaciones", comun.consulta({"tamano": 3}), "Administración ve todos los destinos.")  # fmt: skip
        s.evidencia("Totales:", [f"inventario {por_rol[0]}  +  fabricacion {por_rol[1]}  =  administración {_cuerpo(r).get('total')}"])  # fmt: skip
        s.comprobar("Criterio 6", "administración ve la suma de los dos destinos", _cuerpo(r).get("total") == sum(por_rol))  # fmt: skip
        s.pausa()

    if c.toca(8):
        s.criterio(8, f'pagina o tamano inválidos: 422 "{_INVALIDA}".')
        casos = [(f"{k}={v}", comun.consulta({k: v}), None) for k, v in (("pagina", 0), ("pagina", "abc"), ("tamano", 0), ("tamano", 101))]  # fmt: skip
        comun.rechazos(c, "Criterio 8", "inventario", "GET", casos, _INVALIDA)
        s.pausa()

    if c.toca(9):
        s.criterio(9, 'Sin API Key o con una inválida: 401 "Acceso denegado", sin información.')
        for descripcion, valor in (("sin llave", None), ("llave inventada", "x" * 43)):
            c.curl("GET", comun.RUTA_ESTADO, None, None)
            r = c.api.enviar("GET", comun.RUTA_ESTADO, valor)
            ok = s.respuesta(r, 401, descripcion)
            s.comprobar("Criterio 9", f"{descripcion}: 401 sin items", ok and mensaje_de(r) == "Acceso denegado" and "items" not in _cuerpo(r))  # fmt: skip
        s.pausa()

    if c.toca(10):
        comun.falla_interna(c, 10, 'Ante una falla técnica: 500 "No fue posible consultar las notificaciones, intente de nuevo".', "inventario", "GET", comun.RUTA_ESTADO, None, "No fue posible consultar las notificaciones, intente de nuevo")  # fmt: skip


def hu_08(c: Contexto) -> None:
    s = c.salida
    comun.encabezado(c, "HU-NOT-08 · Filtrar el listado de notificaciones", "Como consumidor con API Key requiero filtrar el listado para encontrar rápido las alertas.")  # fmt: skip
    corrida = comun.corrida()
    producto = f"HU08-A-{corrida}"
    uno = comun.crear(c, comun.stock(producto))
    comun.crear(c, comun.stock(f"HU08-B-{corrida}"))
    comun.crear(c, comun.condicion(f"HU08-C-{corrida}"))
    propia = comun.items(comun.listar(c, "inventario", productoId=producto))
    estado = propia[0].get("estado") if propia else "publicada"
    fecha = str(propia[0].get("fechaRegistro")) if propia else ""
    ahora = datetime.now(UTC) + timedelta(minutes=1)
    hasta = ahora.strftime("%Y-%m-%dT%H:%M:%SZ")

    def ids(filtros: dict[str, Any]) -> list[str]:
        return [str(i.get("id")) for i in comun.items(comun.listar(c, "inventario", **filtros))]

    if c.toca(1):
        s.criterio(1, "Filtros opcionales tipo, estado, desde, hasta, productoId y leida: solo devuelve lo que cumple.")  # fmt: skip
        r, _ = comun.resumen_listado(c, "inventario", comun.consulta({"productoId": producto}), "Por artículo.")  # fmt: skip
        s.comprobar("Criterio 1", "productoId devuelve solo ese artículo", [i.get("id") for i in comun.items(r)] == [uno])  # fmt: skip
        r, _ = comun.resumen_listado(c, "inventario", comun.consulta({"tipo": "STOCK_BAJO_INSUMO", "tamano": 3}), "Por tipo.")  # fmt: skip
        s.comprobar("Criterio 1", "tipo devuelve solo ese tipo", {i.get("tipo") for i in comun.items(r)} == {"STOCK_BAJO_INSUMO"})  # fmt: skip
        r, _ = comun.resumen_listado(c, "inventario", comun.consulta({"estado": estado, "tamano": 3}), "Por estado.")  # fmt: skip
        s.comprobar("Criterio 1", f"estado={estado} devuelve solo ese estado", {i.get("estado") for i in comun.items(r)} == {estado})  # fmt: skip
        rango = {"desde": fecha, "hasta": hasta}
        r, _ = comun.resumen_listado(c, "inventario", comun.consulta({**rango, "tamano": 3}), "Por rango de fechas (inclusivo).")  # fmt: skip
        s.comprobar("Criterio 1", "desde y hasta incluyen el límite inferior", uno in ids({**rango, "tamano": 100}))  # fmt: skip
        s.comprobar("Criterio 1", "leida=false incluye la no leída", ids({"productoId": producto, "leida": "false"}) == [uno])  # fmt: skip
        if c.entorno.disponible:
            s.nota(
                "Marcar como leída es HU-NOT-10 (pendiente): para probar el filtro se marca en la base."
            )
            c.sql(f"update notificaciones set leida_at = now() where id = '{uno}'")
            s.comprobar("Criterio 1", "leida=true la encuentra y leida=false ya no", ids({"productoId": producto, "leida": "true"}) == [uno] and ids({"productoId": producto, "leida": "false"}) == [])  # fmt: skip
        s.pausa()

    if c.toca(2):
        s.criterio(
            2, "Varios filtros se combinan y los totales se calculan sobre el resultado filtrado."
        )
        r, _ = comun.resumen_listado(c, "inventario", comun.consulta({"tipo": "STOCK_BAJO_INSUMO", "productoId": producto}), "Tipo y artículo.")  # fmt: skip
        s.comprobar("Criterio 2", "total 1 y una sola página", _cuerpo(r).get("total") == 1 and _cuerpo(r).get("totalPaginas") == 1)  # fmt: skip
        s.comprobar("Criterio 2", "si uno no se cumple, no hay resultados", ids({"tipo": "STOCK_BAJO_PRODUCTO", "productoId": producto}) == [])  # fmt: skip
        s.pausa()

    if c.toca(3):
        s.criterio(3, f'Sin coincidencias: 200 con items vacío y "{_SIN_FILTRO}".')
        r, ok = comun.resumen_listado(c, "inventario", comun.consulta({"productoId": "NO-EXISTE"}), "Nada coincide.")  # fmt: skip
        s.comprobar("Criterio 3", "200, vacío y con su mensaje", ok and comun.items(r) == [] and _cuerpo(r).get("total") == 0 and mensaje_de(r) == _SIN_FILTRO)  # fmt: skip
        s.pausa()

    if c.toca(4):
        s.criterio(
            4, "Los filtros no saltan permisos: filtrar un tipo de otro destino devuelve vacío."
        )
        r, ok = comun.resumen_listado(c, "inventario", comun.consulta({"tipo": "CONDICION_URGENTE"}), "Inventario pide alertas de Fabricación.")  # fmt: skip
        s.comprobar("Criterio 4", "200 con items vacío", ok and comun.items(r) == [])
        s.pausa()

    if c.toca(5):
        s.criterio(5, f'Un filtro inválido: 422 "{_INVALIDA}".')
        casos = [
            (descripcion, comun.consulta(filtros), None)
            for descripcion, filtros in (
                ("tipo desconocido", {"tipo": "OTRO"}),
                ("estado desconocido", {"estado": "perdida"}),
                ("fecha sin hora ni zona", {"desde": "2026-12-01"}),
                (
                    "desde posterior a hasta",
                    {"desde": "2026-12-02T00:00:00Z", "hasta": "2026-12-01T00:00:00Z"},
                ),
                ("productoId con espacios", {"productoId": "A B"}),
                ("leida no booleano", {"leida": "quizas"}),
            )
        ]
        comun.rechazos(c, "Criterio 5", "inventario", "GET", casos, _INVALIDA)
        s.pausa()

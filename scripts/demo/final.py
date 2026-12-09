"""Demo de la presentación final: el recorrido completo contra la API desplegada.

Muestra, en orden, los flujos del servicio con peticiones reales: seguridad (HU-NOT-11 y 12),
destinatarios (HU-NOT-13 a 15), stock bajo con decimales (HU-NOT-01), cola y entrega por webhook
(HU-NOT-03 y 17), correo real por Brevo (HU-NOT-04), condición urgente (HU-NOT-05), acumulación
de pedidos (HU-NOT-06), consulta (HU-NOT-07 a 10) y resolución (HU-NOT-02).

    export DEMO_LLAVE_INVENTARIO=...      # obligatoria
    export DEMO_LLAVE_FABRICACION=...     # obligatoria
    export DEMO_LLAVE_ADMIN=...           # opcional: rol notificaciones, registra el correo
    uv run python -m scripts.demo.final --correo pruebas@ejemplo.com

Las llaves se leen del entorno y nunca se imprimen. Cada ejecución usa un producto y una condición
nuevos (DEMO-<hora>), así que no toca alertas reales; la acumulación de pedidos solo se resuelve si
la creó esta demo. Al final deja el destinatario de correo como estaba (lo desactiva si lo creó).
Ojo: en producción las notificaciones llegan de verdad al callback de Inventario y Fabricación y a
los correos suscritos a STOCK_BAJO_INSUMO; avise a esos equipos antes de correrla.
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

URL_PRODUCCION = "https://3-147-227-180.sslip.io"
TIPO_STOCK = "STOCK_BAJO_INSUMO"
_CAMPOS = (
    "id", "mensaje", "duplicada", "estado", "stockActual", "stockMinimo", "leida", "fechaLectura",
    "fechaPublicacion", "fechaEntrega", "intentosEntrega", "correos", "alerta", "total",
)  # fmt: skip


@dataclass(frozen=True)
class Llaves:
    inventario: str
    fabricacion: str
    admin: str | None = None


@dataclass
class _Destinatario:
    """El destinatario de correo que usa la demo y cómo estaba antes, para dejarlo igual."""

    id: int
    creado: bool
    tipos_antes: list[str] = field(default_factory=list)
    activo_antes: bool = True


class DemoFinal:
    def __init__(
        self,
        cliente: httpx.Client,
        llaves: Llaves,
        correo: str | None,
        *,
        pausar: bool = True,
        escribir: Callable[[str], None] = print,
        leer: Callable[[str], str] = input,
        dormir: Callable[[float], None] | None = None,
        sufijo: str | None = None,
    ) -> None:
        self._c = cliente
        self._llaves = llaves
        self._correo = correo
        self._pausar = pausar
        self._escribir = escribir
        self._leer = leer
        self._dormir = dormir or time.sleep
        self._sufijo = sufijo or datetime.now().strftime("%H%M%S")
        self.fallas: list[str] = []
        self._destinatario: _Destinatario | None = None

    # --- salida ---------------------------------------------------------------------------

    def _escena(self, titulo: str, historias: str) -> None:
        if self._pausar:
            self._leer("\n[Enter para continuar] ")
        self._escribir(f"\n=== {titulo}  ({historias}) ===")

    def _pedir(
        self,
        metodo: str,
        ruta: str,
        llave: str | None,
        esperado: int | tuple[int, ...],
        cuerpo: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        nota: str = "",
    ) -> httpx.Response:
        cabeceras = {"X-API-Key": llave} if llave else {}
        inicio = time.perf_counter()
        r = self._c.request(metodo, ruta, json=cuerpo, params=params, headers=cabeceras)
        ms = (time.perf_counter() - inicio) * 1000
        esperados = esperado if isinstance(esperado, tuple) else (esperado,)
        ok = r.status_code in esperados
        marca = "OK " if ok else "MAL"
        self._escribir(f"[{marca}] {metodo} {ruta}  ->  {r.status_code} ({ms:.0f} ms)  {nota}")
        if cuerpo is not None:
            self._escribir(f"      envía: {json.dumps(cuerpo, ensure_ascii=False)}")
        resumen = self._resumen(r)
        if resumen:
            self._escribir(f"      recibe: {resumen}")
        if not ok:
            self.fallas.append(f"{metodo} {ruta}: {r.status_code}, se esperaba {esperados}")
        return r

    @staticmethod
    def _resumen(r: httpx.Response) -> str:
        try:
            datos = r.json()
        except ValueError:
            return ""
        if isinstance(datos, dict):
            datos = {k: v for k, v in datos.items() if k in _CAMPOS} or datos
        return json.dumps(datos, ensure_ascii=False)[:400]

    # --- escenas --------------------------------------------------------------------------

    def ejecutar(self) -> bool:
        try:
            self._servicio()
            self._seguridad()
            self._registrar_correo()
            id_stock = self._stock_bajo()
            self._entrega_y_correo(id_stock)
            id_condicion, creo_pedidos = self._fabricacion_y_pedidos()
            self._consultas(id_stock)
            self._resolver(creo_pedidos)
        finally:
            self._restaurar_correo()
        self._escribir("\n=== Resultado ===")
        if self.fallas:
            for f in self.fallas:
                self._escribir(f"  MAL: {f}")
        else:
            self._escribir("  Todos los pasos respondieron lo esperado.")
        self._escribir("  Siguiente: abrir Grafana (Notificaciones · Servicio) y ver este tráfico.")
        return not self.fallas

    def _servicio(self) -> None:
        self._escena("El servicio está arriba", "despliegue")
        self._pedir("GET", "/health", None, 200)

    def _seguridad(self) -> None:
        self._escena("Seguridad: API Key y rol", "HU-NOT-11 y 12")
        stock = self._cuerpo_stock("DETECTADA", 4)
        self._pedir("POST", "/notificaciones", None, 401, stock, nota="sin llave")
        self._pedir(
            "POST", "/notificaciones", self._llaves.fabricacion, 403, stock,
            nota="Fabricación no emite stock de insumos",
        )  # fmt: skip
        invalido = {**stock, "stockActual": -3}
        self._pedir(
            "POST", "/notificaciones", self._llaves.inventario, 422, invalido,
            nota="datos inválidos",
        )  # fmt: skip

    def _registrar_correo(self) -> None:
        self._escena("Destinatario de correo", "HU-NOT-13 y 15")
        if not self._correo:
            self._escribir("  (sin --correo: se omite el correo real)")
            return
        llave = self._llaves.admin or self._llaves.inventario
        cuerpo = {"correo": self._correo, "nombre": "Demo final", "tipos": [TIPO_STOCK]}
        r = self._pedir("POST", "/notificaciones/destinatarios", llave, (201, 409), cuerpo)
        if r.status_code == 201:
            self._destinatario = _Destinatario(id=r.json()["id"], creado=True)
        else:
            self._reusar_destinatario(llave)
        self._pedir("GET", "/notificaciones/destinatarios", llave, 200, params={"tamano": 5})

    def _reusar_destinatario(self, llave: str) -> None:
        """El correo ya estaba registrado: se suscribe al tipo y al final se deja como estaba."""
        r = self._c.get("/notificaciones/destinatarios", headers={"X-API-Key": llave},
                        params={"tamano": 100})  # fmt: skip
        items = r.json().get("items", []) if r.status_code == 200 else []
        previo = next((d for d in items if d.get("correo") == self._correo), None)
        if previo is None:
            self.fallas.append("el correo ya existe, pero no aparece en el listado de esta llave")
            return
        self._destinatario = _Destinatario(
            id=previo["id"], creado=False, tipos_antes=list(previo["tipos"]),
            activo_antes=bool(previo["activo"]),
        )  # fmt: skip
        tipos = sorted({*previo["tipos"], TIPO_STOCK})
        self._pedir(
            "PATCH", f"/notificaciones/destinatarios/{previo['id']}", llave, 200,
            {"tipos": tipos, "activo": True}, nota="ya existía: se suscribe al tipo",
        )  # fmt: skip

    def _stock_bajo(self) -> str | None:
        self._escena("Inventario reporta stock bajo, con decimales", "HU-NOT-01")
        cuerpo = self._cuerpo_stock("DETECTADA", 4.123456)
        r = self._pedir("POST", "/notificaciones", self._llaves.inventario, 201, cuerpo)
        self._pedir(
            "POST", "/notificaciones", self._llaves.inventario, 200, cuerpo,
            nota="mismo evento: no se duplica",
        )  # fmt: skip
        return r.json().get("id") if r.status_code == 201 else None

    def _entrega_y_correo(self, id_stock: str | None) -> None:
        self._escena("Cola, webhook y correo", "HU-NOT-03, 17 y 04")
        if id_stock is None:
            return
        detalle: dict[str, Any] = {}
        for _ in range(10):  # el correo sale después de responder; se espera hasta ~20 s
            self._dormir(2)
            r = self._c.get(f"/notificaciones/estado/{id_stock}",
                            headers={"X-API-Key": self._llaves.inventario})  # fmt: skip
            detalle = r.json() if r.status_code == 200 else {}
            correos = detalle.get("correos") or []
            if detalle.get("fechaPublicacion") and (
                not self._destinatario or any(c.get("fechaEnvio") or c.get("fallido")
                                              for c in correos)
            ):  # fmt: skip
                break
        self._pedir("GET", f"/notificaciones/estado/{id_stock}", self._llaves.inventario, 200)
        if not detalle.get("fechaPublicacion"):
            self.fallas.append("la notificación no se publicó en la cola")
        entrega = detalle.get("fechaEntrega")
        self._escribir(
            f"  Webhook: {'entregada ' + entrega if entrega else 'pendiente'}"
            f" (intentos: {detalle.get('intentosEntrega', 0)})"
        )
        if self._destinatario:
            mio: dict[str, Any] = next(
                (c for c in detalle.get("correos") or [] if c.get("correo") == self._correo), {}
            )
            if mio.get("fechaEnvio"):
                self._escribir(f"  Correo a {self._correo}: enviado {mio['fechaEnvio']}")
            else:
                self._escribir(
                    f"  Correo a {self._correo}: sin enviar (intentos: {mio.get('intentos', 0)}, "
                    f"fallido: {bool(mio.get('fallido'))}); revisar las variables de Brevo"
                )
                self.fallas.append("el correo de la demo no aparece como enviado")

    def _fabricacion_y_pedidos(self) -> tuple[str | None, bool]:
        self._escena("Condición urgente y acumulación de pedidos", "HU-NOT-05 y 06")
        r = self._pedir("POST", "/notificaciones", self._llaves.fabricacion, 201,
                        self._cuerpo_condicion("DETECTADA"))  # fmt: skip
        id_condicion = r.json().get("id") if r.status_code == 201 else None
        pedidos = {"tipo": "ACUMULACION_PEDIDOS", "evento": "DETECTADA",
                   "cantidadPedidos": 120, "umbral": 100}  # fmt: skip
        r = self._pedir(
            "POST", "/notificaciones", self._llaves.inventario, (200, 201), pedidos,
            nota="200 si ya había una alerta activa",
        )  # fmt: skip
        return id_condicion, r.status_code == 201

    def _consultas(self, id_stock: str | None) -> None:
        self._escena("Consultar, filtrar, ver el detalle y marcar como leída", "HU-NOT-07 a 10")
        llave = self._llaves.inventario
        self._pedir(
            "GET", "/notificaciones/estado", llave, 200,
            params={"tipo": TIPO_STOCK, "productoId": self._producto, "tamano": 5},
        )  # fmt: skip
        if id_stock is None:
            return
        ruta = f"/notificaciones/estado/{id_stock}/leida"
        self._pedir("PATCH", ruta, llave, 200)
        primera = self._fecha_lectura(id_stock)
        self._pedir("PATCH", ruta, llave, 200, nota="otra vez: conserva la fecha")
        segunda = self._fecha_lectura(id_stock)
        self._escribir(f"  Fecha de lectura: {primera} y después {segunda}")
        if primera is None or primera != segunda:
            self.fallas.append("la fecha de lectura no se guardó o cambió al repetir")
        self._pedir(
            "GET", f"/notificaciones/estado/{id_stock}", self._llaves.fabricacion, 404,
            nota="otro equipo no la ve",
        )  # fmt: skip

    def _fecha_lectura(self, id_notificacion: str) -> str | None:
        r = self._c.get(f"/notificaciones/estado/{id_notificacion}",
                        headers={"X-API-Key": self._llaves.inventario})  # fmt: skip
        return r.json().get("fechaLectura") if r.status_code == 200 else None

    def _resolver(self, creo_pedidos: bool) -> None:
        self._escena("El emisor resuelve sus alertas", "HU-NOT-02")
        self._pedir("POST", "/notificaciones", self._llaves.inventario, 200,
                    self._cuerpo_stock("REPUESTO", 40))  # fmt: skip
        self._pedir("POST", "/notificaciones", self._llaves.fabricacion, 200,
                    self._cuerpo_condicion("RESUELTA"))  # fmt: skip
        if creo_pedidos:
            pedidos = {"tipo": "ACUMULACION_PEDIDOS", "evento": "RESUELTA",
                       "cantidadPedidos": 40, "umbral": 100}  # fmt: skip
            self._pedir("POST", "/notificaciones", self._llaves.inventario, 200, pedidos)
        else:
            self._escribir("  La acumulación no la creó esta demo: se deja como estaba.")

    def _restaurar_correo(self) -> None:
        d = self._destinatario
        if d is None:
            return
        self._escena("Dejar el destinatario como estaba", "HU-NOT-14")
        llave = self._llaves.admin or self._llaves.inventario
        cuerpo: dict[str, Any] = (
            {"activo": False} if d.creado else {"tipos": d.tipos_antes, "activo": d.activo_antes}
        )
        self._pedir("PATCH", f"/notificaciones/destinatarios/{d.id}", llave, 200, cuerpo)
        self._destinatario = None

    # --- datos ----------------------------------------------------------------------------

    @property
    def _producto(self) -> str:
        return f"DEMO-{self._sufijo}"

    def _cuerpo_stock(self, evento: str, stock: float) -> dict[str, Any]:
        return {"tipo": TIPO_STOCK, "evento": evento, "productoId": self._producto,
                "nombre": "Acero para sierras (demo final)", "stockActual": stock,
                "stockMinimo": 10}  # fmt: skip

    def _cuerpo_condicion(self, evento: str) -> dict[str, Any]:
        return {"tipo": "CONDICION_URGENTE", "evento": evento,
                "codigoCondicion": f"DEMO-LINEA-{self._sufijo}",
                "descripcion": "Línea de afilado detenida (demo final)"}  # fmt: skip


def _puerto(texto: str) -> int:
    puerto = int(texto)
    if not 1 <= puerto <= 65535:
        raise argparse.ArgumentTypeError("el puerto debe estar entre 1 y 65535")
    return puerto


def url_api(puerto_local: int | None) -> str:
    """Solo dos destinos posibles: producción o la API local (no acepta URLs arbitrarias)."""
    return URL_PRODUCCION if puerto_local is None else f"http://localhost:{puerto_local}"


def main(argv: Sequence[str] | None = None, cliente: httpx.Client | None = None) -> int:
    parser = argparse.ArgumentParser(description="Demo de la presentación final")
    parser.add_argument(
        "--local",
        type=_puerto,
        metavar="PUERTO",
        help="Ensayo contra la API en http://localhost:PUERTO en lugar de producción",
    )
    parser.add_argument(
        "--correo",
        default=os.environ.get("DEMO_CORREO"),
        help="Correo que recibe la notificación real (variable DEMO_CORREO)",
    )
    parser.add_argument("--sin-pausas", action="store_true", help="No espera Enter entre escenas")
    args = parser.parse_args(argv)
    inventario = os.environ.get("DEMO_LLAVE_INVENTARIO")
    fabricacion = os.environ.get("DEMO_LLAVE_FABRICACION")
    if not inventario or not fabricacion:
        print(
            "Faltan DEMO_LLAVE_INVENTARIO y DEMO_LLAVE_FABRICACION en el entorno.", file=sys.stderr
        )
        return 2
    llaves = Llaves(inventario, fabricacion, os.environ.get("DEMO_LLAVE_ADMIN") or None)
    with cliente or httpx.Client(base_url=url_api(args.local), timeout=15) as c:
        demo = DemoFinal(c, llaves, args.correo, pausar=not args.sin_pausas)
        return 0 if demo.ejecutar() else 1


if __name__ == "__main__":
    raise SystemExit(main())

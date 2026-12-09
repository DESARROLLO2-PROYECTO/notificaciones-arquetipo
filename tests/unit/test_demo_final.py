"""Demo de la presentación final contra una API simulada (sin red ni Docker)."""

import json
from typing import Any

import httpx
import pytest

from scripts.demo import final
from scripts.demo.final import DemoFinal, Llaves

INV, FAB, ADMIN = "llave-inv", "llave-fab", "llave-admin"
CORREO = "pruebas@example.com"


class ApiFalsa:
    """Responde como la API real a las peticiones que hace la demo."""

    def __init__(
        self,
        correo_existente: dict[str, Any] | None = None,
        pedidos_activa: bool = False,
        correo_enviado: bool = True,
        lectura_cambia: bool = False,
    ) -> None:
        self.destinatarios: dict[int, dict[str, Any]] = {}
        if correo_existente:
            self.destinatarios[correo_existente["id"]] = dict(correo_existente)
        self.alertas: set[str] = {"pedidos"} if pedidos_activa else set()
        self.correo_enviado = correo_enviado
        self.lectura_cambia = lectura_cambia
        self.lecturas = 0
        self.peticiones: list[tuple[str, str, Any]] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        cuerpo = json.loads(req.content) if req.content else None
        self.peticiones.append((req.method, req.url.path, cuerpo))
        llave = req.headers.get("X-API-Key")
        ruta, metodo = req.url.path, req.method
        if ruta == "/health":
            return httpx.Response(200, json={"status": "UP"})
        if llave is None:
            return httpx.Response(401, json={"mensaje": "Acceso denegado"})
        if ruta == "/notificaciones" and metodo == "POST":
            return self._notificacion(llave, cuerpo)
        if ruta == "/notificaciones/destinatarios":
            return self._destinatarios(metodo, cuerpo)
        if ruta.startswith("/notificaciones/destinatarios/"):
            id_ = int(ruta.rsplit("/", 1)[1])
            self.destinatarios[id_].update(cuerpo)
            return httpx.Response(200, json={"mensaje": "Destinatario actualizado correctamente"})
        if ruta == "/notificaciones/estado":
            return httpx.Response(200, json={"total": 1, "items": []})
        if ruta.endswith("/leida"):
            self.lecturas += 1
            return httpx.Response(200, json={"mensaje": "Notificación marcada como leída"})
        if ruta.startswith("/notificaciones/estado/"):
            return self._detalle(llave)
        return httpx.Response(404)

    def _notificacion(self, llave: str, c: dict[str, Any]) -> httpx.Response:
        tipo, evento = c["tipo"], c["evento"]
        if tipo == "STOCK_BAJO_INSUMO" and llave != INV:
            return httpx.Response(403, json={"mensaje": "Acceso denegado"})
        if c.get("stockActual", 0) < 0:
            return httpx.Response(422, json={"mensaje": "Datos inválidos"})
        claves = {"STOCK_BAJO_INSUMO": "stock", "CONDICION_URGENTE": "condicion"}
        clave = claves.get(tipo, "pedidos")
        if evento in ("REPUESTO", "RESUELTA"):
            self.alertas.discard(clave)
            return httpx.Response(200, json={"mensaje": "Alerta resuelta correctamente"})
        if clave in self.alertas:
            return httpx.Response(200, json={"id": f"id-{clave}", "duplicada": True})
        self.alertas.add(clave)
        return httpx.Response(201, json={"id": f"id-{clave}", "mensaje": "Registrada"})

    def _destinatarios(self, metodo: str, c: dict[str, Any] | None) -> httpx.Response:
        if metodo == "GET":
            items = list(self.destinatarios.values())
            return httpx.Response(200, json={"total": len(items), "items": items})
        assert c is not None
        if any(d["correo"] == c["correo"] for d in self.destinatarios.values()):
            return httpx.Response(409, json={"mensaje": "Correo activo ya registrado"})
        self.destinatarios[7] = {"id": 7, **c, "activo": True}
        return httpx.Response(201, json={"id": 7})

    def _detalle(self, llave: str) -> httpx.Response:
        if llave == FAB:
            return httpx.Response(404, json={"mensaje": "Notificación no encontrada"})
        envio = "2026-12-09T15:00:00Z" if self.correo_enviado else None
        lectura = None
        if self.lecturas:
            lectura = f"2026-12-09T15:0{self.lecturas if self.lectura_cambia else 1}:00Z"
        return httpx.Response(200, json={
            "id": "id-stock", "fechaPublicacion": "2026-12-09T15:00:00Z",
            "fechaEntrega": "2026-12-09T15:00:01Z", "intentosEntrega": 1, "fechaLectura": lectura,
            "correos": [{"correo": CORREO, "fechaEnvio": envio, "intentos": 1, "fallido": False}],
        })  # fmt: skip


def _demo(api: ApiFalsa, correo: str | None = CORREO, admin: str | None = ADMIN):
    lineas: list[str] = []
    esperas: list[float] = []
    cliente = httpx.Client(base_url="http://api", transport=httpx.MockTransport(api))
    demo = DemoFinal(
        cliente, Llaves(INV, FAB, admin), correo, pausar=False,
        escribir=lineas.append, dormir=esperas.append, sufijo="120000",
    )  # fmt: skip
    return demo, lineas, esperas


def test_el_recorrido_completo_sale_bien_y_deja_el_correo_desactivado():
    api = ApiFalsa()
    demo, lineas, esperas = _demo(api)

    assert demo.ejecutar() is True
    assert demo.fallas == []
    assert api.destinatarios[7]["activo"] is False  # lo creó la demo: queda desactivado
    assert api.alertas == set()  # resolvió todo lo que abrió
    assert esperas  # esperó al correo, que sale después de responder
    texto = "\n".join(lineas)
    assert "Todos los pasos respondieron lo esperado." in texto
    assert f"Correo a {CORREO}: enviado" in texto
    assert INV not in texto and FAB not in texto and ADMIN not in texto  # nunca imprime llaves


def test_si_el_correo_ya_existia_lo_deja_como_estaba():
    previo = {"id": 3, "correo": CORREO, "nombre": "JJ", "tipos": ["CONDICION_URGENTE"],
              "activo": False}  # fmt: skip
    api = ApiFalsa(correo_existente=previo)
    demo, _, _ = _demo(api)

    assert demo.ejecutar() is True
    patches = [c for m, r, c in api.peticiones if m == "PATCH" and r.endswith("/3")]
    assert patches[0] == {"tipos": ["CONDICION_URGENTE", "STOCK_BAJO_INSUMO"], "activo": True}
    assert patches[-1] == {"tipos": ["CONDICION_URGENTE"], "activo": False}


def test_no_resuelve_una_acumulacion_que_no_creo():
    api = ApiFalsa(pedidos_activa=True)
    demo, lineas, _ = _demo(api)

    assert demo.ejecutar() is True
    assert "pedidos" in api.alertas
    assert any("no la creó esta demo" in linea for linea in lineas)


def test_sin_correo_omite_el_paso_y_sin_llave_admin_usa_la_de_inventario():
    api = ApiFalsa()
    demo, lineas, _ = _demo(api, correo=None, admin=None)

    assert demo.ejecutar() is True
    assert api.destinatarios == {}
    assert any("se omite el correo real" in linea for linea in lineas)


def test_reporta_las_fallas_sin_detenerse():
    api = ApiFalsa(correo_enviado=False, lectura_cambia=True)
    demo, lineas, _ = _demo(api)

    assert demo.ejecutar() is False
    assert "el correo de la demo no aparece como enviado" in demo.fallas
    assert "la fecha de lectura no se guardó o cambió al repetir" in demo.fallas
    assert api.destinatarios[7]["activo"] is False  # limpia aunque algo falle
    assert any(linea.startswith("  MAL:") for linea in lineas)


def test_main_exige_las_llaves(monkeypatch, capsys):
    monkeypatch.delenv("DEMO_LLAVE_INVENTARIO", raising=False)
    monkeypatch.delenv("DEMO_LLAVE_FABRICACION", raising=False)

    assert final.main(["--sin-pausas"]) == 2
    assert "DEMO_LLAVE_INVENTARIO" in capsys.readouterr().err


@pytest.mark.parametrize(("enviado", "codigo"), [(True, 0), (False, 1)])
def test_main_devuelve_el_resultado(monkeypatch, enviado, codigo):
    monkeypatch.setenv("DEMO_LLAVE_INVENTARIO", INV)
    monkeypatch.setenv("DEMO_LLAVE_FABRICACION", FAB)
    monkeypatch.setenv("DEMO_LLAVE_ADMIN", ADMIN)
    monkeypatch.setattr(final.time, "sleep", lambda _s: None)
    api = ApiFalsa(correo_enviado=enviado)
    cliente = httpx.Client(base_url="http://api", transport=httpx.MockTransport(api))

    assert final.main(["--sin-pausas", "--correo", CORREO], cliente=cliente) == codigo


def test_la_demo_solo_apunta_a_produccion_o_a_localhost(capsys):
    assert final.url_api(None) == final.URL_PRODUCCION
    assert final.url_api(8190) == "http://localhost:8190"
    for malo in (["--local", "0"], ["--local", "70000"], ["--local", "evil.com"]):
        with pytest.raises(SystemExit):
            final.main(malo)
    assert "--local" in capsys.readouterr().err

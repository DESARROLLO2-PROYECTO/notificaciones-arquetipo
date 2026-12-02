"""El callback de un equipo destino, de mentira: un servidor HTTP local que guarda lo que recibe.

Para que Notificaciones lo alcance hace falta una URL https pública que apunte a este puerto (un
túnel), porque HU-NOT-16 rechaza `localhost` y las direcciones privadas.
"""

import hashlib
import hmac
import json
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass(frozen=True)
class Recibida:
    cabeceras: dict[str, str]  # claves en minúsculas
    cuerpo: bytes

    @property
    def id(self) -> str:
        return self.cabeceras.get("x-notification-id", "")

    def json(self) -> dict[str, Any]:
        valor = json.loads(self.cuerpo)
        return valor if isinstance(valor, dict) else {}

    def firma_valida(self, secreto: str) -> bool:
        """Lo que debe hacer el equipo destino: HMAC SHA-256 de `<X-Timestamp>.<cuerpo>`."""
        mensaje = self.cabeceras.get("x-timestamp", "").encode() + b"." + self.cuerpo
        esperada = hmac.new(secreto.encode(), mensaje, hashlib.sha256).hexdigest()
        return hmac.compare_digest(esperada, self.cabeceras.get("x-signature", ""))


class Receptor:
    def __init__(self, puerto: int) -> None:
        self.recibidas: list[Recibida] = []
        self.codigo = 200  # con qué responde
        self.demora_s = 0.0  # cuánto tarda en responder
        receptor = self

        class Manejador(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - nombre que exige http.server
                largo = int(self.headers.get("Content-Length") or 0)
                cabeceras = {k.lower(): v for k, v in self.headers.items()}
                receptor.recibidas.append(Recibida(cabeceras, self.rfile.read(largo)))
                codigo, demora = receptor.codigo, receptor.demora_s
                time.sleep(demora)
                self.send_response(codigo)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802 - para probar el túnel desde el navegador
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"receptor de la demo activo\n")

            def log_message(self, *args: object) -> None:
                pass  # la demo ya muestra lo recibido

        # Solo en esta máquina: lo expone el túnel, no la red local.
        self._servidor = ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)
        self.puerto = self._servidor.server_address[1]
        self._hilo = threading.Thread(target=self._servidor.serve_forever, daemon=True)
        self._hilo.start()

    def de(self, notificacion_id: str) -> list[Recibida]:
        return [r for r in list(self.recibidas) if r.id == notificacion_id]

    def cerrar(self) -> None:
        self._servidor.shutdown()
        self._servidor.server_close()

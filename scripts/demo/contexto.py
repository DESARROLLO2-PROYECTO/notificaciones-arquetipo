"""Lo que comparten las historias de la demo por criterios: contexto y utilidades."""

import json
from dataclasses import dataclass
from typing import Any

from scripts.demo.configuracion import Configuracion
from scripts.demo.entorno import Entorno
from scripts.demo.equipos_falsos import ClienteApi
from scripts.demo.salida import Respuesta, Salida


@dataclass
class Contexto:
    config: Configuracion
    salida: Salida
    api: ClienteApi
    entorno: Entorno
    solo: set[int]
    conservar: bool = False
    parar_bd: bool = True
    hilos: int = 10
    vaciar: bool = False
    receptor_url: str | None = None
    receptor_puerto: int = 8099
    url_que_falla: str = "https://1.1.1.1:9/demo-sin-receptor"  # puerto cerrado: no responde

    def toca(self, criterio: int) -> bool:
        return not self.solo or criterio in self.solo

    def sql(self, consulta: str) -> list[list[str]]:
        """Evidencia de la base de datos; vacía si no hay acceso (la API está en otra máquina)."""
        return self.entorno.sql(consulta) if self.entorno.disponible else []

    def curl(
        self, metodo: str, ruta: str, cuerpo: dict[str, Any] | None = None, llave: str | None = None
    ) -> None:
        """Muestra el curl equivalente, con variables para que se pueda copiar y pegar."""
        partes = [f'curl -X {metodo} "$DEMO_URL{ruta}"']
        if llave:
            partes.append(f'-H "X-API-Key: ${llave}"')
        if cuerpo is not None:
            partes.append('-H "Content-Type: application/json"')
            partes.append(f"-d '{json.dumps(cuerpo, ensure_ascii=False)}'")
        self.salida.comando(" \\\n  ".join(partes), "curl equivalente")

    def http(
        self,
        quien: str,
        metodo: str,
        ruta: str,
        cuerpo: dict[str, Any] | None,
        llave: str | None,
        variable: str | None,
        esperado: int,
        significado: str,
    ) -> tuple[Respuesta, bool]:
        self.curl(metodo, ruta, cuerpo, variable)
        self.salida.solicitud(quien, metodo, ruta, cuerpo)
        r = self.api.enviar(metodo, ruta, llave, cuerpo)
        return r, self.salida.respuesta(r, esperado, significado)


def id_de(r: Respuesta) -> str | None:
    return r.cuerpo.get("id") if isinstance(r.cuerpo, dict) else None


def mensaje_de(r: Respuesta) -> str | None:
    return r.cuerpo.get("mensaje") if isinstance(r.cuerpo, dict) else None


def campos_de(r: Respuesta) -> list[str]:
    errores = r.cuerpo.get("errores", []) if isinstance(r.cuerpo, dict) else []
    return [str(e.get("campo")) for e in errores]

"""Verifica que cada respuesta de la API cumpla el contrato OpenAPI publicado.

Se aplica a todas las pruebas de integración (fixture automática de `conftest.py`): si una ruta
responde con un código que no declara, o con un cuerpo que no cumple el esquema declarado,
la prueba falla y el contrato (`docs/api/openapi.json`) deja de poder mentir.
"""

import json
import re
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

RUTA_CONTRATO = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"
CONTRATO: dict[str, Any] = json.loads(RUTA_CONTRATO.read_text(encoding="utf-8"))


def _operacion(metodo: str, ruta: str, contrato: dict[str, Any]) -> dict[str, Any] | None:
    for plantilla, operaciones in contrato["paths"].items():
        if re.fullmatch(re.sub(r"\{[^/]+\}", "[^/]+", plantilla), ruta):
            return operaciones.get(metodo.lower())
    return None


def verificar_respuesta(respuesta: Any, contrato: dict[str, Any] = CONTRATO) -> None:
    """Lanza AssertionError si la respuesta no es una de las que el contrato declara."""
    solicitud = respuesta.request
    operacion = _operacion(solicitud.method, solicitud.url.path, contrato)
    if operacion is None:  # una ruta o método que el contrato no publica
        return
    codigo = str(respuesta.status_code)
    donde = f"{solicitud.method} {solicitud.url.path}"
    declaradas = operacion["responses"]
    assert codigo in declaradas, (
        f"{donde} respondió {codigo}, que el contrato no declara (declara: {sorted(declaradas)})"
    )
    contenido = declaradas[codigo].get("content", {}).get("application/json")
    es_json = respuesta.headers.get("content-type", "").startswith("application/json")
    if contenido is None:
        assert not es_json or not respuesta.content, (
            f"{donde} respondió {codigo} con cuerpo JSON, pero el contrato no declara uno"
        )
        return
    assert es_json, f"{donde} respondió {codigo} sin JSON, pero el contrato declara un cuerpo"
    esquema = {**contenido["schema"], "components": contrato["components"]}
    errores = sorted(
        Draft202012Validator(esquema).iter_errors(respuesta.json()),
        key=lambda e: list(e.absolute_path),
    )
    assert not errores, f"{donde} {codigo} no cumple el esquema del contrato: " + "; ".join(
        f"{'/'.join(map(str, e.absolute_path)) or '(raíz)'}: {e.message}" for e in errores[:5]
    )

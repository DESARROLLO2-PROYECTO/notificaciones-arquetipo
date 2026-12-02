"""El verificador de respuestas detecta lo que debe detectar (si no, no protege nada)."""

import httpx
import pytest

from tests.integration.contrato import verificar_respuesta

CONTRATO = {
    "paths": {
        "/cosas/{id}": {
            "get": {
                "responses": {
                    "200": {
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/Cosa"}}
                        }
                    },
                    "204": {"description": "sin cuerpo"},
                    "404": {"description": "sin cuerpo declarado"},
                }
            }
        }
    },
    "components": {
        "schemas": {
            "Cosa": {
                "type": "object",
                "required": ["id"],
                "properties": {"id": {"type": "integer"}},
                "additionalProperties": False,
            }
        }
    },
}


def respuesta(codigo, cuerpo=None, metodo="GET", ruta="/cosas/7"):
    solicitud = httpx.Request(metodo, f"http://prueba{ruta}")
    if cuerpo is None:
        return httpx.Response(codigo, request=solicitud)
    return httpx.Response(codigo, json=cuerpo, request=solicitud)


def test_acepta_una_respuesta_que_cumple_el_contrato():
    verificar_respuesta(respuesta(200, {"id": 7}), CONTRATO)
    verificar_respuesta(respuesta(204), CONTRATO)
    verificar_respuesta(respuesta(404), CONTRATO)


def test_ignora_rutas_y_metodos_que_el_contrato_no_publica():
    verificar_respuesta(respuesta(404, {"x": 1}, ruta="/otra"), CONTRATO)
    verificar_respuesta(respuesta(405, metodo="DELETE"), CONTRATO)


def test_rechaza_un_codigo_que_el_contrato_no_declara():
    with pytest.raises(AssertionError, match="no declara"):
        verificar_respuesta(respuesta(500, {"mensaje": "x"}), CONTRATO)


@pytest.mark.parametrize("cuerpo", [{"id": "7"}, {}, {"id": 7, "extra": 1}])
def test_rechaza_un_cuerpo_que_no_cumple_el_esquema(cuerpo):
    with pytest.raises(AssertionError, match="no cumple el esquema"):
        verificar_respuesta(respuesta(200, cuerpo), CONTRATO)


def test_rechaza_un_cuerpo_json_que_el_contrato_no_declara():
    with pytest.raises(AssertionError, match="no declara uno"):
        verificar_respuesta(respuesta(404, {"mensaje": "no existe"}), CONTRATO)


def test_rechaza_una_respuesta_sin_json_cuando_el_contrato_declara_cuerpo():
    solicitud = httpx.Request("GET", "http://prueba/cosas/7")
    sin_json = httpx.Response(200, text="hola", request=solicitud)

    with pytest.raises(AssertionError, match="sin JSON"):
        verificar_respuesta(sin_json, CONTRATO)

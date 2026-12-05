import json
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.config import Settings
from app.domain.errores import ErrorEnvioCorreo
from app.domain.puertos import CorreoNotificacion
from app.infrastructure.brevo import EnviadorBrevo

CORREO = CorreoNotificacion("ana@example.com", "Ana", "Asunto", "Cuerpo\nAlerta", uuid4())


@pytest.fixture
def ajustes():
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://localhost/test",
        brevo_api_key=SecretStr("llave-de-prueba"),
        brevo_remitente_email="alertas@example.com",
        brevo_timeout_s=2,
    )


def test_envia_un_mensaje_de_texto_con_timeout_y_clave_idempotente(ajustes):
    def responder(request):
        assert request.method == "POST"
        assert request.url == "https://api.brevo.com/v3/smtp/email"
        assert request.headers["api-key"] == "llave-de-prueba"
        assert request.extensions["timeout"]["read"] == 2
        assert json.loads(request.content) == {
            "sender": {"email": "alertas@example.com", "name": "Notificaciones"},
            "to": [{"email": "ana@example.com", "name": "Ana"}],
            "subject": "Asunto",
            "textContent": "Cuerpo\nAlerta",
            "headers": {"IdempotencyKey": str(CORREO.clave_idempotencia)},
        }
        return httpx.Response(201, json={"messageId": "prueba"})

    EnviadorBrevo(ajustes, httpx.MockTransport(responder)).enviar(CORREO)


def test_confirma_la_repeticion_de_la_misma_clave(ajustes):
    respuesta = httpx.Response(
        400,
        json={
            "code": "duplicate_parameter",
            "message": "Email for the idempotency key already processed",
        },
    )

    EnviadorBrevo(ajustes, httpx.MockTransport(lambda _: respuesta)).enviar(CORREO)


@pytest.mark.parametrize(
    "respuesta",
    [
        httpx.Response(401),
        httpx.Response(503),
        httpx.Response(400, text="sin JSON"),
        httpx.Response(400, json=["error"]),
        httpx.Response(
            400, json={"code": "duplicate_parameter", "message": "Recipient duplicated"}
        ),
    ],
)
def test_propaga_rechazos_sin_incluir_detalles_del_proveedor(ajustes, respuesta):
    enviador = EnviadorBrevo(ajustes, httpx.MockTransport(lambda _: respuesta))

    with pytest.raises(ErrorEnvioCorreo, match=f"HTTP {respuesta.status_code}"):
        enviador.enviar(CORREO)


def test_timeout_acepta_reintento(ajustes):
    def no_responde(request):
        raise httpx.ReadTimeout("mock", request=request)

    enviador = EnviadorBrevo(ajustes, httpx.MockTransport(no_responde))
    with pytest.raises(ErrorEnvioCorreo, match="No fue posible conectarse"):
        enviador.enviar(CORREO)


@pytest.mark.parametrize(
    "campo, valor", [("brevo_api_key", SecretStr("")), ("brevo_remitente_email", "")]
)
def test_faltan_credenciales_y_no_hay_solicitud(ajustes, campo, valor):
    def responder(_):
        pytest.fail("Intentó conectarse sin configuración")

    enviador = EnviadorBrevo(
        ajustes.model_copy(update={campo: valor}), httpx.MockTransport(responder)
    )
    with pytest.raises(ErrorEnvioCorreo, match="requiere una llave y un remitente"):
        enviador.enviar(CORREO)

import httpx

from app.config import Settings
from app.domain.errores import ErrorEnvioCorreo
from app.domain.puertos import CorreoNotificacion

_URL_ENVIO = "https://api.brevo.com/v3/smtp/email"


class EnviadorBrevo:
    def __init__(self, ajustes: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self._ajustes = ajustes
        self._transport = transport

    def enviar(self, correo: CorreoNotificacion) -> None:
        llave = self._ajustes.brevo_api_key.get_secret_value()
        remitente = self._ajustes.brevo_remitente_email
        if not llave or not remitente:
            raise ErrorEnvioCorreo("Brevo requiere una llave y un remitente")

        try:
            with httpx.Client(
                timeout=self._ajustes.brevo_timeout_s,
                follow_redirects=False,
                transport=self._transport,
            ) as cliente:
                respuesta = cliente.post(
                    _URL_ENVIO,
                    headers={"api-key": llave},
                    json={
                        "sender": {
                            "email": remitente,
                            "name": self._ajustes.brevo_remitente_nombre,
                        },
                        "to": [{"email": correo.destinatario, "name": correo.nombre}],
                        "subject": correo.asunto,
                        "textContent": correo.cuerpo,
                        "headers": {"IdempotencyKey": str(correo.clave_idempotencia)},
                    },
                )
        except (httpx.HTTPError, UnicodeError) as error:
            raise ErrorEnvioCorreo("No fue posible conectarse con Brevo") from error

        if respuesta.status_code == 201 or _envio_previo_confirmado(respuesta):
            return
        raise ErrorEnvioCorreo(f"Brevo rechazó el envío (HTTP {respuesta.status_code})")


def _envio_previo_confirmado(respuesta: httpx.Response) -> bool:
    if respuesta.status_code != 400:
        return False
    try:
        datos = respuesta.json()
    except ValueError:
        return False
    return (
        isinstance(datos, dict)
        and datos.get("code") == "duplicate_parameter"
        and "idempotency" in str(datos.get("message")).lower()
    )

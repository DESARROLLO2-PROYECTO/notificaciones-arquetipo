"""Cliente HTTP del webhook (HU-NOT-17)."""

import httpx

from app.domain.errores import ErrorEntrega


class ClienteWebhookHttpx:
    """POST al callback sin seguir redirecciones ni leer el cuerpo de la respuesta.

    No sigue redirecciones: un destino podría redirigir a una dirección interna y saltarse la
    validación de la URL. Tampoco usa proxies del entorno.
    """

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    def enviar(self, url: str, cuerpo: bytes, cabeceras: dict[str, str], timeout_s: float) -> int:
        try:
            with (
                httpx.Client(
                    timeout=timeout_s,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as cliente,
                cliente.stream("POST", url, content=cuerpo, headers=cabeceras) as respuesta,
            ):
                return respuesta.status_code
        except httpx.TimeoutException as error:
            raise ErrorEntrega("el destino no respondió a tiempo") from error
        except httpx.HTTPError as error:
            raise ErrorEntrega("no fue posible conectarse con el destino") from error

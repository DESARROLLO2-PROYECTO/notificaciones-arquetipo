import httpx
import pytest

from app.domain.errores import ErrorEntrega
from app.infrastructure.webhook import ClienteWebhookHttpx

URL = "https://destino.example.com/hook"


def cliente(manejador):
    return ClienteWebhookHttpx(transport=httpx.MockTransport(manejador))


def test_hace_un_post_con_el_cuerpo_y_los_headers_y_devuelve_el_codigo():
    vistas = []

    def manejador(solicitud: httpx.Request) -> httpx.Response:
        vistas.append(solicitud)
        return httpx.Response(204)

    codigo = cliente(manejador).enviar(URL, b'{"a":1}', {"X-Signature": "abc"}, 10.0)

    assert codigo == 204
    (solicitud,) = vistas
    assert solicitud.method == "POST" and str(solicitud.url) == URL
    assert solicitud.content == b'{"a":1}'
    assert solicitud.headers["X-Signature"] == "abc"


@pytest.mark.parametrize("codigo", [200, 400, 500])
def test_devuelve_cualquier_codigo_sin_interpretarlo(codigo):
    assert (
        cliente(lambda s: httpx.Response(codigo, text="cuerpo secreto")).enviar(
            URL, b"{}", {}, 10.0
        )
        == codigo
    )


def test_no_sigue_redirecciones():
    visitadas = []

    def manejador(solicitud: httpx.Request) -> httpx.Response:
        visitadas.append(str(solicitud.url))
        return httpx.Response(302, headers={"Location": "https://169.254.169.254/latest"})

    assert cliente(manejador).enviar(URL, b"{}", {}, 10.0) == 302
    assert visitadas == [URL]


def test_un_tiempo_de_espera_agotado_es_un_error_de_entrega_sin_detalles_internos():
    def manejador(solicitud: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("lectura lenta", request=solicitud)

    with pytest.raises(ErrorEntrega) as error:
        cliente(manejador).enviar(URL, b"{}", {}, 10.0)

    assert error.value.mensaje == "el destino no respondió a tiempo"


@pytest.mark.parametrize("falla", [httpx.ConnectError("rechazada"), httpx.RemoteProtocolError("x")])
def test_un_error_de_conexion_es_un_error_de_entrega(falla):
    def manejador(solicitud: httpx.Request) -> httpx.Response:
        raise falla

    with pytest.raises(ErrorEntrega) as error:
        cliente(manejador).enviar(URL, b"{}", {}, 10.0)

    assert error.value.mensaje == "no fue posible conectarse con el destino"


def test_sin_transporte_inyectado_usa_el_de_httpx():
    assert ClienteWebhookHttpx()._transport is None

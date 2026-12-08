"""La demo de los Sprints 2 y 3 contra la API real, con Postgres y RabbitMQ desechables.

El worker corre en un hilo y el destino es el receptor de la demo: la URL pública que en la sala
daría un túnel se resuelve aquí en proceso. Las fallas que apagan servicios se omiten.
"""

import asyncio
import socket
import threading

import httpx
import pytest

from scripts import worker_entregas
from scripts.demo import criterios

from .test_demo_criterios import EntornoEnProceso, entorno  # noqa: F401 - fixture

DESTINO = "receptor.demo.test"


class Tunel(httpx.BaseTransport):
    """Lo que haría el túnel: lo que va al nombre público llega al receptor local."""

    def __init__(self, puerto):
        self._puerto = puerto

    def handle_request(self, request):
        if request.url.host != DESTINO:
            raise httpx.ConnectError("sin conexión", request=request)
        cabeceras = {k: v for k, v in request.headers.items() if k.lower() != "host"}
        r = httpx.post(
            f"http://127.0.0.1:{self._puerto}{request.url.path}",
            content=request.read(),
            headers=cabeceras,
            timeout=10,
        )
        return httpx.Response(r.status_code)


class EntornoConWorker(EntornoEnProceso):
    def __init__(self, base, amqp_url, latido):
        super().__init__(base._postgres, base._registros)
        self._amqp_url = amqp_url
        self._latido = latido
        self._hilo = None

    def corre(self, servicio):
        return servicio == "worker" and self._hilo is not None

    def iniciar(self, servicio):
        if servicio != "worker":
            return False
        from app.infrastructure.entregas import entregar

        listo = threading.Event()

        async def correr():
            self._bucle, self._parar = asyncio.get_running_loop(), asyncio.Event()
            listo.set()
            await worker_entregas.ejecutar(self._amqp_url, entregar, self._parar, self._latido)

        self._hilo = threading.Thread(target=asyncio.run, args=(correr(),), daemon=True)
        self._hilo.start()
        return listo.wait(10)

    def parar(self, servicio):
        if servicio != "worker" or self._hilo is None:
            return False
        self._bucle.call_soon_threadsafe(self._parar.set)
        self._hilo.join(20)
        self._hilo = None
        return True


def _puerto_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def sprint(rabbitmq, monkeypatch, tmp_path, request):
    from app.infrastructure import entregas
    from app.infrastructure.dns import ResolutorDnsSistema
    from app.infrastructure.webhook import ClienteWebhookHttpx

    monkeypatch.setenv("AMQP_URL", rabbitmq)
    puerto = _puerto_libre()
    resolver = ResolutorDnsSistema.resolver
    monkeypatch.setattr(
        ResolutorDnsSistema,
        "resolver",
        lambda self, nombre: (
            ["93.184.216.34"] if nombre in (DESTINO, "example.com") else resolver(self, nombre)
        ),
    )
    monkeypatch.setattr(
        entregas, "ClienteWebhookHttpx", lambda: ClienteWebhookHttpx(transport=Tunel(puerto))
    )
    cliente, base = request.getfixturevalue("entorno")  # después de fijar AMQP_URL
    env = EntornoConWorker(base, rabbitmq, tmp_path / "latido")
    monkeypatch.chdir(tmp_path)  # sin un .demo.env propio
    yield cliente, env, puerto
    env.parar("worker")
    from app.infrastructure.broker import cerrar_publicador

    cerrar_publicador()


def _correr(sprint, *args):
    cliente, env, _ = sprint
    lineas: list[str] = []
    codigo = criterios.main(
        [*args, "--rapido", "--sin-color", "--sin-parar-bd", "--hilos", "1",
         "--url", "http://testserver"],
        http=cliente, entorno=env, escribir=lineas.append, leer=lambda _: "",
    )  # fmt: skip
    return codigo, "\n".join(lineas)


@pytest.mark.parametrize("historia", ["05", "06", "03", "13", "16", "07", "08"])
def test_cada_historia_del_sprint_cumple_sus_criterios(sprint, historia):
    codigo, salida = _correr(sprint, "--hu", historia, "--vaciar")

    assert codigo == 0, salida
    assert "✗" not in salida


def test_la_entrega_completa_con_un_receptor(sprint):
    codigo, salida = _correr(
        sprint, "--hu", "17", "--vaciar",
        "--receptor-url", f"https://{DESTINO}", "--receptor-puerto", str(sprint[2]),
    )  # fmt: skip

    assert codigo == 0, salida
    assert "la firma HMAC se verifica" in salida
    assert "Omitido" not in salida


def test_sin_receptor_muestra_los_fallos(sprint):
    codigo, salida = _correr(sprint, "--hu", "17", "--vaciar")

    assert codigo == 0, salida
    assert "necesita --receptor-url" in salida

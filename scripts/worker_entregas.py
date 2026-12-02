"""Worker de entregas: lee cada notificación de la cola de su destino y la entrega a su callback.

Es un proceso aparte de la API y del planificador (DAS). Consume `notif.<destino>` con un mensaje
a la vez, llama a `entregar` (el POST lo hace el núcleo) y confirma (ack) siempre, sea cual sea
el resultado: si algo falló, la fila conserva su próximo intento vencido y el ciclo del
planificador la retoma.

    python -m scripts.worker_entregas               # corre hasta recibir SIGTERM o Ctrl+C
    python -m scripts.worker_entregas --verificar   # healthcheck: ¿el latido es reciente?
"""

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from functools import partial
from pathlib import Path
from uuid import UUID

import aio_pika
from aio_pika.abc import AbstractIncomingMessage

from app.domain.entrega_service import ResultadoEntrega
from app.infrastructure.broker import declarar_topologia

log = logging.getLogger("worker_entregas")

# Relativo al directorio de trabajo (en la imagen, /app/run); no se usa /tmp, que es de escritura
# pública.
LATIDO = Path(os.environ.get("WORKER_LATIDO", "run/worker.latido"))
INTERVALO_LATIDO_S = 30


def tocar_latido(latido: Path = LATIDO) -> None:
    latido.parent.mkdir(parents=True, exist_ok=True)
    latido.touch()


def latido_reciente(latido: Path = LATIDO, ahora: float | None = None) -> bool:
    """Sano si el último latido tiene menos de tres intervalos."""
    if not latido.exists():
        return False
    actual = time.time() if ahora is None else ahora
    return actual - latido.stat().st_mtime < 3 * INTERVALO_LATIDO_S


async def manejar(
    mensaje: AbstractIncomingMessage, entregar: Callable[[UUID], ResultadoEntrega]
) -> None:
    """Entrega la notificación del mensaje y lo confirma pase lo que pase."""
    try:
        notificacion_id = UUID(json.loads(mensaje.body)["id"])
        resultado = await asyncio.to_thread(entregar, notificacion_id)
        log.info("Notificación %s procesada: %s", notificacion_id, resultado)
    except Exception:
        # Sin el cuerpo del mensaje; el ciclo reintenta la fila si llegó a existir.
        log.exception("No se pudo procesar un mensaje de entrega")
    # Si el canal ya se cerró, el broker lo reenvía y el núcleo responde YA_ENTREGADA.
    with suppress(Exception):
        await mensaje.ack()


async def ejecutar(
    url: str,
    entregar: Callable[[UUID], ResultadoEntrega],
    parar: asyncio.Event,
    latido: Path = LATIDO,
) -> None:
    async with await aio_pika.connect_robust(url) as conexion:
        canal = await conexion.channel()
        await canal.set_qos(prefetch_count=1)
        _, colas = await declarar_topologia(canal)
        consumos = [
            (cola, await cola.consume(partial(manejar, entregar=entregar)))
            for cola in colas.values()
        ]
        log.info("Worker iniciado: consumiendo %s", ", ".join(colas))
        while not parar.is_set():
            tocar_latido(latido)
            with suppress(TimeoutError):
                await asyncio.wait_for(parar.wait(), INTERVALO_LATIDO_S)
        for cola, etiqueta in consumos:  # no aceptar mensajes nuevos mientras se cierra
            await cola.cancel(etiqueta)
    log.info("Worker detenido")


async def _correr(url: str) -> None:
    from app.infrastructure.entregas import entregar

    parar = asyncio.Event()
    for senal in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(senal, parar.set)
    await ejecutar(url, entregar, parar)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Worker de entregas de Notificaciones")
    parser.add_argument(
        "--verificar", action="store_true", help="Healthcheck: ¿hay latido reciente?"
    )
    args = parser.parse_args(argv)
    if args.verificar:
        return 0 if latido_reciente() else 1

    from app.config import get_settings

    ajustes = get_settings()
    logging.basicConfig(
        level=ajustes.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    if not ajustes.amqp_url:
        log.error("AMQP_URL no está configurada: el worker no puede consumir las colas")
        return 1
    asyncio.run(_correr(ajustes.amqp_url))
    return 0


if __name__ == "__main__":
    sys.exit(main())

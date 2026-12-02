"""Worker de entregas con RabbitMQ real: lee de la cola, entrega y confirma."""

import asyncio
from uuid import uuid4

import aio_pika

from app.domain.puertos import MensajeNotificacion
from app.infrastructure.broker import PublicadorAmqp, nombre_cola
from scripts import worker_entregas


async def _pendientes(url: str, destino: str) -> int:
    conexion = await aio_pika.connect_robust(url)
    try:
        canal = await conexion.channel()
        cola = await canal.declare_queue(nombre_cola(destino), passive=True)
        return cola.declaration_result.message_count
    finally:
        await conexion.close()


def test_el_worker_entrega_lo_que_lee_de_la_cola_y_la_deja_vacia(rabbitmq, tmp_path):
    ids = [uuid4(), uuid4()]
    publicador = PublicadorAmqp(rabbitmq, timeout_s=10)
    try:
        publicador.publicar(MensajeNotificacion(ids[0], "STOCK_BAJO_INSUMO", "inventario"))
        publicador.publicar(MensajeNotificacion(ids[1], "STOCK_BAJO_PRODUCTO", "fabricacion"))
    finally:
        publicador.cerrar()
    recibidas = []

    def entregar(id):
        recibidas.append(id)
        if len(recibidas) == 1:
            raise RuntimeError("falla simulada")

    async def correr():
        parar = asyncio.Event()
        worker = asyncio.create_task(
            worker_entregas.ejecutar(rabbitmq, entregar, parar, tmp_path / "latido")
        )
        while len(recibidas) < len(ids):
            await asyncio.sleep(0.1)
        await asyncio.sleep(1)  # deja que se confirme el último mensaje
        parar.set()
        await worker

    asyncio.run(asyncio.wait_for(correr(), timeout=30))

    assert sorted(recibidas) == sorted(ids)
    assert (tmp_path / "latido").exists()
    assert asyncio.run(_pendientes(rabbitmq, "inventario")) == 0
    assert asyncio.run(_pendientes(rabbitmq, "fabricacion")) == 0

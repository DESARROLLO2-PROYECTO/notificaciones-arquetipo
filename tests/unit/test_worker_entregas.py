import asyncio
import json
import logging
import time
from pathlib import Path
from uuid import uuid4

import pytest

from app.domain.entrega_service import ResultadoEntrega
from scripts import worker_entregas


class MensajeFalso:
    def __init__(self, cuerpo: bytes):
        self.body = cuerpo
        self.confirmado = 0

    async def ack(self):
        self.confirmado += 1


def _manejar(mensaje, entregar):
    asyncio.run(worker_entregas.manejar(mensaje, entregar))


@pytest.mark.parametrize("resultado", list(ResultadoEntrega))
def test_entrega_la_notificacion_y_confirma_con_cualquier_resultado(resultado):
    id = uuid4()
    recibidas = []
    mensaje = MensajeFalso(json.dumps({"id": str(id), "tipo": "STOCK_BAJO_INSUMO"}).encode())

    _manejar(mensaje, lambda n: recibidas.append(n) or resultado)

    assert recibidas == [id] and mensaje.confirmado == 1


@pytest.mark.parametrize("cuerpo", [b"no es json", b"{}", b'{"id": "123"}', b"[]"])
def test_un_cuerpo_invalido_se_confirma_sin_entregar(cuerpo, caplog):
    llamadas = []
    mensaje = MensajeFalso(cuerpo)

    _manejar(mensaje, llamadas.append)

    assert llamadas == [] and mensaje.confirmado == 1
    assert "No se pudo procesar un mensaje de entrega" in caplog.text


def test_una_excepcion_al_entregar_se_registra_y_se_confirma(caplog):
    def rota(_):
        raise RuntimeError("base caída")

    mensaje = MensajeFalso(json.dumps({"id": str(uuid4())}).encode())

    _manejar(mensaje, rota)

    assert mensaje.confirmado == 1
    assert "No se pudo procesar un mensaje de entrega" in caplog.text


def test_el_registro_no_incluye_el_cuerpo_del_mensaje(caplog):
    caplog.set_level(logging.INFO)
    mensaje = MensajeFalso(b"secreto-en-el-cuerpo")

    _manejar(mensaje, lambda _: ResultadoEntrega.ENTREGADA)

    assert "secreto-en-el-cuerpo" not in caplog.text


def test_el_latido_crea_su_carpeta_y_no_usa_tmp(tmp_path: Path):
    latido = tmp_path / "run" / "worker.latido"

    worker_entregas.tocar_latido(latido)

    assert latido.exists()
    assert not str(worker_entregas.LATIDO).startswith("/tmp")


def test_el_latido_reciente_marca_la_salud(tmp_path: Path):
    latido = tmp_path / "latido"

    assert worker_entregas.latido_reciente(latido) is False  # nunca corrió
    latido.touch()
    assert worker_entregas.latido_reciente(latido) is True
    assert worker_entregas.latido_reciente(latido, ahora=time.time() + 91) is False


def test_sin_amqp_url_termina_con_error(monkeypatch, caplog):
    from app.config import get_settings

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:x@localhost/x")
    monkeypatch.setenv("AMQP_URL", "")  # el .env local podría traer una
    get_settings.cache_clear()
    try:
        assert worker_entregas.main([]) == 1
    finally:
        get_settings.cache_clear()
    assert "AMQP_URL no está configurada" in caplog.text

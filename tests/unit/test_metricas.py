"""/metrics: lo que Prometheus lee de la API (monitoreo, especificaciones §7)."""

import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from app.api.aplicacion import construir_app
from app.infrastructure.metricas import RUTA_METRICAS, instrumentar


@pytest.fixture
def cliente() -> TestClient:
    # Un registro propio por prueba: el global ya lo usa la app de app.main.
    return TestClient(instrumentar(construir_app(), CollectorRegistry()))


def _metricas(cliente: TestClient) -> str:
    respuesta = cliente.get(RUTA_METRICAS)
    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"].startswith("text/plain")
    return respuesta.text


def test_cuenta_las_peticiones_por_ruta_y_codigo(cliente):
    cliente.get("/docs")

    texto = _metricas(cliente)

    assert 'http_requests_total{handler="/docs",method="GET",status="2xx"} 1.0' in texto
    assert 'http_request_duration_seconds_count{handler="/docs"' in texto


def test_las_rutas_inexistentes_se_agrupan_en_una_sola_serie(cliente):
    cliente.get("/no-existe/1")
    cliente.get("/no-existe/2")

    texto = _metricas(cliente)

    assert 'http_requests_total{handler="none",method="GET",status="4xx"} 2.0' in texto
    assert "/no-existe" not in texto


def test_no_cuenta_health_ni_metrics(cliente):
    cliente.get("/health")
    _metricas(cliente)

    texto = _metricas(cliente)

    assert 'handler="/health"' not in texto
    assert f'handler="{RUTA_METRICAS}"' not in texto


def test_metrics_no_aparece_en_el_contrato(cliente):
    rutas = cliente.get("/openapi.json").json()["paths"]

    assert RUTA_METRICAS not in rutas


def test_la_app_desplegada_expone_metrics():
    from app.main import app

    rutas = {getattr(r, "path", None) for r in app.routes}

    assert RUTA_METRICAS in rutas

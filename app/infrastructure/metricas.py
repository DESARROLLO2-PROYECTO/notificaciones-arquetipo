"""Métricas de Prometheus de la API (monitoreo con Prometheus y Grafana, especificaciones §7).

`/metrics` publica, por ruta (con su plantilla, no el id real), el número de peticiones, los códigos
de respuesta agrupados (2xx, 4xx, 5xx) y la latencia, además de las métricas del proceso (memoria y
CPU). No entra en el contrato OpenAPI y Caddy no la expone hacia afuera: solo la lee Prometheus
dentro de la red de Docker.
"""

from fastapi import FastAPI
from prometheus_client import REGISTRY, CollectorRegistry
from prometheus_fastapi_instrumentator import Instrumentator

RUTA_METRICAS = "/metrics"


def instrumentar(app: FastAPI, registro: CollectorRegistry = REGISTRY) -> FastAPI:
    """Mide cada petición de `app` y expone las métricas en /metrics.

    `/health` y `/metrics` no se cuentan: los consultan el healthcheck y Prometheus cada pocos
    segundos y taparían el tráfico real. Las rutas que no existen se agrupan en una sola etiqueta
    para que un escaneo no cree una serie por cada URL inventada."""
    Instrumentator(
        excluded_handlers=["/health", RUTA_METRICAS],
        should_group_untemplated=True,
        registry=registro,
    ).instrument(app).expose(app, endpoint=RUTA_METRICAS, include_in_schema=False)
    return app

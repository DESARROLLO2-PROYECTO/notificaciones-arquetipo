# Contrato de la API de Notificaciones

Para los equipos de **Inventario** y **Fabricación** (y cualquiera que integre con Notificaciones).

- Contrato: [`openapi.json`](openapi.json) (OpenAPI 3.1). Se genera del código y una prueba falla si
  queda desactualizado: `uv run python -m scripts.exportar_openapi`.
- Documentación interactiva: `/docs` (Swagger UI) y `/redoc` en el servidor.
- Versión actual del contrato: **0.10.0**.

Impórtelo en Swagger Editor, Postman o Insomnia, o genere un cliente con `openapi-generator`.

## Lo mínimo para integrar

1. **Pida su llave** al equipo de Notificaciones. Llega por un canal privado y se muestra una sola
   vez. Su rol (`inventario` o `fabricacion`) define qué tipos puede emitir.
2. **Envíe eventos** a `POST /notificaciones` con el header `X-API-Key`. En producción la dirección
   es `https://3-147-227-180.sslip.io` (HTTPS; el puerto 8090 no está abierto hacia afuera). Para
   probar en su máquina, `http://localhost:8090`:

   ```bash
   curl -X POST https://3-147-227-180.sslip.io/notificaciones \
     -H "X-API-Key: $LLAVE" -H "Content-Type: application/json" \
     -d '{"tipo":"STOCK_BAJO_INSUMO","evento":"DETECTADA","productoId":"INS-001",
          "nombre":"Acero inoxidable 304","stockActual":4,"stockMinimo":10}'
   ```

   | Respuesta | Significado |
   |---|---|
   | `201` | Notificación registrada y alerta activada |
   | `200` + `duplicada: true` | Ya había una alerta activa: no se crea otra. Es seguro reintentar |
   | `200` "Alerta resuelta correctamente" | Llegó `REPUESTO` o `RESUELTA` y se cerró la alerta |
   | `401` | Llave ausente, inválida o desactivada |
   | `403` | La llave es válida pero su rol no emite ese tipo |
   | `422` | Datos inválidos; `errores` lista cada campo |

   `stockActual` y `stockMinimo` aceptan números con o sin decimales, de 0 a 1.000.000 (desde
   0.9.0). Se guardan redondeados a 4 decimales: `75.256789` queda como `75.2568`. Un entero se
   sigue guardando como entero. Notificaciones no compara las dos cantidades: registra lo que el
   emisor reporta.

3. **Cuando el artículo se reponga**, envíe el mismo cuerpo con `"evento": "REPUESTO"`. Un nuevo
   `DETECTADA` volverá a notificar.
4. **Reciba las notificaciones** en una URL HTTPS propia (el webhook, abajo).

## Webhook de entrega (HU-NOT-17, Sprint 3)

Notificaciones hace un `POST` a la URL que su equipo registre, con los headers
`X-Notification-Id`, `X-Timestamp` y `X-Signature`, y espera hasta 10 s. Responda **cualquier 2xx**
para confirmar; si no, se reintenta a los 5 minutos hasta 3 veces. La entrega es *al menos una vez*:
ignore las repetidas con `X-Notification-Id`.

La firma es `HMAC-SHA256(secreto, "<X-Timestamp>.<cuerpo crudo>")` en hexadecimal. Ejemplo de receptor
en Python:

```python
import hashlib, hmac, time
from datetime import datetime


def firma_valida(secreto: str, timestamp: str, cuerpo: bytes, firma: str) -> bool:
    antiguedad = time.time() - datetime.fromisoformat(timestamp).timestamp()
    if abs(antiguedad) > 300:  # rechaza mensajes de más de 5 minutos
        return False
    esperada = hmac.new(secreto.encode(), timestamp.encode() + b"." + cuerpo, hashlib.sha256)
    return hmac.compare_digest(esperada.hexdigest(), firma)
```

El cuerpo trae `id`, `tipo`, `equipoEmisor`, `equipoDestino`, `fechaRegistro`, `mensaje` y `datos`
(ver `NotificacionEntregada` en el contrato).

## Estado de cada endpoint

| Endpoint | Historia | Estado |
|---|---|---|
| `POST /notificaciones` (stock bajo, resolver alertas) | HU-NOT-01, HU-NOT-02 | Disponible; existencias con decimales desde 0.9.0 |
| `POST /notificaciones` con `CONDICION_URGENTE` (llave de fabricacion) | HU-NOT-05 | Disponible |
| `POST /notificaciones` con `ACUMULACION_PEDIDOS` (llave de inventario) | HU-NOT-06 | Disponible desde 0.8.0 |
| Publicación en la cola del destino | HU-NOT-03 | Disponible (interna: no cambia la respuesta) |
| `POST /notificaciones/ciclo` (solo administración) | HU-NOT-02, HU-NOT-03 | Disponible |
| Webhook de entrega | HU-NOT-17 | Disponible desde 0.6.0 |
| `GET /notificaciones/estado` con paginación y filtros | HU-NOT-07, HU-NOT-08 | Disponible desde 0.6.0 |
| `PATCH /notificaciones/estado/{id}/leida` | HU-NOT-10 | Disponible desde 0.7.0 |
| `GET /notificaciones/estado/{id}` (detalle, con el estado del correo por destinatario) | HU-NOT-09 | Disponible desde 0.8.0 |
| Correo a los destinatarios suscritos al tipo | HU-NOT-04 | Disponible desde 0.7.0 (interno: no cambia la respuesta) |
| `POST /notificaciones/destinatarios` | HU-NOT-13 | Disponible |
| `PUT`, `GET` y `PATCH /notificaciones/callbacks` (URL de entrega y su secreto) | HU-NOT-16 | Disponible |
| `GET /notificaciones/destinatarios` | HU-NOT-15 | Disponible desde 0.9.0 |
| `PATCH /notificaciones/destinatarios/{id}` | HU-NOT-14 | Disponible desde 0.10.0 |

## Cómo se versiona

- Cambios compatibles (endpoints nuevos, campos opcionales nuevos): sube la versión **menor**.
- Cambios que rompen (quitar o renombrar campos, cambiar códigos o mensajes): sube la **mayor** y se
  avisa a los equipos antes.
- Toda HU que cambie la API debe regenerar `openapi.json` y subir `API_VERSION` en
  `app/api/contrato.py`.

## Para quien agrega un endpoint

Use `respuestas(401, 403, 422, 500)` de `app/api/contrato.py`, ponga `summary`, `description` y
`tags`, describa los campos con `Field(description=...)` y agregue ejemplos. `tests/unit/test_openapi.py`
falla si falta algo. Además, todas las pruebas de integración validan cada respuesta (código y cuerpo)
contra `docs/api/openapi.json` (`tests/integration/contrato.py`): si el endpoint responde algo que no
declaró, la prueba falla.

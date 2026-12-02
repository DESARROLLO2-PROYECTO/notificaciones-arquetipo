# HU-NOT-17 Entregar cada notificación al callback del equipo destino

Responsables: Sebastián Calvo (núcleo de entrega, rama `scalvo`) y Sebastián Rubio (worker y
reintentos, rama `srubio`).

## Lo que ya está (núcleo)

`ServicioEntregas.entregar(notificacion_id)` en `app/domain/entrega_service.py` entrega **una**
notificación y devuelve un `ResultadoEntrega`. El worker y el ciclo solo tienen que llamarlo.

| Resultado | Cuándo | Qué quedó en la base de datos |
|---|---|---|
| `ENTREGADA` | El destino respondió 2xx | `entregada_at`, sin próximo intento |
| `REINTENTARA` | Otro código, tiempo agotado, sin conexión o URL ya no válida | `intentos_entrega` + 1, `ultimo_error_entrega`, próximo intento a 5 min |
| `ENTREGA_FALLIDA` | Tercer intento fallido, o ya tenía 3 | `intentos_entrega` = 3, sin próximo intento |
| `SIN_CALLBACK` | El destino no tiene callback o está desactivado | Nada: no cuenta intentos |
| `YA_ENTREGADA` | Ya tenía `entregada_at` | Nada: no se reenvía |
| `NO_ENCONTRADA` | El id no existe | Nada |

Los mensajes del log son los de los criterios 2, 3, 5 y 6. Nunca llevan el secreto ni el cuerpo de
la respuesta del destino.

### Cómo usarlo (worker de Rubio)

```python
with Session(engine) as session, session.begin():  # una transacción por notificación
    servicio = ServicioEntregas(
        NotificacionRepo(session),
        EquipoRepo(session),
        CallbackRepo(session),
        ResolutorDnsSistema(),
        ClienteWebhookHttpx(),
    )
    resultado = servicio.entregar(mensaje.notificacion_id)
# confirmar (ack) el mensaje de la cola siempre, sea cual sea el resultado (criterios 2, 3 y 6)
```

- **La fila queda bloqueada** (`SELECT ... FOR UPDATE`) hasta el commit: dos workers a la vez no
  envían la misma notificación dos veces. Por eso hay que llamarlo dentro de una transacción y
  hacer commit apenas termine.
- **No relee la cola:** el mensaje solo trae `notificacion_id`; el servicio lee lo demás de la base.
- El POST sigue el contrato de `docs/api/README.md` (`X-Notification-Id`, `X-Timestamp`,
  `X-Signature` = HMAC SHA-256 de `<timestamp>.<cuerpo>`) y espera como máximo 10 s. No sigue
  redirecciones.

## Lo que falta (Rubio)

| Criterio | Pendiente |
|---|---|
| 1 y 2 | Worker aio-pika que consuma `notif.<destino>` y llame a `entregar`; servicio nuevo en `docker-compose.prod.yml` con healthcheck |
| 4 | Reintentos en el ciclo (`scripts/planificador.py`): tomar con bloqueo las pendientes con `proximo_intento_entrega_at` vencido y menos de 3 intentos, en orden de registro, y llamar a `entregar`. Falta un método `tomar_pendientes_entrega` en `NotificacionRepository`, igual al de publicación |
| 6 | Las que quedaron `SIN_CALLBACK` no tienen próximo intento fijo: conviene que el ciclo también tome las publicadas, sin entregar, con menos de 3 intentos |
| 8 | Ya se cumple: `POST /notificaciones` no espera la entrega |
| Demo | Probar con los equipos falsos de `scripts/demo` |

## Notas

- `httpx` pasó de dependencia de desarrollo a de ejecución (el worker lo necesita).
- El timeout de 10 s es por operación (conexión, escritura y lectura), no total.
- Entre validar la URL y conectar, el nombre puede cambiar de dirección (DNS rebinding). No se cerró
  esa ventana: sería conectar a la IP ya validada.

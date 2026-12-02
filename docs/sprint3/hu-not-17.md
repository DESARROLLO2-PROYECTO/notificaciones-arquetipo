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

### Cómo usarlo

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

## Worker y reintentos (Rubio)

| Criterio | Cómo se cumple |
|---|---|
| 1 y 2 | `scripts/worker_entregas.py` consume `notif.<destino>` de a un mensaje, llama a `entregar` y confirma (ack) siempre: con cualquier resultado, con un cuerpo inválido o ante un error inesperado (se registra sin el cuerpo del mensaje) |
| 4 | Cada ciclo del planificador (5 min) corre la tarea `entregas`: toma con bloqueo las notificaciones publicadas, sin entregar, con menos de 3 intentos y próximo intento vencido, en orden de registro, y llama a `entregar` con el mismo id |
| 6 | `SIN_CALLBACK` no toca la fila: su próximo intento sigue vencido y el ciclo la retoma hasta que el destino registre o reactive un callback |
| 7 | Una ya entregada no se vuelve a tomar ni a enviar |
| 8 | `POST /notificaciones` no espera la entrega: la API toma la fila antes de publicar, así el worker, aunque reciba el mensaje antes del commit, espera a que quede publicada |

- `NotificacionRepository.tomar_pendiente_entrega(ahora, excluir)` devuelve el id de la siguiente
  pendiente con `FOR UPDATE SKIP LOCKED`. El ciclo la usa con `excluir` para no repetir en una
  misma pasada las que siguen sin callback.
- `app/infrastructure/entregas.py` tiene `entregar(id)` (la usa el worker) y
  `reintentar_entregas()` (la usa el ciclo): una transacción por notificación, hasta 20 por ciclo (cada POST espera hasta 10 s), solo de destinos con callback activo.
- El resumen del ciclo muestra `entregas=<cantidad entregadas>`.
- `docker-compose.prod.yml` levanta el servicio `worker` junto a la API y el planificador, con
  healthcheck por latido (`run/worker.latido`, cada 30 s).

### Cómo correrlo

```bash
python -m scripts.worker_entregas               # consume hasta recibir SIGTERM o Ctrl+C
python -m scripts.worker_entregas --verificar   # healthcheck: sale 0 si el latido es reciente
docker compose --profile worker up              # local: apagado por defecto para no quitarle
                                                # los mensajes al demo
```

Necesita `AMQP_URL`; sin ella termina con código 1.

## Notas

- `httpx` pasó de dependencia de desarrollo a de ejecución (el worker lo necesita).
- El timeout de 10 s es por operación (conexión, escritura y lectura), no total.
- Entre validar la URL y conectar, el nombre puede cambiar de dirección (DNS rebinding). No se cerró
  esa ventana: sería conectar a la IP ya validada.

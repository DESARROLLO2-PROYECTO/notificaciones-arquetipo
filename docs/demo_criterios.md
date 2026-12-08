# Demo técnica por criterios de aceptación

Para el sprint review: `python -m scripts.demo.criterios` recorre una historia **criterio por
criterio**. Cada criterio muestra su texto del backlog, un comando de ejemplo (curl o consola) que
se puede copiar y pegar, la respuesta real del servicio y la evidencia en la base de datos o en los
registros. Termina con un resumen de ✓ y ✗. Es distinto de `docs/demo.md`, que cuenta un recorrido
de equipos falsos; este va por los criterios de cada historia.

## Cómo correrla

Solo hace falta Docker y, desde la raíz del repositorio:

```bash
uv run python -m scripts.demo.criterios --hu 05              # una historia
uv run python -m scripts.demo.criterios --hu sprint          # las de los Sprints 2 a 4
uv run python -m scripts.demo.criterios --hu 01 --solo 3,6   # solo algunos criterios
```

Cada ejecución crea un stack aparte (proyecto de Compose `notif-demo`, API en el puerto 8190,
RabbitMQ en el 5772, configurado con `.env.example`), genera sus llaves, corre la historia sobre
datos vacíos y **lo borra todo al terminar**, también si se interrumpe con Ctrl+C. No lee ni
modifica el `docker compose` propio, su base, sus colas, el `.env` ni `.demo.env`.

Para exponer varias historias seguidas sin esperar a que levante cada vez:

```bash
uv run python -m scripts.demo.criterios --hu 05 --mantener   # deja el stack arriba
uv run python -m scripts.demo.criterios --hu 03 --mantener   # lo reutiliza, con datos vacíos
uv run python -m scripts.demo.criterios --bajar              # al final: lo borra
```

Si se cierra la terminal a la mitad, `--bajar` limpia lo que haya quedado. Para copiar los
comandos que muestra la demo, en otra terminal se pegan las líneas de «Preparación» que imprime
al empezar (solo sirven mientras el stack está arriba).

Con pausas (Enter para avanzar) por defecto; `--rapido` las quita. Otras opciones: `--sin-color`,
`--conservar` (HU-11: no desactivar las llaves que crea la demo), `--sin-parar-bd` (no apagar la
base de datos ni RabbitMQ) y `--hilos N` (HU-01 criterio 6: solicitudes simultáneas, 10 por
defecto).

### Contra un servicio ya levantado

`--en-mi-stack` usa el `docker compose` propio y **deja datos en él**: `--preparar` crea las llaves
en `.demo.env` (solo la primera vez) y `--vaciar` borra sus notificaciones, alertas, callbacks y
destinatarios antes de cada historia. En ese caso el `.env` debe apuntar al RabbitMQ local: con la
URL de CloudAMQP la demo publicaría en el broker compartido. Con `--url http://host:puerto` se usa
otra instancia, con las llaves en `DEMO_LLAVE_INVENTARIO`, `DEMO_LLAVE_FABRICACION` y
`DEMO_LLAVE_ADMIN`.

La evidencia en la base de datos y los registros usa `docker compose` en la carpeta actual: sirve
con la API local. Contra otra IP la demo funciona, pero omite esas partes y lo dice. La HU-11
necesita el `docker compose` local porque se demuestra con las herramientas de consola del servicio.

## Demo de los Sprints 2 y 3

`--hu sprint` recorre HU-NOT-05, 06, 03, 13, 16, 17, 07 y 08, en ese orden: reportar, publicar,
configurar, entregar y consultar. También se piden sueltas (`--hu 16`): ninguna depende de otra.

- Algunos criterios apagan un momento la base o RabbitMQ del stack de la demo.
- Donde habría que esperar minutos (expiración, reintentos), la demo adelanta la fecha en la base
  y lo dice en pantalla. HU-NOT-10 no existe todavía: el filtro `leida` se prueba igual.

### Entrega a un callback real (HU-NOT-17)

El callback debe ser una URL https pública, así que para ver una entrega exitosa se abre un túnel
hacia el receptor local de la demo. En otra terminal:

```bash
docker run --rm --network host cloudflare/cloudflared:latest tunnel --url http://127.0.0.1:8099
```

Con la dirección `https://....trycloudflare.com` que imprime:

```bash
uv run python -m scripts.demo.criterios --hu 17 --receptor-url https://....trycloudflare.com
```

El túnel es de un tercero y expone solo el receptor de la demo; ciérrelo al terminar (Ctrl+C).
Sin `--receptor-url`, la historia muestra los fallos, los reintentos y las pendientes, y omite los
criterios que necesitan una entrega exitosa (1, 2 y 7, y el final del 6).

| Historia | Criterios | Observación |
|---|---|---|
| HU-NOT-05 | 8 | El correo del criterio 8 lo cubren las pruebas de HU-NOT-04 |
| HU-NOT-06 | 8 | Una sola alerta del tipo: antes de cada escena se cierra la que quede abierta |
| HU-NOT-03 | 8 | El 3 es de configuración: solo se comprueba que el contrato no exponga el broker |
| HU-NOT-13 | 6 | |
| HU-NOT-16 | 8 | |
| HU-NOT-17 | 8 | 1, 2, 7 y parte del 6 necesitan el túnel |
| HU-NOT-07 | 10 | |
| HU-NOT-08 | 5 | `leida=true` se marca en la base |

## HU-NOT-11: generar y desactivar API Keys

| Criterio | Qué se hace | Qué se comprueba |
|---|---|---|
| 1. Generación | `crear_api_key --rol inventario` | ID y llave una sola vez; 32 bytes; en la base solo el SHA-256, el rol, la fecha y `activa` |
| 2. Rol inválido | `crear_api_key --rol marciano` | "Rol no válido" y ninguna fila nueva |
| 3. Máximo dos activas | Se crea hasta tener dos y una tercera | "Ya existen dos llaves activas para este rol" |
| 4. Desactivación | La llave entra (200), se desactiva, ya no entra (401), se rota | El registro se conserva con `activa=f` y se libera un cupo |
| 5. Sin secretos | Búsqueda de las llaves completas | 0 coincidencias en los registros y en la tabla `api_keys` |
| 6. Llave administrativa | La llave `notificaciones` ejecuta el ciclo | 200 con la llave de administración y 403 con la de otro rol |

Las llaves que crea la demo se desactivan al terminar, así que no consume cupos de los roles. El
comando `listar_api_keys` (`docker compose exec -T api python -m scripts.listar_api_keys`) muestra
las llaves con ID, rol, prefijo y estado, nunca su valor.

## HU-NOT-01: reportar stock bajo

| Criterio | Qué se hace | Qué se comprueba |
|---|---|---|
| 1. Registro | `POST /notificaciones` con stock bajo (insumo y producto) | UUID, destino por tipo, datos guardados sin el mensaje, alerta activa |
| 2. Respuesta 201 | La misma solicitud | 201 y "Notificación registrada correctamente" |
| 3. Duplicado | Se repite el evento | 200, `duplicada`, mismo id, una sola notificación en la base |
| 4. Datos inválidos | 16 solicitudes mal formadas | 422, el mensaje y los campos con error; nada se registra |
| 5. Forma, no verdad | `stockActual` mayor que `stockMinimo` | Se procesa igual (201) |
| 6. Concurrencia | 10 solicitudes simultáneas | Una responde 201 y nueve 200 con el mismo id; una notificación y una alerta |
| 7. Falla interna | Se apaga la base de datos un momento | 500 con el mensaje controlado; nada a medias; el servicio se recupera |
| 8. Registro | Cuatro eventos del mismo artículo | `REGISTRADA`, `ALERTA_YA_ACTIVA`, `RECHAZADA` y `ALERTA_CERRADA` con tipo, destino, clave e id |

El criterio 7 apaga y enciende `db` con `docker compose stop db` y `start db`. Para saltarlo,
`--sin-parar-bd`; la prueba automática `test_falla_interna_500` también lo cubre.

## Cómo se mantiene al día

`tests/integration/test_demo_criterios.py` ejecuta las dos historias completas contra Postgres real,
con las herramientas de consola y el SQL resueltos en proceso. Si el servicio cambia y un criterio
deja de cumplirse, el CI lo avisa. Para sumar otra historia, se agrega una función en
`scripts/demo/criterios.py` o en `scripts/demo/historias/` y se registra en `HISTORIAS`.
Las historias de los Sprints 2 a 4 las cubre `tests/integration/test_demo_sprint.py`, con RabbitMQ
real y el worker en un hilo.

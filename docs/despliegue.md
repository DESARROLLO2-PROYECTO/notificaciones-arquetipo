# Despliegue en la EC2

Lo despliega `.github/workflows/cd.yml` cuando el CI de `main` termina bien: copia
`docker-compose.prod.yml`, el `Caddyfile` y la carpeta `monitoreo/` a `~/notificaciones/`, descarga la imagen del commit,
levanta todo y verifica `/health` (en el servidor y por HTTPS).

## Qué corre

| Servicio | Qué es | Notas |
|---|---|---|
| `db` | PostgreSQL 16 | Volumen `notif_pgdata`. Sin puertos hacia afuera |
| `api` | La API (FastAPI) | Aplica las migraciones al arrancar. Escucha solo en `127.0.0.1:8090` |
| `planificador` | Misma imagen, otro proceso | Cada `CICLO_INTERVALO_S` (300 s) cierra alertas vencidas y reintenta publicaciones, entregas y correos pendientes |
| `worker` | Misma imagen, otro proceso | Lee la cola de cada destino y entrega cada notificación al callback de su equipo (HU-NOT-17) |
| `caddy` | Proxy inverso con HTTPS | Puertos 80 y 443; pide y renueva los certificados (Let's Encrypt) de la API y de Grafana. Volumen `caddy_data`. Bloquea `/metrics` desde afuera |
| `prometheus` | Monitoreo | Lee `/metrics` de la API y los recursos del servidor cada 15 s; guarda 15 días (máximo 1 GB). Volumen `prometheus_data`. Sin puertos |
| `node-exporter` | Monitoreo | CPU, memoria, disco y red del servidor, leídos del host en modo lectura. Sin puertos |
| `grafana` | Monitoreo | `https://grafana.<DOMINIO>`, usuario `admin`. Dashboards "Notificaciones · Servicio" y "Notificaciones · Servidor", cargados desde `monitoreo/grafana`. Volumen `grafana_data` |

El broker (CloudAMQP) y el correo (Brevo) son servicios externos: no corren en la EC2.

La instancia es una **t3.small** (2 vCPU, 2 GB) desde el 8 de diciembre de 2026: con la t3.micro
(1 GB) quedaban unos 217 MB libres, sin espacio para el monitoreo. Prometheus y Grafana tienen un
límite de 300 MB cada uno y node-exporter de 64 MB; en la prueba local usaron unos 155 MB entre los
tres.

## `~/notificaciones/.env` (no se sube a git)

El CD se detiene con un aviso si faltan `AMQP_URL`, `DOMINIO`, `CICLO_INTERVALO_S` o
`GRAFANA_ADMIN_PASSWORD`.

| Variable | Valor |
|---|---|
| `DATABASE_URL`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Base de datos (ya existen) |
| `LOG_LEVEL`, `API_PORT` | `INFO`, `8090` (ya existen) |
| `API_IMAGE` | Lo reescribe el CD con el tag del commit |
| `AMQP_URL` | URL `amqps://...` de CloudAMQP (secreto) |
| `AMQP_TIMEOUT_S` | `10` |
| `CICLO_INTERVALO_S` | `300` |
| `BREVO_API_KEY`, `BREVO_REMITENTE_EMAIL`, `BREVO_REMITENTE_NOMBRE`, `BREVO_TIMEOUT_S` | Correo de HU-NOT-04 (la llave es secreta). Sin ellas la API arranca, pero los correos fallan |
| `DOMINIO` | `3-147-227-180.sslip.io` (nombre que apunta a la IP del servidor) |
| `GRAFANA_ADMIN_PASSWORD` | Clave del usuario `admin` de Grafana (secreto). Grafana la usa solo la primera vez que arranca |

Para crear la clave de Grafana sin que pase por ningún chat ni archivo del repositorio:

```bash
cd ~/notificaciones
printf 'GRAFANA_ADMIN_PASSWORD=%s\n' "$(openssl rand -base64 24 | tr -d '/+=')" >> .env
```

Si después se cambia en el `.env`, Grafana no la toma: hay que cambiarla desde su interfaz o con
`docker compose -f docker-compose.prod.yml exec grafana grafana cli admin reset-admin-password <clave>`.

## Antes del primer despliegue con HTTPS

1. **Security group** (`notif-sg`, `us-east-2`): ya tiene reglas de entrada para TCP **80** y
   **443** desde `0.0.0.0/0`. El 80 hace falta para que Let's Encrypt valide el dominio y para
   redirigir a HTTPS. Después del primer despliegue con HTTPS se puede **cerrar el 8090**: la API ya
   solo escucha dentro del servidor.
2. **IP fija**: la instancia tiene una *Elastic IP* (`3.147.227.180`, etiqueta `notificaciones`,
   `us-east-2`), así que la IP ya no cambia si se detiene y se inicia. El dominio
   `3-147-227-180.sslip.io` resuelve a ella. Mientras la instancia esté apagada la Elastic IP se
   sigue cobrando; si ya no se usa, hay que liberarla. Si algún día cambia, se actualizan
   `DOMINIO` en el `.env` de la EC2, el secreto `EC2_HOST` de GitHub y la URL del contrato.
3. Variables nuevas en el `.env` (ya agregadas): `AMQP_URL`, `AMQP_TIMEOUT_S`, `CICLO_INTERVALO_S`
   y `DOMINIO`.

Con la IP anterior (`3-147-227-180.sslip.io`) se probó un Caddy temporal frente a la API anterior:
Let's Encrypt emitió el certificado (validez de 90 días, renovación automática) y `/health`
respondió 200 con el certificado verificado. Con la Elastic IP el dominio es nuevo, así que el
certificado se pide de nuevo en el primer despliegue: verifique que `/health` responda por HTTPS.

## Después del despliegue

```bash
cd ~/notificaciones
docker compose -f docker-compose.prod.yml ps              # los 8 servicios arriba
docker compose -f docker-compose.prod.yml logs --tail 20 planificador   # "Ciclo completado"
docker compose -f docker-compose.prod.yml logs --tail 20 caddy          # certificado obtenido

# Llaves de los equipos (se muestran una sola vez; entregarlas por un canal privado):
for rol in inventario fabricacion notificaciones; do
  docker compose -f docker-compose.prod.yml exec -T api python -m scripts.crear_api_key --rol $rol
done

curl https://3-147-227-180.sslip.io/health
curl -I https://grafana.3-147-227-180.sslip.io/login     # 200: Grafana responde por HTTPS
curl -o /dev/null -w '%{http_code}\n' https://3-147-227-180.sslip.io/metrics   # 404 desde afuera
```

En Grafana, la carpeta "Notificaciones" trae los dos dashboards. En Prometheus, los tres destinos
(`api`, `servidor` y `prometheus`) deben estar en `up`:

```bash
docker compose -f docker-compose.prod.yml exec prometheus wget -qO- localhost:9090/api/v1/targets | grep -o '"health":"[a-z]*"'
```

Cada rol admite dos llaves activas, para rotarlas sin cortar el servicio
(`scripts.desactivar_api_key --id N`).

## Si algo falla

- **El CD dice "Falta X en .env"**: agregar la variable y relanzar el workflow.
- **`/health` responde en el servidor pero no por HTTPS**: revisar el security group (80 y 443),
  que el dominio resuelva a la IP (`getent hosts $DOMINIO`) y `logs caddy`. Let's Encrypt limita los
  intentos fallidos repetidos: conviene corregir antes de reintentar muchas veces.
- **Grafana no abre por HTTPS**: el certificado de `grafana.<DOMINIO>` se pide aparte en el primer
  despliegue; revisar `logs caddy`. Si Grafana se reinicia sin parar, revisar `logs grafana` y que
  `GRAFANA_ADMIN_PASSWORD` esté en el `.env`.
- **Notificaciones que no salen a la cola**: `AMQP_URL` mal escrita o broker caído. La API sigue
  respondiendo 201 y el planificador las publica cuando el broker vuelve (3 intentos).
- **Volver atrás**: en el `.env`, poner el `API_IMAGE` de un commit anterior y
  `docker compose -f docker-compose.prod.yml up -d`.

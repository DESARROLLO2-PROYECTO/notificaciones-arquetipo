# Notificaciones

[![CI](https://github.com/DESARROLLO2-PROYECTO/notificaciones-arquetipo/actions/workflows/ci.yml/badge.svg)](https://github.com/DESARROLLO2-PROYECTO/notificaciones-arquetipo/actions/workflows/ci.yml)

## 1. Qué es

Módulo de Notificaciones de Cutit Saws (Desarrollo de Software II, Equipo 5). Inventario y
Fabricación reportan eventos (stock bajo, condición urgente, acumulación de pedidos) y el módulo:

- valida la API Key y el rol de quien envía (HU-NOT-11 y 12);
- guarda la alerta, evita duplicados mientras siga activa y la cierra cuando el emisor avisa o
  cuando vence (HU-NOT-01, 02, 05 y 06);
- la publica en RabbitMQ y un worker la entrega al callback del equipo destino, con reintentos y
  firma HMAC (HU-NOT-03, 16 y 17);
- envía un correo por Brevo a los destinatarios suscritos al tipo (HU-NOT-04, 13, 14 y 15);
- permite consultar, filtrar, ver el detalle y marcar como leídas las notificaciones (HU-NOT-07
  a 10).

Las 17 historias están implementadas. El contrato para los otros equipos es
[`docs/api/README.md`](docs/api/README.md) (OpenAPI 0.10.0) y en producción se consulta en
`https://3-147-227-180.sslip.io/docs`.

## 2. Prerrequisitos

- Docker 29
- Docker Compose v2 o superior
- uv 0.13
- Python 3.12 (uv lo descarga si falta)

## 3. Quick start

```bash
git clone <URL_DEL_REPO> notificaciones && cd notificaciones
cp .env.example .env          # cambia las claves de ejemplo
docker compose up --build     # API, PostgreSQL y RabbitMQ
```

En otra terminal:

```bash
curl -i http://localhost:8090/health
docker compose exec api python -m scripts.crear_api_key --rol inventario   # la llave se muestra una sola vez
```

El puerto publicado es el 8090 (`API_PORT` en `.env`); dentro del contenedor la API escucha en el
8000. Swagger en http://localhost:8090/docs. Todos los endpoints salvo `/health` piden la cabecera
`X-API-Key`; los roles son `inventario`, `fabricacion` y `notificaciones` (administración). Las
llaves se administran con `scripts.crear_api_key`, `scripts.listar_api_keys` y
`scripts.desactivar_api_key`.

Procesos opcionales en local: `docker compose --profile planificador up` agrega el ciclo cada 5
minutos (cierra alertas vencidas y reintenta pendientes) y `--profile worker` el worker de entregas.
La cola está descrita en [docs/sprint2/cola.md](docs/sprint2/cola.md).

## 4. Producción

Una EC2 t3.small con IP elástica y Docker Compose (`docker-compose.prod.yml`), con 8 contenedores:

| Servicio | Qué hace |
|---|---|
| `caddy` | HTTPS automático (Let's Encrypt); lo único expuesto, en 80 y 443 |
| `api` | La API; corre las migraciones al arrancar |
| `worker` | Entrega cada notificación al callback de su equipo |
| `planificador` | Ciclo cada 5 minutos: alertas vencidas y reintentos |
| `db` | PostgreSQL 16 con volumen persistente |
| `prometheus` | Lee `/metrics` de la API cada 15 s |
| `node-exporter` | CPU, memoria, disco y red del servidor |
| `grafana` | Dashboards "Notificaciones · Servicio" y "Notificaciones · Servidor" en `https://grafana.<DOMINIO>` |

Afuera quedan CloudAMQP (RabbitMQ), Brevo (correo) y los callbacks de cada equipo. Cada merge a
`main` despliega solo (`.github/workflows/cd.yml`). Variables, pasos, verificación y solución de
problemas en [docs/despliegue.md](docs/despliegue.md); la configuración del monitoreo está en
`monitoreo/`.

## 5. Demos

| Demo | Para qué | Guía |
|---|---|---|
| `scripts.demo.final` | Presentación final: los flujos de las 17 historias contra la API desplegada, con un correo real | [docs/demo_final.md](docs/demo_final.md) |
| `scripts.demo.criterios` | Sprint review por criterios de aceptación, en un stack aislado | [docs/demo_criterios.md](docs/demo_criterios.md) |
| `scripts.demo` | Inventario y Fabricación falsos usando el módulo | [docs/demo.md](docs/demo.md) |

## 6. Tests locales

```bash
uv sync
uv run pytest                    # unitarios + integración
uv run pytest tests/unit         # solo unitarios (sin BD ni Docker)
```

La integración usa testcontainers con `postgres:16.15-alpine` y `rabbitmq:3.13.7-alpine` (propios,
no el compose ni CloudAMQP) y requiere Docker; sin él esas pruebas se omiten en local, pero en CI
rompen el build. Para ver por qué se omitieron: `uv run pytest -rs`; para que fallen en vez de
omitirse: `CI=1 uv run pytest`. Las pruebas de integración también validan cada respuesta contra
`docs/api/openapi.json`.

## 7. Cobertura

```bash
uv run pytest --cov=app --cov=scripts --cov-report=term-missing --cov-report=html --cov-fail-under=80
uv run coverage report --include='app/domain/*,app/api/schemas.py' --fail-under=100
```

El reporte HTML queda en `htmlcov/index.html`.

## 8. Integración y despliegue continuos

`.github/workflows/ci.yml` corre en push a cualquier rama y en pull requests a `develop` y `main`.
Los pasos van en orden y el primero que falla detiene el resto:

1. Pruebas unitarias.
2. Cobertura: global >= 80 % y 100 % en domain y schemas.
3. ruff, mypy e import-linter (`uv run lint-imports`).
4. Build de la imagen Docker.
5. Validación de los compose.
6. Análisis en SonarCloud.
7. Publicación en Docker Hub.

El resultado se ve en la pestaña Actions del repositorio.

SonarCloud requiere el secret `SONAR_TOKEN` y la variable de repo `SONAR_ENABLED=true`; sin la
variable el paso se omite. Un quality gate en rojo hace fallar el CI (`sonar.qualitygate.wait=true`),
así que no se despliega nada que no lo pase.

Docker Hub publica la imagen (`<usuario>/notificaciones:<sha>` y `:<rama>`) solo en push a `develop`
o `main` y con la variable `DOCKERHUB_ENABLED=true` y los secrets `DOCKERHUB_USERNAME` y
`DOCKERHUB_TOKEN`.

`.github/workflows/cd.yml` despliega en la EC2 cuando el CI termina en verde sobre un push a
`main`: copia el compose, el Caddyfile y `monitoreo/` por SSH, levanta los contenedores y verifica
`/health`.

Flujo de trabajo:

- Cada integrante trabaja en su rama y abre el PR a `develop`.
- Qodo revisa el PR y otro integrante lo aprueba e integra con merge commit.
- `develop` y `main` están protegidas: 1 aprobación, que se descarta con commits nuevos, y sin push
  directo.

## 9. Estructura

```
app/main.py            bootstrap, routers, manejadores de error y /metrics
app/config.py          configuración (pydantic-settings)
app/api/               routers/ (equipos, notificaciones, destinatarios, callbacks, health),
                       schemas.py, deps.py (raíz de composición), contrato.py, webhooks.py
app/security/          verificación de la API Key y del rol
app/domain/            servicios de negocio, puertos (Protocols) y errores
app/infrastructure/    PostgreSQL (SQLAlchemy 2), RabbitMQ, Brevo, webhooks, métricas
app/cli/               administración de API Keys
scripts/               planificador, worker de entregas, llaves, OpenAPI y demos
migrations/            Alembic
monitoreo/             Prometheus y Grafana (datasource y dashboards)
docs/                  contrato, despliegue, demos y documentación por historia
tests/unit | integration
```

Más detalle en [`docs/arquetipo/02_blueprint.md`](docs/arquetipo/02_blueprint.md) y el modelo de
datos en [`docs/arquetipo/04_modelo_er.md`](docs/arquetipo/04_modelo_er.md).

## 10. Decisiones de arquitectura

Detalle en [`docs/arquetipo/01_validacion.md`](docs/arquetipo/01_validacion.md).

- **Capas:** `api` > `infrastructure` > `domain`. `lint-imports` lo verifica en CI con dos
  contratos: las capas solo dependen hacia abajo, y el dominio no importa sqlalchemy, fastapi ni
  pydantic.
- **Puertos:** el dominio define puertos (`Protocol`) y la infraestructura los implementa, así que
  el dominio se prueba sin base de datos ni red.
- **Inyección de dependencias** con `Depends`; `api/deps.py` es la raíz de composición.
- **Transacciones:** una por solicitud, con commit al final y rollback ante error.
- **API Keys:** se guardan solo como hash SHA-256, con dos llaves activas como máximo por rol.
- **Catálogo de tipos:** el tipo de notificación vive en la base de datos y define emisor, destino,
  clave de la alerta y tiempo de vencimiento.
- **Procesos:** API, worker y planificador son procesos separados con la misma imagen. Los
  pendientes se toman con `FOR UPDATE SKIP LOCKED`, así que dos ciclos no procesan lo mismo.
- **Contrato:** el contrato OpenAPI se versiona con semver (`app/api/contrato.py`) y una prueba
  falla si `docs/api/openapi.json` queda desactualizado.
- **Imagen:** Docker multi-stage, con versión fija y usuario no root.

Para añadir un endpoint, siga [`docs/api/README.md`](docs/api/README.md), sección "Para quien agrega
un endpoint".

## 11. Limitaciones

- Las migraciones corren en el `CMD` del contenedor de la API: válido con una sola réplica.
- Todo corre en una sola instancia: no hay alta disponibilidad, y PostgreSQL y el monitoreo
  comparten la máquina con la API.
- El monitoreo no envía alertas: los dashboards se revisan a mano en Grafana.

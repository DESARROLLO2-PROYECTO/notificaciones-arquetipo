# Demo de la presentación final

`scripts/demo/final.py` recorre todos los flujos del servicio contra la API desplegada, con
peticiones reales y una pausa (Enter) entre escenas para explicarlas:

| Escena | Historias | Qué se ve |
|---|---|---|
| El servicio está arriba | despliegue | `/health` por HTTPS |
| Seguridad | HU-NOT-11 y 12 | 401 sin llave, 403 si Fabricación reporta stock de insumos, 422 con datos inválidos |
| Destinatario de correo | HU-NOT-13 y 15 | Registra el correo de pruebas para `STOCK_BAJO_INSUMO` y lista los destinatarios |
| Stock bajo con decimales | HU-NOT-01 | 201 la primera vez, 200 sin duplicar la segunda; `4.123456` queda `4.1235` |
| Cola, webhook y correo | HU-NOT-03, 17 y 04 | Detalle con la fecha de publicación, la entrega al callback y el correo enviado por Brevo |
| Condición urgente y pedidos | HU-NOT-05 y 06 | Una alerta de Fabricación y una de acumulación de pedidos |
| Consultas | HU-NOT-07 a 10 | Listado filtrado, marcar como leída dos veces (conserva la fecha) y 404 para otro equipo |
| Resolución | HU-NOT-02 | El emisor resuelve las tres alertas |
| Limpieza | HU-NOT-14 | Deja el destinatario como estaba (lo desactiva si lo creó la demo) |

Al final conviene abrir Grafana (`https://grafana.3-147-227-180.sslip.io`, dashboard
"Notificaciones · Servicio") para ver el tráfico que acaba de generar.

## Cómo correrla

Desde la raíz del repositorio, en cualquier computador con `uv`:

```bash
export DEMO_LLAVE_INVENTARIO=...    # llave de rol inventario
export DEMO_LLAVE_FABRICACION=...   # llave de rol fabricacion
export DEMO_LLAVE_ADMIN=...         # opcional: rol notificaciones
uv run python -m scripts.demo.final --correo <correo de pruebas>
```

- `--sin-pausas` la corre de corrido; `--local` la corre contra el stack aislado de la demo
  (`http://localhost:8190`) en lugar de producción. Por seguridad no acepta otras direcciones.
- Las llaves se leen del entorno y nunca se imprimen. Para no dejarlas en el historial de la
  terminal, se pueden cargar con `read -s DEMO_LLAVE_INVENTARIO && export DEMO_LLAVE_INVENTARIO`.
- Para crear llaves solo para la demo (en la EC2) y retirarlas después, ver la sección "Llaves de
  los equipos" de `docs/despliegue.md`. Cada rol admite dos llaves activas.

## Antes de correrla en producción

- Las notificaciones son reales: llegan al callback de Inventario y de Fabricación, y el correo
  llega a todos los destinatarios suscritos a `STOCK_BAJO_INSUMO`. Avise a esos equipos.
- Cada ejecución usa un producto y una condición nuevos (`DEMO-<hora>`), así que no toca alertas
  reales. La acumulación de pedidos es una sola alerta por tipo: si ya había una activa, la demo
  no la resuelve.
- Para ensayarla sin tocar producción, use el stack aislado de la demo por criterios:

```bash
uv run python -m scripts.demo.criterios --hu 05 --mantener    # levanta el stack en el 8190
set -a; . ./.demo-aislado.env; set +a
uv run python -m scripts.demo.final --local --correo demo@example.com
uv run python -m scripts.demo.criterios --bajar
```

En el stack aislado no hay llave de Brevo, así que el paso del correo sale como "sin enviar"; todo
lo demás debe salir bien.

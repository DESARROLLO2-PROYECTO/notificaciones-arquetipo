# HU-NOT-16 Administrar la URL del callback

Responsable: Sebastián Calvo, rama `scalvo`.

Cada equipo registra la dirección https donde Notificaciones le entregará sus notificaciones
(HU-NOT-17). Hay un callback por equipo; con él se genera el secreto que el equipo usa para
verificar la firma HMAC de cada entrega.

## Endpoints

| Operación | Respuesta |
|---|---|
| `PUT /notificaciones/callbacks` `{"url": "https://..."}` | 201 la primera vez, con `id`, `url` y `secreto` (se muestra una sola vez); 200 al actualizar, sin secreto |
| `PUT` con `"regenerarSecreto": true` | 200 con un secreto nuevo (una sola vez); el anterior deja de servir |
| `GET /notificaciones/callbacks` | 200 con `url`, `activo` y `actualizadoAt`; nunca el secreto. 404 si no hay callback |
| `PATCH /notificaciones/callbacks` `{"activo": false}` | 200 "Callback desactivado" o "Callback activado"; 404 si no hay callback |

La llave de administración (`notificaciones`) debe indicar el equipo con `rol` (`inventario` o
`fabricacion`): en el cuerpo de `PUT` y `PATCH`, y como parámetro en `GET`. Con una llave de servicio
el campo se ignora y se usa siempre el rol de la llave.

## Tareas técnicas

| Tarea | Trabajo | Evidencia |
|---|---|---|
| TS-16-01 | Tabla del ER | Migración `0009_callbacks` y modelo `Callback` (`equipo_id` único, `secreto` de hasta 128) |
| TS-16-02 | Validar la URL | `app/domain/url_callback.py`: https, sin usuario, no localhost y solo direcciones públicas (también si el nombre resuelve a una privada) |
| TS-16-03 | Servicio | `app/domain/callback_service.py`: registrar, actualizar, consultar y activar o desactivar |
| TS-16-04 | Repositorio | `CallbackRepo`: alta con `ON CONFLICT DO NOTHING` y actualización con la fila bloqueada |
| TS-16-05 | Endpoints y contrato | `app/api/routers/callbacks.py`; contrato OpenAPI 0.5.0 |
| TS-16-06 | Pruebas | Unitarias (URL y servicio) e integración con PostgreSQL real, incluida una prueba con solicitudes simultáneas |

## Criterios de aceptación

| Criterio del backlog | Comportamiento implementado |
|---|---|
| 1. Registro | `PUT` guarda un único callback por equipo, activo, con `actualizadoAt` en UTC |
| 2. Primera vez | 201 con `id`, `url` y un secreto aleatorio de 43 caracteres (256 bits), "Callback registrado correctamente" |
| 3. Actualización | 200, cambia la URL y conserva el secreto, salvo `regenerarSecreto` en verdadero |
| 4. URL inválida | 422 "La URL del callback no es válida: debe ser una dirección https pública" con el motivo en `errores`. Cubre: no https, más de 2048 caracteres, usuario o contraseña, localhost, IP privada, de loopback, de enlace local, multicast o de metadatos de la nube (169.254.x.x), y un nombre que no resuelve o que resuelve a una dirección no pública |
| 5. Administración | Debe indicar `rol`; con otra llave el campo se ignora |
| 6. Consulta | `GET` sin secreto; 404 "El equipo no tiene un callback registrado" |
| 7. Desactivar | `PATCH` con `activo` en falso no borra: queda sin entregas. Actualizar la URL no lo reactiva |
| 8. Sin llave o falla | 401 "Acceso denegado"; falla interna 500 "No fue posible procesar el callback, intente de nuevo" sin registro parcial |

## Para HU-NOT-17

- El secreto está en `callbacks.secreto` en claro, porque hay que firmar con él.
- Antes de cada entrega, volver a validar la URL con `validar_url_callback` (la IP de un nombre puede
  cambiar). Para que no haya una ventana entre validar y conectar, conviene conectar a la dirección
  ya validada.
- Un callback con `activo` en falso se trata como si no existiera.

## Verificación

```bash
uv run pytest --cov=app
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports
```

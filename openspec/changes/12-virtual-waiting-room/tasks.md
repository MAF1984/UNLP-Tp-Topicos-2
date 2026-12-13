# Tasks

Todo se ejecuta y verifica dentro de Docker (`docker compose --profile test run --rm test-runner ...`). Cada grupo escribe primero los tests en rojo (TDD) y los confirma fallando antes de implementar. Antes de cada commit se corren `ruff`, `lint-imports` (con el `PYTHONPATH` del CI) y la suite sin filtrar la salida, para que un fallo corte la cadena. Los tests de integración que escriben en la base compartida con el stack de desarrollo usan SQL directo (sin outbox) y claves de Redis propias, para no competir con el relay ni con los consumidores de desarrollo.

## 1. Catalog: flag `requires_queue` y contrato de eventos

- [ ] 1.1 Tests en rojo de Catalog (`requires_queue` por defecto `false`; se crea y se edita por owner o admin y no por `client` (403); no se edita en un evento `CANCELLED`; se devuelve en las respuestas) y de la migración `0004` (`upgrade`, `downgrade` y reupgrade); implementar la migración expand-only, el modelo, las entidades y los esquemas, y verificar en verde.
- [ ] 1.2 Tests en rojo de los payloads (`published` y `updated` llevan `requires_queue`; editarlo en un evento publicado registra `updated` con `changed_fields = ["requires_queue"]`; editarlo en un borrador o sin cambio no registra nada; los samples compartidos y la validación de contrato incluyen el campo); implementar y verificar en verde.
- [ ] 1.3 Actualizar `docs/api/catalog.openapi.yaml` y verificar con `test_catalog_openapi_contract.py`, los samples de `tests/shared/catalog_event_samples.py` y `openapi-spec-validator`; agregar la nota aditiva al ADR 014 (campo `requires_queue` en v1).

## 2. Waiting Room: dominio y aplicación (sin infraestructura)

- [ ] 2.1 Crear el esqueleto del servicio `src/backend/waiting_room/` (paquete `waiting_room_app` con `domain`, `application`, `infrastructure`, `main.py`, `requirements.txt`, Dockerfile) y los contratos `import-linter` (dominio sin frameworks, aplicación sin infraestructura); test de arquitectura en rojo que falla sin los contratos y verificar en verde.
- [ ] 2.2 Tests unitarios en rojo con fakes (`QueueStore`, `TokenSigner`, `EventDirectory`, `Clock`) de `QueueService`: `join` ubica al final y es idempotente, evento sin cola (409 `QUEUE_NOT_REQUIRED`) o inexistente o cancelado (404 `EVENT_NOT_FOUND`), `position` (WAITING con `poll_after_ms` creciente y *jitter* acotado, ADMITTED, 404 `NOT_IN_QUEUE`), `leave`, límite de una consulta por segundo (429 con `Retry-After`) y FIFO entre varios usuarios; implementar `domain` y `application` y verificar en verde.
- [ ] 2.3 Tests unitarios en rojo de `AdmissionController`: tasa N por ciclo, tope K de activos, solo admite presentes (los ausentes > 60 s se quitan sin consumir cupo), vencimiento de tokens que libera cupos, `order.paid` y `order.failed` liberan de forma idempotente y la política de capacidad es un puerto fijo; implementar y verificar en verde.

## 3. Waiting Room: Redis, token y JWKS

- [ ] 3.1 Tests de integración en rojo contra un Redis real (`redis-queue` de pruebas) del adaptador `RedisQueueStore`: orden FIFO por contador, una posición por usuario, `join` y `leave` atómicos, aislamiento entre eventos, purga de ausentes y vencidos, y admisión que respeta N y K con dos controladores corriendo a la vez (sin sobreadmitir); implementar el adaptador con scripts Lua y verificar en verde.
- [ ] 3.2 Tests en rojo del firmador y verificador del token (ES256, claims `iss`, `aud`, `sub`, `evt`, `exp` de 10 min, `jti` y `kid`; JWKS sin material privado; rotación con clave anterior; arranque que falla sin clave si `WR_ALLOW_EPHEMERAL_KEY = false`); implementar `AdmissionTokenSigner` y `GET /.well-known/jwks.json` y verificar en verde.
- [ ] 3.3 Tests en rojo de degradación (`redis-queue` caído devuelve `QUEUE_UNAVAILABLE` sin tumbar `/health` ni el JWKS) y de la reconexión (la posición se recupera tras reiniciar el cliente); implementar el manejo de errores del adaptador y verificar en verde.

## 4. Waiting Room: API, consumidores y Compose

- [ ] 4.1 Tests de API en rojo (`join`, `position`, `leave`: 200, 204, 401, 403 `FORBIDDEN_ROLE`, 404, 409, 429 con `Retry-After` y 503; JWT de Identity validado por JWKS, `X-User-*` ignorado) y del `/health` y `/metrics`; implementar las rutas, el verificador del JWT y las métricas (`waiting_room_queue_length`, `waiting_room_admitted_total`, `waiting_room_active`, `waiting_room_abandoned_total`) y verificar en verde.
- [ ] 4.2 Tests en rojo con RabbitMQ real de los consumidores (`waiting-room.catalog-events` enlazada a `catalog.event.#` que proyecta `requires_queue` y el estado del evento, y `waiting-room.ticketing-events` enlazada a `ticketing.order.paid.v1` y `ticketing.order.failed.v1`; idempotencia, reintentos y DLQ como el patrón existente); implementar y verificar en verde.
- [ ] 4.3 Agregar `redis-queue` (AOF `everysec`, `noeviction`, sin puerto publicado) y `waiting-room` (puerto interno 8004, healthcheck, variables `WR_*`) a `docker-compose.yml`, y el servicio a los *jobs* de CI; escribir `docs/api/waiting-room.openapi.yaml` y validarlo con `openapi-spec-validator` y un test de contrato que compare rutas y parámetros con la app.

## 5. Ticketing: proyección y validación del token

- [ ] 5.1 Tests en rojo de la proyección (`event_sale.requires_queue` desde `published` y `updated`, idempotencia, un mensaje viejo no revierte uno nuevo, evento sin proyección tratado sin cola) y de la migración; implementar la migración expand-only, el puerto y el handler, y verificar en verde.
- [ ] 5.2 Tests en rojo del `AdmissionTokenVerifier` (firma, `aud`, `iss`, `exp`, `sub`, `evt`; JWKS cacheado sin llamadas por solicitud; refresco único ante un `kid` desconocido; sin claves y sin red devuelve `ADMISSION_UNAVAILABLE`); implementar el puerto y el adaptador y verificar en verde.
- [ ] 5.3 Tests de API en rojo de `POST /holds` (evento con cola: 403 `ADMISSION_REQUIRED` sin token, con token de otro usuario, de otro evento, vencido o mal formado; 201 con token válido; evento sin cola ignora el token; el reintento idempotente posterior al vencimiento devuelve el 201 original; `503 ADMISSION_UNAVAILABLE` solo en eventos con cola); implementar la validación dentro de la acción idempotente y verificar en verde.
- [ ] 5.4 Actualizar `docs/api/ticketing.openapi.yaml` (cabecera `X-Admission-Token`, errores 403 y 503) y verificar con `test_openapi_contract.py`, `test_contract_routes.py` y `openapi-spec-validator`.

## 6. Gateway

- [ ] 6.1 Tests en rojo de la tabla de rutas (las tres rutas del Waiting Room privadas, solo `client`, upstream `waiting-room`; 401 y 403 sin consultar al upstream; `X-Admission-Token` llega intacto a `ticketing`; el resto de las rutas no cambia); agregar las filas, el upstream `WAITING_ROOM_SERVICE_URL` y verificar en verde junto con la suite del Gateway.

## 7. Verificación de integración y documentación

- [ ] 7.1 Prueba de apertura simulada (`src/backend/e2e/waiting_room_smoke.py`) con 1.000 usuarios virtuales contra el stack real: las admisiones no superan N por segundo ni K activos, el orden es FIFO, quien no pasa por la cola recibe 403 `ADMISSION_REQUIRED`, otro evento sin cola mantiene su latencia (p95 de `POST /holds` menor a 400 ms) y un evento con `requires_queue = false` compra igual; medir y registrar los números.
- [ ] 7.2 Prueba de degradación y de recuperación con el stack real: con `redis-queue` detenido el `join` responde 503 `QUEUE_UNAVAILABLE`, quien ya tenía token compra y los eventos sin cola no se ven afectados; al volver `redis-queue` la fila continúa; correr `scripts/e2e_checkout.sh` para confirmar que los 5 recorridos y la verificación de seguridad siguen pasando.
- [ ] 7.3 Revisar el ADR 003 (rev. 3): corregir la premisa del token opcional, registrar qué se implementa (cola FIFO por evento, token ES256, controlador con N y K, *fail closed*) y qué se difiere (SSE, orden aleatorio previo, CAPTCHA, capacidad dinámica, límite por IP) con el motivo; actualizar ADR 001 (estado del servicio) y el README (variables `WR_*`, cómo ver la cola con `redis-cli` y cómo activar `requires_queue`).
- [ ] 7.4 Ejecutar `ruff`, `lint-imports`, los `openapi-spec-validator` y la suite completa con cobertura sin filtrar la salida; verificar que todo está en verde y que la cobertura del código nuevo cumple el umbral del proyecto.

## Workflow follow-up

- Abrir el PR hacia `Development` con código y tests en verde, enlazando el issue #25 (el issue se cierra a mano: el default del repo es `main`).
- Archivar el change tras la aprobación del revisor IA y del humano, y verificar el resultado archivado.

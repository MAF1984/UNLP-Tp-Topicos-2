# Tasks

Todo se ejecuta y verifica dentro de Docker (`docker compose --profile test run --rm test-runner ...`). Cada grupo escribe primero los tests en rojo (TDD) y los confirma fallando antes de implementar. Antes de cada commit se corre `ruff`, `lint-imports` y la suite sin filtrar la salida, para que un fallo corte la cadena.

## 1. Infraestructura de caché y decisiones

- [x] 1.1 Agregar el servicio `redis-cache` a `docker-compose.yml` (`maxmemory`, `allkeys-lru`, sin persistencia, healthcheck, sin puerto publicado), las variables `CACHE_*` en `catalog`, `ticketing` y `test-runner`, y `depends_on`; verificar con `docker compose config` y un test de integración que lee `CONFIG GET maxmemory-policy` (`allkeys-lru`) y `appendonly` (`no`) y confirma que es una instancia distinta de `redis`.
- [x] 1.2 Agregar `redis>=5.1.0` a los `requirements.txt` de Catalog y Ticketing y `redis` a los módulos prohibidos de `catalog_app.domain/application` y `ticketing_app.domain/application` en `pyproject.toml`; verificar con `lint-imports` y construyendo las imágenes.
- [x] 1.3 Revisar el ADR 004 (rev. 3: caché en el servicio dueño, claves, generación, invalidación por eventos y degradación) y documentar en el README las variables `CACHE_*`, cómo ver `X-Cache` y cómo vaciar la caché; verificar que los comandos documentados corren tal cual y que el ADR enlaza D1, D3, D5 y D8 de este design.

## 2. Núcleo de caché en Catalog

- [ ] 2.1 Tests unitarios en rojo del puerto `CachePort` y de `ReadThrough` con una caché en memoria (`HIT`, `MISS`, `STALE`, `BYPASS`; vencimiento blando y gracia; TTL con jitter entre ±15 %; el resultado de una carga no se guarda si la generación cambió); implementar `application/cache_ports.py` y `application/read_through.py` y verificar en verde.
- [ ] 2.2 Tests en rojo del single-flight (1.000 lecturas concurrentes de una clave vencida ejecutan un solo `loader` y devuelven el mismo valor; una falla del `loader` llega a todas las esperas y no queda guardada) y de la renovación en segundo plano (una sola por clave); implementar y verificar en verde.
- [ ] 2.3 Tests de integración en rojo del adaptador `RedisCache` contra `redis-cache` (JSON con vencimiento blando, TTL real = blando + gracia, `INCR` de generación y namespace, escritura condicional por script Lua, `MULTI` de invalidación); implementar `infrastructure/cache/redis_cache.py` y verificar en verde.
- [ ] 2.4 Tests en rojo del adaptador nulo y de `CACHE_ENABLED` (sin conexión, siempre `BYPASS`); implementar la configuración (`CACHE_*`) y verificar con tests de API.

## 3. Resiliencia y observabilidad en Catalog

- [ ] 3.1 Tests en rojo del plazo por operación, del circuit breaker (abre tras 5 fallos, no contacta a Redis mientras está abierto, medio abierto a los 10 s, cierra si responde) y del límite de concurrencia de lecturas directas; implementar el breaker y el semáforo y verificar en verde.
- [ ] 3.2 Test de integración en rojo con `redis-cache` inaccesible (URL a un puerto cerrado): las lecturas responden desde PostgreSQL con `X-Cache: BYPASS` y sin 5xx; implementar la degradación en el adaptador y verificar en verde.
- [ ] 3.3 Tests en rojo de las métricas (`cache_requests_total`, `cache_invalidations_total`, `cache_breaker_state`) en `GET /metrics` y de la cabecera `X-Cache`; implementar y verificar en verde y documentar en el README cómo ver `X-Cache` (con un `curl` que corra tal cual).
- [ ] 3.4 Test de Gateway en rojo que fija que una respuesta de `catalog` con `X-Cache` llega al cliente sin cambios; verificar en verde (el proxy ya copia las cabeceras no hop-by-hop) y documentar la cabecera en `docs/api/catalog.openapi.yaml`.

## 4. Catalog: detalle y listados cacheados

- [ ] 4.1 Tests de API en rojo del detalle (`MISS` y luego `HIT` con el mismo cuerpo para anónimo y cliente; borrador del owner `BYPASS` y 404 para el anónimo; 404 de evento inexistente no se guarda); implementar la lectura cacheada en `routes/events.py` y verificar en verde.
- [ ] 4.2 Tests de API en rojo de los listados (una entrada por combinación de filtros y paginación, TTL base de 30 s, la versión de namespace en la clave deja obsoletas todas las páginas); implementar y verificar en verde.
- [ ] 4.3 Test en rojo de la carrera lectura/invalidación (una invalidación entre la consulta a PostgreSQL y el guardado descarta el resultado y la lectura siguiente trae datos nuevos); verificar en verde con la generación de 2.3.
- [ ] 4.4 Tests de API en rojo de la grilla de asientos (`MISS` y luego `HIT` con los mismos 5.000 asientos, una entrada por sección, TTL base de 600 s, la grilla de un borrador es `BYPASS`, 404 no se guarda, clave con `seats-gen`); implementar en `routes/events.py` y verificar en verde.
- [ ] 4.5 Test de que `GET /events/mine`, los borradores y los errores no tocan la caché compartida, y de que el detalle y la grilla de un `PUBLISHED` son idénticos para cualquier actor; verificar en verde y actualizar `docs/api/catalog.openapi.yaml` con `X-Cache`.

## 5. Catalog: invalidación por eventos

- [ ] 5.1 Tests unitarios en rojo del manejador de invalidación (`published`, `updated`, `cancelled` → borrar detalle y subir el namespace de listados; solo `cancelled` sube `seats-gen`; `capacity_changed` → solo el detalle; entrega repetida idempotente; tipo desconocido ignorado con `WARNING`; payload sin `event_id` falla); implementar y verificar en verde con ejemplos de `tests/shared/catalog_event_samples.py`.
- [ ] 5.2 Test de topología en rojo y luego `ConsumerSpec` y `rabbitmq_topology.py` de Catalog (cola `catalog.cache-invalidation`, esperas `.wait.1` a `.wait.4`, DLQ, bindings `catalog.event.#` y `catalog.section.#`) más el consumidor con reintento y DLQ; verificar con tests contra el RabbitMQ de Compose, incluida la entrega de `capacity_changed` a la cola principal.
- [ ] 5.3 Integrar el consumidor en `BackgroundTasks` (arranca solo con `CATALOG_BACKGROUND_ENABLED` y `CACHE_ENABLED`); verificar con tests de API/integración que, con el broker caído, Catalog responde y los valores se renuevan por TTL.
- [ ] 5.4 Tests de integración en rojo con PostgreSQL, RabbitMQ y `redis-cache`: tras `updated`, `cancelled` y `capacity_changed` el detalle cambia en menos de 5 s, el evento cancelado deja de verse públicamente (detalle y grillas) y de aparecer en los listados, `updated` y `capacity_changed` conservan las grillas, la entrega triple no invalida otros eventos, `redis-cache` caído reintenta y un payload inválido termina en la DLQ con `x-attempt = 5`; verificar en verde.
- [ ] 5.5 Agregar una nota al ADR 014 (nuevo consumidor `catalog.cache-invalidation` y su efecto por tipo de evento); verificar que enlaza D6 de este design.

## 6. Ticketing: disponibilidad cacheada y compra sin caché

- [ ] 6.1 Replicar en Ticketing el puerto, `ReadThrough` y el adaptador Redis con su breaker y su semáforo; verificar con los mismos tests unitarios y de integración que en los grupos 2 y 3 (adaptados) y con `lint-imports`.
- [ ] 6.2 Tests de API en rojo de `GET /events/{id}/availability` cacheada (`MISS` y `HIT`, variante con y sin `include=seats` por separado, 404 y 422 no se guardan, un hold nuevo se refleja pasados 5 s); implementar en `AvailabilityService` y verificar en verde.
- [ ] 6.3 Tests en rojo del `after_commit` del `UnitOfWork` (fake y PostgreSQL: la acción corre solo si se confirmó y no corre ante un rollback) y de la invalidación de disponibilidad al aplicar `published`, `cancelled` y `capacity_changed` (un evento obsoleto no la dispara); implementar en `CatalogEventsHandler` y verificar en verde.
- [ ] 6.4 Tests en rojo de que la compra no lee de caché (una disponibilidad cacheada que muestra libre un asiento ya vendido no evita el 409 de `POST /holds`) y de `Cache-Control: no-store` en `POST /holds` y `DELETE /holds/{hold_id}` y `private, no-store` en `POST /orders` y `GET /orders/{order_id}`; implementar y verificar en verde.
- [ ] 6.5 Actualizar `docs/api/ticketing.openapi.yaml` (`X-Cache` en disponibilidad y `Cache-Control` en las rutas de compra); verificar con `test_openapi_contract.py` y `test_contract_routes.py`.

## 7. Verificación de integración

- [ ] 7.1 Ejecutar `ruff`, `lint-imports`, `openapi-spec-validator` de los 4 contratos y la suite completa con cobertura sin filtrar la salida; verificar que todo está en verde y que la cobertura del código nuevo cumple el umbral del proyecto.
- [ ] 7.2 Prueba acotada de carga con el stack arriba (script de la biblioteca estándar): con la caché caliente, el detalle de un evento por el Gateway tiene p95 menor a 200 ms y un hit ratio de al menos 90 % según las métricas; registrar los números en el PR.
- [ ] 7.3 Prueba de degradación de extremo a extremo: detener `redis-cache`, verificar que el detalle, el listado y la disponibilidad responden 200 desde PostgreSQL, volver a arrancarlo y verificar `HIT`; correr `scripts/e2e_checkout.sh` con la caché activa y verificar que los 5 recorridos y la verificación de seguridad pasan.

## Workflow follow-up

- Abrir el PR hacia `Development` con código y tests en verde, enlazando el issue #17 (el issue se cierra a mano: el default del repo es `main`).
- Archivar el change tras la aprobación del revisor IA y del humano, y verificar el resultado archivado.

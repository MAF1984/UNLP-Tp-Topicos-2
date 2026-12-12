# Tasks

Todo se ejecuta y verifica dentro de Docker (`docker compose run --rm <servicio> pytest ...`). Cada grupo escribe primero los tests en rojo (TDD) y los confirma fallando antes de implementar. Los tests de PostgreSQL y RabbitMQ usan el Compose del proyecto.

## 1. Contrato de eventos de Catalog (tests compartidos)

- [x] 1.1 Escribir `tests/shared/catalog_event_contract.py` (validador de los payloads de `published`, `cancelled`, `updated` y `capacity_changed`, y del envelope, junto a `envelope_contract.py`) y `tests/shared/test_catalog_event_contract.py` con casos válidos, campo faltante y campo extra ignorado; verificar con `pytest tests/shared/test_catalog_event_contract.py`.
- [x] 1.2 Agregar al validador la verificación de tamaño (4 secciones × 5.000 asientos < 2 MiB serializado en JSON compacto) y cubrirla con un test; verificar que el test pasa y que falla si se agrega un campo de 1 MiB al payload de ejemplo.
- [x] 1.3 Crear los payloads de ejemplo (`tests/shared/catalog_event_samples.py`) usados por productor y consumidor; verificar que todos pasan 1.1.

## 2. Catalog: outbox, payloads enriquecidos y `catalog.event.updated.v1`

- [x] 2.1 Test en rojo de migración (`test_catalog_postgres_integration.py`): `upgrade head` crea `seq`, `trace_id`, `attempts`, `last_error` e `ix_catalog_outbox_unpublished`, marca las filas previas como publicadas (`last_error = 'pre-relay'`) y `downgrade` revierte; luego escribir `alembic/versions/0002_outbox_relay_columns.py` y verificar el test en verde (D4).
- [x] 2.2 Tests unitarios en rojo (`test_catalog_events_unit.py`) de que `publish_event` y `cancel_event` encolan el payload completo de `catalog-event-relay` (incluidos `seats` de las secciones numeradas) y pasan el `trace_id`; implementar el snapshot único de evento en `event_service.py` y los `seats` en el payload de publicación (consulta de asientos por sección en el puerto `SectionRepositoryPort`); verificar en verde y contra `tests/shared/catalog_event_contract.py`.
- [x] 2.3 Tests unitarios en rojo de `catalog.event.updated.v1` (cambio de título en `PUBLISHED`, edición de `DRAFT` sin evento, edición sin cambios sin evento, `changed_fields`); implementar la comparación de snapshots en `update_event` y verificar en verde.
- [x] 2.4 Extender `OutboxPort.enqueue` y `PostgresOutboxRepository` con `trace_id` opcional y `OutboxModel` con las columnas nuevas; verificar con el test de integración de PostgreSQL (fila con `trace_id` y `attempts = 0`).

## 3. Catalog: relay a RabbitMQ y degradación

- [x] 3.1 Tests unitarios en rojo del `OutboxRelay` de Catalog con `FakePublisher` y un `FakeRelayUnitOfWork` (orden por `seq`, marca `published_at` solo tras confirmar, corte en la primera falla con `attempts`/`last_error`, `UnroutableEventError` del publicador deja `published_at` nulo y `last_error` con `UNROUTABLE`, no publica el seq siguiente mientras el anterior es no ruteable, `trace_id` generado si es nulo, envelope y `version` desde el sufijo `.v<N>`); implementar `application/outbox_relay.py` y los puertos nuevos en `application/ports.py`; verificar en verde.
- [x] 3.2 Test de integración en rojo de `PostgresOutboxRelayStore` (dos relays en paralelo no publican la misma fila: `FOR UPDATE SKIP LOCKED`; orden por `seq`); implementar el adaptador en `infrastructure/db/repositories.py` y verificar en verde.
- [x] 3.3 Agregar `aio-pika>=9.4.0` a `src/backend/catalog/requirements.txt`; implementar `rabbitmq_publisher.py` (publisher confirms, persistente, routing key = tipo, header `x-trace-id`) y `rabbitmq_topology.py` (solo `declare_exchange` idempotente); verificar con tests de integración contra el RabbitMQ de Compose que (a) el mensaje llega a una cola temporal enlazada a `catalog.event.#`, (b) sin cola enlazada `publish(mandatory=True)` con confirms levanta `UnroutableEventError` y el relay deja la fila pendiente con `attempts = 1` y `last_error` `UNROUTABLE`, y (c) al enlazar la cola, la siguiente corrida publica y marca la fila (D14).
- [x] 3.4 Test en rojo y luego `infrastructure/background.py` + `lifespan` en `main.py`: con `CATALOG_BACKGROUND_ENABLED` distinto de `true` no hay conexión al broker; con `true` publica; con el broker caído la app responde `GET /health` y los `POST /events/{id}/publish` y reintenta cada 5 s; verificar con tests de API y con la prueba de parada/arranque de RabbitMQ (extender `test_rabbitmq_integration.py` o su equivalente de Catalog).
- [x] 3.5 Agregar `RABBITMQ_*`, `EVENTS_EXCHANGE`, `CATALOG_BACKGROUND_ENABLED` y `depends_on` de `rabbitmq` en `service_healthy` (sin depender de `ticketing`: D14 evita la pérdida por orden de arranque) al servicio `catalog` de `docker-compose.yml`, y `aio_pika`/`asyncpg` a los contratos `import-linter` de `catalog_app.domain` y `catalog_app.application`; verificar con `docker compose config` y `lint-imports`.

## 4. Ticketing: esquema y proyección

- [x] 4.1 Test de migración en rojo (`test_migration_*`): `event_sale`, `zone_inventory.capacity_event_at` e `ix_orders_user_created` existen tras `upgrade head` y desaparecen con `downgrade`; escribir `alembic/versions/0006_event_sale_y_proyeccion_catalog.py` y verificar en verde.
- [x] 4.2 Definir el puerto `CatalogProjection` en `application/ports.py` y agregarlo al `UnitOfWork`; implementar los fakes en `tests/ticketing/fakes_ticketing.py`; verificar con `test_app_ports.py` y `test_domain_purity.py` (sin imports de infraestructura).
- [x] 4.3 Tests de integración PostgreSQL en rojo del adaptador (`adapters/postgres/catalog_projection.py`): proyección de un evento mixto, idempotencia (`ON CONFLICT DO NOTHING`), 5.000 asientos en una transacción con `unnest` por lotes, `last_event_at`, `capacity_event_at` y la sentencia de capacidad de D8 (aumento, reducción normal y reducción por debajo de `held + sold`, con el invariante `capacity = available + held + sold`); implementar y verificar en verde.

## 5. Ticketing: consumidor de eventos de Catalog

- [x] 5.1 Tests unitarios en rojo de la capa anticorrupción (`application/catalog_contract.py`): mapeo de D2 (`section_type`→`type`, `price_cents`→`price_minor`, `GENERAL`→zona), campos desconocidos ignorados, `InvalidCatalogEvent` ante campos faltantes; implementar y verificar contra los ejemplos de 1.3.
- [x] 5.2 Tests unitarios en rojo de `CatalogEventsHandler` con fakes: `published`, `cancelled` (con y sin `event_sale` previo), `capacity_changed` (incluida `SectionNotProjected`), `updated` (sin efecto), eventos obsoletos (D7); implementar el handler y verificar en verde.
- [x] 5.3 Test en rojo y luego implementar `ConsumerSpec("ticketing.catalog-events", ["catalog.event.#", "catalog.section.#"])` en `rabbitmq_topology.py` y generalizar `BackgroundTasks` para arrancar un consumidor por spec; verificar con un test de topología (colas, esperas `.wait.1`–`.wait.4` y DLQ declaradas; `capacity_changed` llega a la cola principal).
- [x] 5.4 Tests de integración en rojo con PostgreSQL y RabbitMQ: entrega triple de `published` produce un solo efecto, `capacity_changed` antes de `published` se reintenta y se aplica, payload inválido llega a `ticketing.catalog-events.dlq` con `x-attempt = 5` y log `ERROR`; verificar en verde (`test_event_consumer.py` y nuevo `test_catalog_events_pg.py`).
- [x] 5.5 Test de topología: cada tipo de evento de Catalog (`published`, `cancelled`, `updated`, `capacity_changed`) es ruteable a `ticketing.catalog-events` con sus bindings; verificar que agregar un tipo sin binding hace fallar el test (D14, cabeza de línea).

## 6. Ticketing: ventas sobre eventos cancelados

- [x] 6.1 Tests en rojo (`test_app_hold_service.py`, `test_api_holds.py`): `create_hold` sobre un `event_sale` `CANCELLED` lanza `EventNotOnSale` y responde 409 `EVENT_NOT_ON_SALE` sin crear hold; sin fila de `event_sale` el comportamiento actual no cambia; con un hold previo la orden se crea normalmente; implementar el error de dominio, el mapeo en `api/errors.py` y la consulta en `HoldService.create_hold`; verificar que toda la suite de holds existente sigue en verde.

## 7. Ticketing: lecturas de disponibilidad y órdenes

- [x] 7.1 Tests de integración en rojo de `GET /events/{event_id}/availability` (evento mixto, hold vencido cuenta como disponible, evento cancelado, evento desconocido 404 `EVENT_NOT_FOUND`, UUID inválido 422, `include=seats`); implementar `application/availability_service.py`, la consulta en el adaptador y `api/routes/availability.py` (sin `purchaser`); verificar en verde.
- [x] 7.2 Tests en rojo de `GET /orders` (paginación, última página parcial, filtro `status`, cliente sin órdenes, 422 por parámetros inválidos, 401/403, aislamiento entre clientes, `Cache-Control: private, no-store`); implementar `OrderRepository.list_by_user`, el caso de uso, la vista de lista (sin tickets) y la ruta; verificar en verde (`test_orders_repositories.py`, `test_api_*`).
- [x] 7.3 Actualizar `docs/api/ticketing.openapi.yaml` (ambos endpoints, `EVENT_NOT_ON_SALE`, `EVENT_NOT_FOUND`) y `docs/api/catalog.openapi.yaml` (payloads de eventos en descripción); verificar con `test_openapi_contract.py` y `test_contract_routes.py`.

## 8. Gateway

- [x] 8.1 Tests en rojo de la tabla de rutas (`tests/gateway`): `GET /events/{event_id}/availability` público a `ticketing`, `GET /orders` solo `client`, `GET /events/{event_id}` y `/events/{event_id}/sections` siguen en `catalog`; agregar las dos filas en `route_table.py` y verificar en verde junto con la suite del Gateway.

## 9. Retiro de la siembra manual y e2e

- [x] 9.1 Eliminar `catalog_seed_fake.py`, `scripts/seed_catalog.py`, `scripts/catalog_event_sample.json` y la excepción `E501` de `pyproject.toml`; migrar `tests/ticketing/test_seed_catalog.py` y los tests que sembraban con el adaptador a un helper de tests que invoca al `CatalogEventsHandler` real; verificar con `grep -R "seed_catalog\|catalog_seed_fake"` sin resultados fuera de `openspec/changes/archive` y con la suite de Ticketing en verde.
- [x] 9.2 Reescribir `scripts/e2e_checkout.sh` para crear, dotar de secciones y publicar un evento por el Gateway, esperar su proyección con `GET /events/{id}/availability` y completar la compra; actualizar `docs/mockups/E1-byteticket-mockups.md`; verificar ejecutando el script contra el Compose levantado de cero (`docker compose down -v && docker compose up -d`).

## 10. Documentación de arquitectura

- [x] 10.1 Redactar `docs/adr/014-Contrato de eventos de Catalog y su consumo.md` (payloads, versionado aditivo, `updated.v1`, orden por `occurred_at`, tamaño); verificar que enlaza D2, D3, D5 y D7 de este design y que figura en el índice del README.
- [x] 10.2 Actualizar ADR 009 (el relay de Catalog), ADR 011 rev. 3 (retiro de la limitación temporal y política de reducción de capacidad), y agregar notas en ADR 004 (`catalog.event.updated.v1` como `event.updated`) y ADR 007 (contrato confirmado de `published`/`cancelled`); verificar con una revisión cruzada de que ningún ADR contradice el design.
- [x] 10.3 Actualizar el README de operación (variables nuevas, comportamiento ante mensajes no ruteables y flujo e2e sin siembra) y el diagrama de arquitectura si cambia; verificar que los comandos documentados corren tal cual.

## 11. Verificación de integración

- [x] 11.1 Ejecutar la suite completa (`pytest`), `ruff`, `lint-imports` y la cobertura para SonarCloud dentro de Docker; verificar que todo está en verde y que la cobertura de código nuevo cumple el umbral del proyecto.
- [x] 11.2 Prueba de degradación de extremo a extremo: con el Compose arriba, detener RabbitMQ, publicar un evento y verificar HTTP 200 y fila pendiente; iniciar RabbitMQ y verificar que el evento queda vendible en Ticketing y que `scripts/e2e_checkout.sh` completa la compra.
- [ ] 11.3 Confirmar con Mariano el contrato de `published`/`cancelled` (exchange, routing keys y campos del ADR 007) contra los ejemplos de 1.3 y registrar la confirmación en el issue #14.

## Workflow follow-up

- Abrir el PR hacia `Development` con código y tests en verde, enlazando el issue #14 (el issue se cierra a mano: el default del repo es `main`).
- Archivar el change tras la aprobación del revisor IA y del humano, y verificar el resultado archivado.

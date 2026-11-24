# Proposal

## Why

La venta de tickets es el requisito crítico del negocio: ningún asiento ni cupo de zona puede venderse dos veces, y un reintento de red o un clic doble no debe duplicar órdenes ni cobros. Hoy el repo solo tiene el gateway con `/health` (E0); no existe el camino de compra. Este change implementa el núcleo de la Etapa I que habilita todo lo demás (caché, recomendaciones, sala de espera y devoluciones dependen de que holds, órdenes y pagos existan y sean correctos).

## What Changes

- **Nuevo servicio Ticketing** (`src/backend/ticketing/`, esquema `ticketing`): inventario numerado y por zonas (ADR 011), holds, órdenes y tickets.
  - Asientos numerados: `seat_allocation` con índice único parcial `uq_seat_active (event_id, seat_id) WHERE status IN ('HELD','SOLD')`; conflicto → 409 `SEAT_UNAVAILABLE`.
  - Zonas: decremento atómico condicional de `zone_inventory` + `zone_hold` en la misma transacción; sin cupo → 409 `ZONE_SOLD_OUT`.
  - Lock optimista por `version` **solo** en orden y hold; actualización concurrente → 409 `STALE_VERSION`.
  - Hold con TTL de 10 min, extensible una única vez +3 min al iniciar el pago; job periódico de expiración que restituye cupo de zonas (la corrección no depende del job: la disponibilidad evalúa `held_until`).
  - `Idempotency-Key` en PostgreSQL (`idempotency_key`, retención 24 h): mismo payload → respuesta almacenada; payload distinto → 422 `IDEMPOTENCY_KEY_REUSED`; request en curso → 409 `IDEMPOTENCY_IN_PROGRESS` con `Retry-After`.
  - Saga orquestada por Ticketing con Transactional Outbox e inbox. Orden `PENDING_PAYMENT` → `PAID` / `FAILED` / `EXPIRED` / `FAILED_LATE_PAYMENT`.
  - Pago tardío: se intenta readquirir asiento o cupo; si no está libre, reembolso automático y orden en `FAILED_LATE_PAYMENT`.
  - Circuit Breaker hacia Payments: con el circuito abierto, 503 (*fail closed*, sin dejar holds colgados).
- **Nuevo servicio Payments** (`src/backend/payments/`, esquema `payments`): `POST /payments`, `PaymentGatewayPort` y adaptador mock configurable (éxito, rechazo, timeout, confirmación tardía). Timeout de 5 s hacia la pasarela: el pago queda `UNKNOWN` y se resuelve por consulta con la clave de idempotencia, nunca se asume el fallo. Publica `payments.payment.succeeded.v1` / `failed.v1` por Outbox.
- Dos servicios nuevos en `docker-compose.yml`, con su `Dockerfile` y `requirements.txt`, replicando la estructura hexagonal de `gateway/`.
- **Fuera de alcance:** Identity (JWT/RBAC) y Catalog los desarrolla otro integrante. Se consumen por contrato OpenAPI y mocks de sus puertos en `application/ports.py`, sin tocar su código. Tampoco entran sala de espera, caché, devoluciones manuales ni conciliación (E2/E3).
- No hay cambios **BREAKING**: no existen contratos previos de compra.

## Capabilities

### New Capabilities

- `ticketing-holds`: retención de asientos numerados y cupos de zona, con garantía de 0 doble venta, TTL, extensión única y expiración.
- `ticketing-orders-idempotency`: creación de órdenes y semántica de `Idempotency-Key` sobre mutaciones de Ticketing, persistida en PostgreSQL.
- `ticketing-checkout-saga`: ciclo de vida de la orden, saga orquestada con Outbox/inbox, estado `UNKNOWN`, pago tardío con reembolso automático y Circuit Breaker (503).
- `payments-gateway`: servicio Payments, `PaymentGatewayPort`, adaptador mock configurable y publicación de resultados de pago.

### Modified Capabilities

Ninguna. La única spec vigente es `gateway-health` y no cambia su comportamiento.

## Bounded Contexts e impacto arquitectónico

- **Ticketing**: único límite transaccional del camino crítico (ADR 001, 002, 011). Orquesta la saga.
- **Payments**: integración con la pasarela (ADR 009). Se comunica con Ticketing por una única llamada síncrona (Ticketing → Payments) y por eventos; sin JOINs entre esquemas.
- **Identity y Catalog**: contextos upstream consumidos solo por contrato y mocks.
- **API Gateway**: enruta la compra y propaga `X-Request-ID` (ADR 005).

## Metas (ADR 012)

- Crear hold: p95 < 400 ms.
- Iniciar pago (sin contar la pasarela): p95 < 800 ms.
- Dobles ventas: 0 (invariante), verificado con tests de concurrencia (100 hilos → 1 éxito y 99 `SEAT_UNAVAILABLE`; zona de 50 con 200 pedidos → 50 holds) y de idempotencia (misma clave 10 veces en paralelo → 1 orden y 1 cobro).

La validación con carga real (k6/Locust) corresponde a la Etapa III; aquí se cubre con tests de pytest y una medición básica de latencia.

## Impacto en ADRs

- **ADR 009** (Pagos, Saga y Outbox): pasa de *Propuesto* a *Aceptado* al archivar. Este change cierra el punto abierto “mock vs. sandbox” adoptando el mock configurable; el sandbox real queda diferido. Se difieren reembolsos manuales y conciliación diaria (E3).
- **ADR 011** (Inventario numerado y no numerado): pasa de *Propuesto* a *Aceptado* al archivar.
- **ADR 002** (ya *Aceptado*, rev. 2) y **ADR 001**: se implementan sin modificarlos, salvo que el diseño detecte una contradicción; en ese caso se sube `rev.`.
- **ADR 012**: sigue *Propuesto* (se valida en E3); este change declara las metas que le corresponden.
- No se crea un ADR nuevo salvo que el diseño introduzca una decisión estructural no cubierta (p. ej. parámetros del Circuit Breaker). Se evaluará en `design.md`.
- No toca ninguna de las inconsistencias conocidas: la idempotencia y los locks usan PostgreSQL, como define el ADR 002.

## Impact

- **Código nuevo:** `src/backend/ticketing/`, `src/backend/payments/`, migraciones Alembic por esquema, tests en `src/backend/tests/`.
- **Infra:** `docker-compose.yml` (dos servicios, RabbitMQ para eventos), `docker/init-db/` (esquemas `ticketing` y `payments` con credenciales propias).
- **APIs:** contratos OpenAPI de Ticketing y Payments (contract-first). Rutas de compra expuestas por el gateway.
- **Dependencias:** SQLAlchemy 2 async (Core, sin ORM), Alembic, aio-pika, httpx y una librería o implementación propia de Circuit Breaker, en el `requirements.txt` de cada servicio.
- **Riesgos:** contención sobre el contador de zona (mitigación futura: sub-contadores, ADR 002); coordinación con el integrante de Identity/Catalog sobre los contratos que se mockean.

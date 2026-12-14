# 📡 Contratos de API — ByteTicket (OpenAPI 3)

Todos los contratos **contract-first** de los microservicios de **ByteTicket** se encuentran centralizados en este directorio (`docs/api/`) y se validan automáticamente en el pipeline de CI (`.github/workflows/pr-pipeline.yml`).

---

## 1. Catálogo de Contratos OpenAPI y Guías de Servicios

| Servicio | Guía Técnica | Contrato OpenAPI | Responsabilidad Principal | Validación de Rutas (Tests) |
| :--- | :--- | :--- | :--- | :--- |
| **API Gateway** | [`gateway.md`](./gateway.md) | *(proxy declarativo)* | Punto único de entrada (`:8000`), validación JWT/JWKS, RBAC, pool persistente, bitácora HTTP y métricas (`:9100`). | `src/backend/tests/gateway/` |
| **Identity** | [`identity.md`](./identity.md) | [`identity.openapi.yaml`](./identity.openapi.yaml) | Registro, login, emisión de JWT ES256, JWKS (`/.well-known/jwks.json`), rotación de refresh tokens, logout, listado paginado de usuarios (`GET /admin/users`) y gestión de roles/estados (`client`, `event_owner`, `admin`). | `src/backend/tests/identity/test_identity_api.py` |
| **Catalog** | [`catalog.md`](./catalog.md) | [`catalog.openapi.yaml`](./catalog.openapi.yaml) | Gestión de eventos (`DRAFT` → `PUBLISHED` → `CANCELLED`), control de *ownership*, secciones numeradas/generales, flag `requires_queue` y búsqueda multicriterio FTS (`GET /events/search`). | Validado con `openapi-spec-validator` en CI |
| **Ticketing** | [`ticketing.md`](./ticketing.md) | [`ticketing.openapi.yaml`](./ticketing.openapi.yaml) | Retención temporal de entradas (*holds* con TTL de 10 min y locks anti doble venta), creación idempotente de órdenes (`Idempotency-Key`), consulta de disponibilidad/órdenes y flujo completo de devoluciones con aprobación administrativa y Saga (`POST/GET /refunds`, `/approve`, `/reject`). | `src/backend/tests/ticketing/test_openapi_contract.py`, `test_contract_routes.py` y `test_api_refunds.py` |
| **Payments** | [`payments.md`](./payments.md) | [`payments.openapi.yaml`](./payments.openapi.yaml) | Procesamiento asíncrono de pagos simulados (`MOCK_GATEWAY_BEHAVIOR`), webhooks/confirmaciones y saga compensatoria vía RabbitMQ + Outbox/Inbox. | `src/backend/tests/payments/test_payments_openapi_contract.py` y `test_payments_contract_routes.py` |
| **Waiting Room** | [`waiting-room.md`](./waiting-room.md) | [`waiting-room.openapi.yaml`](./waiting-room.openapi.yaml) | Sala de espera virtual FIFO por evento (`join`, `position`, `leave`), `429` con `Retry-After`, `503 QUEUE_UNAVAILABLE` (*fail closed*) y JWKS de los tokens de admisión | `test_openapi_contract.py` (`tests/waiting_room`) |
| **Recommendation** | [`recommendation.md`](./recommendation.md) | [`recommendation.openapi.yaml`](./recommendation.openapi.yaml) | Recomendaciones semánticas RAG + perfil (`GET /recommendations?q=&limit=`), preferencias/opt-out y borrado de historial (ADR 007 rev. 2). | `src/backend/tests/recommendation/test_recommendation_api.py` |

> [!NOTE]
> **API Gateway (`:8000`):** Todas las peticiones externas ingresan por el **API Gateway** ([ver guía completa](./gateway.md)), que verifica JWT/JWKS, aplica políticas RBAC, propaga `X-Request-ID`, registra la bitácora HTTP estructurada y expone `GET /health` junto con la documentación interactiva de FastAPI (`/docs`, `/redoc`).

---

## 2. Colecciones Ejecutables y Pruebas E2E

Además de los contratos formales, el repositorio incluye colecciones ejecutables para probar los flujos contra el stack levantado con Docker Compose:

| Recurso | Ubicación | Cobertura |
| :--- | :--- | :--- |
| **Colección Bruno — Auth & Gateway** | [`bruno/01-auth-gateway/`](../../bruno/01-auth-gateway/) | 13 requests: health, JWKS, registro, login, `/me`, RBAC (`403`/`200`), actualización de rol, refresh y logout. |
| **Colección Bruno — Catalog & Events** | [`bruno/02-catalog-events/`](../../bruno/02-catalog-events/) | 15 requests: creación de evento, visibilidad de borradores, secciones numeradas/generales, ownership (`403`), publicación, mapa público, inmutabilidad (`409`) y cancelación. |
| **Colección Bruno — Devoluciones** | [`bruno/03-refunds/`](../../bruno/03-refunds/) | Flujo de solicitud, listado, aprobación y rechazo de devoluciones (ADR 008 rev. 2). |
| **Script E2E — Checkout y Saga** | [`scripts/e2e_checkout.sh`](../../scripts/e2e_checkout.sh) | Flujo completo de punta a punta de retención (*hold*), orden idempotente, pago vía RabbitMQ y emisión de tickets. |
| **Script E2E — Devoluciones** | [`scripts/e2e_refund.sh`](../../scripts/e2e_refund.sh) | Compra inicial → solicitud de devolución → aprobación admin → Saga `COMPLETED` → recompra del asiento liberado. |
| **Script E2E — Sala de Espera** | [`scripts/e2e_waiting_room.sh`](../../scripts/e2e_waiting_room.sh) | Apertura masiva simulada (1.000 usuarios), admisión FIFO y degradación *fail closed*. |

---

## 3. Validación Local de Contratos

La forma más rápida (sin instalar Python en el host) es ejecutar el script unificado de pruebas en Docker, que corre `openapi-spec-validator` sobre los **6 contratos** junto con los linters y toda la suite de tests:

```bash
bash scripts/test.sh       # macOS y Linux
scripts\test.bat           # Windows
```

### Validación individual (opcional)
```bash
openapi-spec-validator docs/api/identity.openapi.yaml
openapi-spec-validator docs/api/catalog.openapi.yaml
openapi-spec-validator docs/api/ticketing.openapi.yaml
openapi-spec-validator docs/api/payments.openapi.yaml
openapi-spec-validator docs/api/recommendation.openapi.yaml
openapi-spec-validator docs/api/waiting-room.openapi.yaml
```

### Verificar alineación contrato ↔ rutas implementadas
Los tests de contrato en `src/backend/tests/` (vía `src/backend/tests/shared/routes_contract.py`) verifican que las rutas y métodos HTTP servidos por FastAPI coincidan exactamente con los declarados en cada archivo `.openapi.yaml`:

```bash
pytest src/backend/tests/ticketing/test_openapi_contract.py \
       src/backend/tests/ticketing/test_contract_routes.py \
       src/backend/tests/payments/test_payments_openapi_contract.py \
       src/backend/tests/payments/test_payments_contract_routes.py
```

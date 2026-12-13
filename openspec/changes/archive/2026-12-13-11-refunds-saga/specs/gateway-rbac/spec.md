# Spec Delta

## ADDED Requirements

### Requirement: Rutas RBAC de devoluciones hacia Ticketing
El API Gateway SHALL declarar en su tabla de rutas los endpoints de devoluciones dirigidos al upstream `ticketing`, aplicando verificación JWT ES256 y control estricto por rol:
- `POST /refunds`: solo rol `client`
- `GET /refunds` y `GET /refunds/{refund_id}`: roles `client` y `admin`
- `POST /refunds/{refund_id}/approve` y `POST /refunds/{refund_id}/reject`: solo rol `admin`

#### Scenario: Control de acceso por rol en rutas de devoluciones
- **WHEN** un `client` intenta invocar `POST /refunds/{refund_id}/approve` o `POST /refunds/{refund_id}/reject`
- **THEN** el API Gateway rechaza la solicitud con HTTP 403 `FORBIDDEN_ROLE` sin reenviarla a `Ticketing`

#### Scenario: Propagación de Authorization e Idempotency-Key hacia Ticketing
- **WHEN** un `client` autenticado invoca `POST /refunds` con `Idempotency-Key` o un `admin` invoca `POST /refunds/{refund_id}/approve`
- **THEN** el API Gateway reenvía la solicitud al upstream `ticketing` preservando `Authorization`, `Idempotency-Key`, `X-Request-ID` y `traceparent`, y descartando cabeceras `X-User-*`

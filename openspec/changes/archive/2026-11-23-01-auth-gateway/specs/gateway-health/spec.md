# Spec Delta: gateway-health

## ADDED Requirements

### Requirement: Estado informativo de Identity en health
`GET /health` SHALL incluir `components.identity` con el resultado de sondear a Identity (timeout 2 s), sin que su falla altere el código HTTP, que sigue determinado por PostgreSQL, Redis y RabbitMQ.

#### Scenario: Identity caído con infraestructura sana
- **GIVEN** que PostgreSQL, Redis y RabbitMQ responden y Identity no
- **WHEN** se invoca `GET /health`
- **THEN** responde HTTP 200 con `status: "degraded"` y `components.identity.healthy: false`

#### Scenario: Todo operativo
- **WHEN** PostgreSQL, Redis, RabbitMQ e Identity responden
- **THEN** responde HTTP 200 con `status: "healthy"` y `components.identity.healthy: true`

#### Scenario: Falla de un componente crítico
- **WHEN** PostgreSQL, Redis o RabbitMQ no responden, con Identity sano o no
- **THEN** responde HTTP 503 con `status: "unhealthy"` y el detalle del componente fallido

# Proposal

## Why

El Gateway abre y cierra un `httpx.AsyncClient` por cada solicitud que reenvía (`HttpxUpstreamProxy.forward`): cada llamada construye un cliente nuevo y una conexión TCP nueva hacia el upstream. Bajo la apertura simulada de la sala de espera (1.000 usuarios, change 12) el p95 de `POST /holds` de un evento sin cola pasa de 15 a 28 ms sin carga a ~1.950 ms, contra un límite de 400 ms. La regresión se reproduce con y sin el merge de `Development` y con la observabilidad apagada (issue #30). Hay que corregirlo ahora porque bloquea la verificación de extremo a extremo del change 12.

## What Changes

- El Gateway usa **un cliente HTTP persistente por upstream** (identity, ticketing, catalog, recommendation, waiting-room), con pool de conexiones y *keep-alive*, creado en la primera solicitud a ese upstream y reutilizado por todas las siguientes.
- Los clientes se **cierran en el apagado** de la aplicación.
- Se conservan sin cambios los plazos por upstream, el mapeo a 503/504, la sanitización de headers y los *transports* inyectables de los tests.
- Se agrega un requisito medible de latencia del Gateway bajo la apertura simulada.
- Fuera de alcance: `JWKSVerifier` e `InfrastructureChecker`, que también crean un cliente por llamada pero no están en el camino caliente (JWKS se cachea 10 minutos; el checker solo atiende `/health`). Queda como seguimiento.

## Capabilities

### New Capabilities
- `gateway-upstream-pooling`: reutilización de conexiones del Gateway hacia sus upstreams, ciclo de vida de los clientes y latencia del proxy bajo carga.

### Modified Capabilities

## Impact

- Código: `src/backend/gateway/gateway_app/infrastructure/adapters/identity_proxy.py`, `application/ports.py` (cierre del puerto) y `main.py` (lifespan). Sin cambios de API ni de contrato OpenAPI.
- Tests: `src/backend/tests/gateway/`.
- Dependencias: ninguna nueva (`httpx` ya está en uso).
- ADR: no se requiere uno nuevo, porque no cambia la arquitectura, los contextos ni los contratos: es un ajuste interno del adaptador de salida del Gateway, que sigue siendo el único punto de entrada (ADR 001) y respeta el presupuesto de latencia del ADR 012. Se deja constancia en `design.md`.

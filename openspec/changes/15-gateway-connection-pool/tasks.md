# Tasks

## 1. Cliente persistente por upstream

- [x] 1.1 Tests en rojo en `src/backend/tests/gateway/test_upstream_pool.py`: dos llamadas al mismo upstream crean un solo cliente, upstreams distintos usan clientes distintos y cada cliente conserva el plazo de su upstream (5 s, 10 s en `ticketing`, `RECOMMENDATION_TIMEOUT_S` en `recommendation`); verificar que fallan por la razón esperada con `bash scripts/test.sh`.
- [x] 1.2 Implementar en `HttpxUpstreamProxy` un diccionario `upstream → httpx.AsyncClient` de creación perezosa, con `Limits(max_connections=200, max_keepalive_connections=100, keepalive_expiry=4.0)` configurables por `GATEWAY_POOL_*`, y pasar el *transport* inyectado a su cliente; verificar que los tests de 1.1 pasan.
- [x] 1.3 Test del mapeo de errores sobre el cliente persistente: un upstream que rechaza la conexión da 503 `UPSTREAM_UNAVAILABLE` y la llamada siguiente reintenta; uno que excede el plazo da 504 `UPSTREAM_TIMEOUT`; verificar que pasa sin cambiar `routes/proxy.py`.
- [x] 1.4 Test de que el pool descarta las conexiones inactivas antes que el `keep-alive` de uvicorn (`keepalive_expiry` < 5 s, configurable); la reutilización real contra un upstream se ejercita en la prueba de apertura (3.3), no en un test unitario.

## 2. Cierre en el apagado

- [x] 2.1 Tests en rojo: `aclose()` cierra todos los clientes creados y es idempotente; el `lifespan` de `create_gateway_app` llama a `aclose()` del proxy inyectado al apagarse, incluso sin tráfico; verificar que fallan antes de implementar.
- [x] 2.2 Agregar `aclose()` no abstracto (vacío por defecto) a `UpstreamProxyPort`, implementarlo en `HttpxUpstreamProxy` y llamarlo desde el `lifespan` de `main.py`; verificar que pasan los tests de 2.1 y los dobles de prueba existentes no cambian.

## 3. Documentación y verificación

- [ ] 3.1 Documentar `GATEWAY_POOL_MAX_CONNECTIONS`, `GATEWAY_POOL_MAX_KEEPALIVE` y `GATEWAY_POOL_KEEPALIVE_EXPIRY_S` en `src/backend/gateway/README.md` y verificar que figuran con su valor por defecto.
- [ ] 3.2 Correr `bash scripts/test.sh` completo, sin filtrar la salida, y verificar ruff, backend y frontend en verde.
- [ ] 3.3 Correr `bash scripts/e2e_waiting_room.sh` sobre este change con la rama del change 12 encima y registrar el p95 de `POST /holds` del evento sin cola; verificar que es menor a 400 ms (si no, no se mergea: investigar la causa real).

## Workflow follow-up

- Abrir el PR hacia `Development` con `Refs #30` e incluir el p95 medido antes y después.
- Tras la aprobación del revisor IA y de Mariano: mergear, cerrar el issue #30 a mano y archivar el change (`openspec-archive-change`) en una rama/PR de docs aparte.
- Seguimiento aparte: `JWKSVerifier` e `InfrastructureChecker` también crean un cliente por llamada.

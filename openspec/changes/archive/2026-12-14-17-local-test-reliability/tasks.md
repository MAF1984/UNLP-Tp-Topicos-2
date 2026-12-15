# Tasks

## 1. Credencial del E2E de devoluciones

- [x] 1.1 Test estático en rojo: el valor por defecto de la clave de admin en `e2e_refund.sh`, `refund_flow.py` y `bruno/03-refunds` coincide con `docker-compose.yml`
- [x] 1.2 Alinear los tres archivos y verificar `bash scripts/e2e_refund.sh` sobre volúmenes nuevos, sin `.env`

## 2. Aislamiento de la suite

- [x] 2.1 Test estático en rojo: `test-runner` no apunta a `ticketera_db` ni a la base lógica de Redis de la aplicación; ajustar `test_cache_infrastructure.py`
- [x] 2.2 Cambiar el entorno de `test-runner` en `docker-compose.yml`
- [x] 2.3 Fixture de sesión que crea `ticketera_test`, esquemas y permisos, y aplica las migraciones de Identity, Catalog y Recommendation
- [x] 2.4 Verificar `bash scripts/test.sh` con el stack levantado, sobre volumen nuevo y usado, tres veces seguidas
- [x] 2.5 Verificar que `GET /events` devuelve el mismo `total` antes y después de la suite

## 3. Filtros de la cartelera

- [x] 3.1 Tests en rojo: ciudad de la segunda página, filtro aplicado y fallo de la consulta de opciones
- [x] 3.2 Armar las opciones en `events.py` según el diseño
- [x] 3.3 Verificar en el navegador con los 40 eventos de demo

## 4. Cierre

- [x] 4.1 `bash scripts/test.sh` y los tres E2E en verde; actualizar README/CONTRIBUTE y bitácora
- [x] 4.2 PR a `Development` con `Closes #50`

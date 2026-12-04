# Tasks — 05-docker-reproducible

## 1. Migraciones automáticas

- [x] 1.1 Escribir en rojo `src/backend/tests/test_local_environment.py`: los `CMD` de Ticketing y Payments ejecutan `alembic upgrade head` antes de `uvicorn`; el test se saltea si no está el repo completo. Verificar que falla.
- [x] 1.2 Cambiar ambos `CMD`; verificar el test en verde y, con volúmenes nuevos, 13 tablas en `ticketing`, 6 en `payments` y ningún `does not exist` en la bitácora.

## 2. E2E

- [x] 2.1 Sumar al test en rojo: el script exporta `COMPOSE_PROGRESS=plain`, levanta con `--wait` y no migra a mano.
- [x] 2.2 Corregir `scripts/e2e_checkout.sh`; verificar con volúmenes nuevos y en una terminal interactiva (verificado con pseudo-terminal: el script anterior falla con `failed to get console` y el corregido pasa).

## 3. Scripts de arranque y reseteo

- [x] 3.1 Sumar al test en rojo: existen los cuatro scripts y `.gitattributes` fija los finales de línea.
- [x] 3.2 Crear `setup.sh`, `reset.sh` y `.gitattributes`; verificar arranque correcto, Docker apagado, reseteo cancelado y confirmado.
- [x] 3.3 Crear `setup.bat` y `reset.bat`; verificar en Windows o dejarlos documentados como no probados. **No probados en Windows**; queda indicado en el README.

## 4. Documentación y cierre

- [x] 4.1 Actualizar `README.md`, `src/frontend/README.md`, `src/backend/ticketing/README.md`, `src/backend/payments/README.md` y `CONTRIBUTE.md`; verificar cada comando tal como está escrito.
- [x] 4.2 Correr desde un clon limpio: setup, E2E y tests de web, Ticketing y Payments; `ruff check .` y `lint-imports`.
- [x] 4.3 Crear el issue de GitHub (Lane Code) antes del PR a `Development`.

## 5. Bases anteriores y alcance del proyecto

- [x] 5.1 Servicio `db-roles` con test; verificar con volumen anterior a los roles, volumen nuevo y segunda ejecución.
- [x] 5.2 Nombre de proyecto fijo y scripts acotados, con test; verificar setup y reset repetidos junto a otro proyecto.

## 6. Suite unificada de pruebas (`scripts/test.sh` y `scripts/test.bat`)

- [x] 6.1 Escribir en rojo en `src/backend/tests/test_local_environment.py`: existen `scripts/test.sh`, `scripts/test.bat`, `docker/test-runner.Dockerfile` y el servicio `test-runner` bajo `profiles: ["test"]` en `docker-compose.yml` (acotados a `-p byteticket-tp2`).
- [x] 6.2 Crear `docker/test-runner.Dockerfile` y agregar el servicio `test-runner` (`profiles: ["test"]`) en `docker-compose.yml` replicando las validaciones del CI (`ruff check .`, `lint-imports`, `openapi-spec-validator` de los 4 contratos y `pytest` sobre `src/backend/tests`).
- [x] 6.3 Crear `scripts/test.sh` y `scripts/test.bat` (chequeo de Docker, arranque de infraestructura `postgres`/`db-roles`/`redis`/`rabbitmq`, ejecución de `test-runner` y `web pytest -q`), dejando `scripts/e2e_checkout.sh` separado; verificar que `setup` no levanta `test-runner`.
- [x] 6.4 Actualizar `README.md`, `CONTRIBUTE.md` y `docs/api/README.md` para documentar `bash scripts/test.sh` / `scripts\test.bat` como comando único local de pruebas.
- [x] 6.5 Verificar la ejecución completa de `scripts/test.bat` (Windows) y/o `scripts/test.sh` (Linux/macOS), además de `ruff check .` y `lint-imports`.

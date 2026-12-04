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

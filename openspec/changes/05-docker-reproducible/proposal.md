# Proposal

## Why

Para la entrega de la Etapa I, los docentes tienen que poder levantar el stack y probarlo. Hoy sobre una base vacía Ticketing y Payments figuran `healthy` pero fallan por dentro (`relation "outbox" does not exist`) hasta migrar a mano, y `scripts/e2e_checkout.sh` falla en una terminal interactiva (`failed to get console`).

## What Changes

- Ticketing y Payments aplican sus migraciones al arrancar, como Identity y Catalog.
- Scripts `scripts/setup.sh` / `setup.bat` (levantar y esperar a que todo esté sano) y `scripts/reset.sh` / `reset.bat` (borrar datos, con confirmación).
- Servicio efímero `test-runner` en `docker-compose.yml` (`profiles: ["test"]`) y scripts `scripts/test.sh` / `scripts/test.bat` para ejecutar localmente en Docker toda la suite de backend (Gateway, Identity, Catalog, Ticketing, Payments y E2E Python), frontend (`web`), linters (`ruff`, `lint-imports`) y validación de los 4 contratos OpenAPI sin instalar Python en el host.
- `scripts/e2e_checkout.sh` funciona sin variables externas y espera a que los servicios estén sanos antes de tocar la base (se mantiene como prueba E2E separada por ser destructiva sobre tablas de negocio).
- `.gitattributes` para que un checkout en Windows no rompa los `.sh`.
- Documentación: arranque en tres pasos y comando único de tests en Docker.

## Capabilities

### New Capabilities
- `local-environment`: cómo se levanta, verifica y resetea el stack local de forma reproducible.

### Modified Capabilities
<!-- Ninguna: no cambia el comportamiento funcional de ningún servicio. -->

## Impact

- **Bounded Contexts:** Ticketing y Payments, solo en su arranque. Sin cambios de dominio, aplicación, esquema ni contratos.
- **ADRs:** sin ADR nuevo ni revisión. Se replica el arranque que Identity y Catalog ya usan, con el mismo rol de base limitado a cada esquema (ADR 001).
- **Archivos:** `src/backend/{ticketing,payments}/Dockerfile`, `docker/test-runner.Dockerfile`, `docker-compose.yml`, `scripts/`, `.gitattributes`, `src/backend/tests/test_local_environment.py`.
- **Documentos con el paso manual o comandos a corregir:** `README.md` (inicio rápido y tests), `src/frontend/README.md` (base vacía y reseteo), `src/backend/ticketing/README.md`, `src/backend/payments/README.md`, `CONTRIBUTE.md` (tests), `docs/api/README.md` (validación local).
- **Deuda:** resuelve la fila 15 del backlog de `04-web`.
- **Rama:** `E1-fix/tech-debt-remediation`, compartida, por acuerdo del equipo (en lugar de una rama propia). Carril Lane Code: hace falta un issue antes del PR.

## Decisiones abiertas (para la revisión)

1. **¿El setup crea cuentas demo y un evento sembrado?** La propuesta enviada a Mariano solo promete el stack levantado. *Recomendado:* dejarlo fuera de este change; el guion de la demo ya lo cubre y automatizarlo agrega código y pruebas a días de la entrega.
2. **`.env`:** la propuesta decía crearlo si falta. *Recomendado:* no crearlo. Compose arranca sin él, y copiar `.env.example` cambia el `GATEWAY_TIMEOUT_S` de Payments de 5 a 10, porque web y Payments comparten el nombre de la variable.
3. **Tests de Gateway, Identity y Catalog en Docker:** sus imágenes de servicio no montan los tests. *Decisión adoptada:* agregar un servicio efímero `test-runner` bajo `profiles: ["test"]` con imagen dedicada (`docker/test-runner.Dockerfile`) e invocarlo desde `scripts/test.sh` y `scripts/test.bat`, manteniendo livianas las imágenes de servicio y dejando `scripts/e2e_checkout.sh` separado.

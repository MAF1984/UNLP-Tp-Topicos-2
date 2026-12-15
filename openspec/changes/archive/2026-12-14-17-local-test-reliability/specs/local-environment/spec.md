# Spec Delta

## ADDED Requirements

### Requirement: Pruebas aisladas de los datos de la aplicación
La suite que corre en `test-runner` SHALL usar una base de PostgreSQL y bases lógicas de Redis distintas de las de la aplicación, y SHALL NOT crear, modificar ni borrar datos de la aplicación.

#### Scenario: Datos conservados tras la suite
- **GIVEN** un stack con los eventos de demo cargados
- **WHEN** se ejecuta `bash scripts/test.sh`
- **THEN** `GET /events` responde 200 con los mismos eventos y el mismo `total` que antes

#### Scenario: Suite con el stack levantado
- **GIVEN** todos los servicios de la aplicación `healthy`
- **WHEN** se ejecuta `bash scripts/test.sh` sobre una base nueva o ya usada
- **THEN** todas las pruebas pasan y el script termina con código 0

### Requirement: E2E de devoluciones sin configuración previa
El script `scripts/e2e_refund.sh` SHALL usar por defecto las mismas credenciales de administrador con las que Compose crea la cuenta inicial.

#### Scenario: Ejecución con valores por defecto
- **GIVEN** un stack nuevo sin `.env` ni variables `BOOTSTRAP_ADMIN_*`
- **WHEN** se ejecuta `bash scripts/e2e_refund.sh`
- **THEN** el login del admin responde 200, la devolución llega a `COMPLETED` y el script termina con código 0

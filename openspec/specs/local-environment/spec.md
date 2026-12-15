# local-environment Specification

## Purpose

Define cómo se levanta, verifica y resetea el entorno local de la plataforma para que un tercero pueda reproducirlo sin pasos manuales ocultos.

## Requirements

### Requirement: Migraciones automáticas al arrancar
Cuando Ticketing o Payments arrancan, el sistema SHALL aplicar las migraciones pendientes de su esquema antes de atender solicitudes.

#### Scenario: Base vacía
- **WHEN** se levanta el stack con volúmenes nuevos, sin ejecutar comandos de migración
- **THEN** `GET /health` de Ticketing y Payments responde 200, sus tablas existen y la bitácora no registra `does not exist`

#### Scenario: Base ya migrada
- **WHEN** los servicios se reinician sobre una base migrada
- **THEN** arrancan sin error y conservan los datos

#### Scenario: Migración fallida
- **WHEN** la migración de un servicio falla al arrancar
- **THEN** el servicio SHALL NOT atender solicitudes ni figurar `healthy`

### Requirement: Arranque con un solo comando
El repositorio SHALL ofrecer un script de arranque para macOS/Linux y otro para Windows que levanten el stack (incluyendo el stack de observabilidad), esperen a que esté sano e informen las URLs de la demo web, el Gateway y Grafana.

#### Scenario: Arranque correcto
- **WHEN** se ejecuta el script con Docker en funcionamiento
- **THEN** termina con código 0 e informa `http://localhost:8080`, `http://localhost:8000/health` y `http://localhost:3000`, que responden 200

#### Scenario: Docker apagado
- **WHEN** se ejecuta el script sin Docker en funcionamiento
- **THEN** termina con código distinto de 0 y un mensaje que indica abrir Docker

### Requirement: Reseteo explícito
El repositorio SHALL ofrecer un script de reseteo que borre los volúmenes solo tras una confirmación.

#### Scenario: Sin confirmación
- **WHEN** se ejecuta el reseteo y no se confirma
- **THEN** no se borra ningún dato

#### Scenario: Con confirmación
- **WHEN** se confirma el reseteo
- **THEN** se eliminan los contenedores y volúmenes del proyecto

### Requirement: E2E ejecutable sin preparación
El script E2E de checkout SHALL ejecutarse desde una terminal interactiva sin variables de entorno adicionales, también sobre una base vacía.

#### Scenario: Base vacía en terminal interactiva
- **WHEN** se ejecuta `bash scripts/e2e_checkout.sh` con volúmenes nuevos
- **THEN** los recorridos y la verificación de seguridad pasan y termina con código 0

### Requirement: Roles de base en cada arranque
Antes de iniciar Ticketing y Payments, el sistema SHALL crear sus roles de base si faltan, sin borrar datos.

#### Scenario: Volumen anterior a los roles
- **WHEN** se levanta el stack sobre un volumen que no tiene `ticketing_svc` ni `payments_svc`
- **THEN** los roles se crean y Ticketing y Payments quedan `healthy`

### Requirement: Alcance limitado al proyecto
Los scripts de arranque y reseteo SHALL operar solo sobre contenedores, volúmenes y redes de este proyecto.

#### Scenario: Otro proyecto en la misma máquina
- **WHEN** se ejecutan el arranque y el reseteo, una o varias veces, habiendo otro proyecto Compose en una carpeta con el mismo nombre
- **THEN** sus contenedores, volúmenes y redes se conservan

### Requirement: Ejecución completa de pruebas con un solo comando
El repositorio SHALL ofrecer un script de pruebas para macOS/Linux (`scripts/test.sh`) y otro para Windows (`scripts/test.bat`) que ejecuten en Docker, sin requerir Python instalado en el host y acotados al proyecto `byteticket-tp2`, los linters (`ruff`, `lint-imports`), la validación de los 4 contratos OpenAPI, la suite completa del backend y la suite del frontend (`web`), dejando `scripts/e2e_checkout.sh` como ejecución E2E separada.

#### Scenario: Suite completa en verde
- **WHEN** se ejecuta `scripts/test.sh` o `scripts/test.bat` con Docker en funcionamiento
- **THEN** se asegura la infraestructura necesaria (`postgres`, `db-roles`, `redis`, `rabbitmq`), corren linters, validación de los 4 contratos OpenAPI, todos los tests de `src/backend/tests` y los tests de `src/frontend`, y el script termina con código 0

#### Scenario: Docker apagado al correr pruebas
- **WHEN** se ejecuta `scripts/test.sh` o `scripts/test.bat` sin Docker en funcionamiento
- **THEN** termina con código distinto de 0 y un mensaje que indica abrir Docker

#### Scenario: Aislamiento del runner en arranque normal
- **WHEN** se ejecuta `scripts/setup.sh`, `scripts/setup.bat` o `docker compose up` sin perfil `test`
- **THEN** el servicio `test-runner` SHALL NOT iniciarse ni construirse durante el arranque normal del stack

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

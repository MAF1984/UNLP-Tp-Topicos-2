# Spec Delta

## MODIFIED Requirements

### Requirement: Arranque con un solo comando
El repositorio SHALL ofrecer un script de arranque para macOS/Linux y otro para Windows que levanten el stack (incluyendo el stack de observabilidad), esperen a que esté sano e informen las URLs de la demo web, el Gateway y Grafana.

#### Scenario: Arranque correcto
- **WHEN** se ejecuta el script con Docker en funcionamiento
- **THEN** termina con código 0 e informa `http://localhost:8080`, `http://localhost:8000/health` y `http://localhost:3000`, que responden 200

#### Scenario: Docker apagado
- **WHEN** se ejecuta el script sin Docker en funcionamiento
- **THEN** termina con código distinto de 0 y un mensaje que indica abrir Docker

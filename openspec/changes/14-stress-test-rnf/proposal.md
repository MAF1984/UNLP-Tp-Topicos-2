# Proposal

## Why

El ADR 012 declara requisitos no funcionales cuantificados (latencias, errores, dobles ventas, consistencia) que hoy solo están "supuestos": las pruebas de carga existentes (`perf_smoke.py`, `cache_perf_smoke.py`, `waiting_room_smoke.py`) llegan a 1.000 usuarios o ~200 solicitudes, miden un endpoint cada una y no las ejecuta ningún script ni el CI, y el ADR 003 dejó los 10.000 usuarios para este change. Sin una prueba de estrés repetible y un informe con evidencia, el ADR 012 no puede pasar de *Propuesto* a *Aceptado* y las decisiones de cola, caché y resiliencia siguen sin validar. Es el cierre de la Etapa III (issue #34).

## What Changes

- Una **suite de prueba de estrés** con los cinco escenarios del ADR 012 (apertura masiva con sala de espera, contención sobre un asiento y una zona, lectura intensiva del catálogo con y sin caché, caos con caída de Redis, Payments y broker, y resistencia de 30 minutos), ejecutable con un comando, con escala parametrizable y perfil propio de Compose, que falla si algún umbral de la tabla de RNFs no se cumple.
- **Verificación de integridad por SQL** tras cada corrida: 0 dobles ventas, capacidad conservada por zona, 0 eventos perdidos en los outbox y lag de publicación del outbox (p95 < 10 s del ADR 012, derivado de `published_at − created_at`).
- **Observabilidad para la prueba:** Prometheus scrapea `waiting-room`, un tablero de Grafana "Stress test RNF" y corrección de la unidad de latencia de un panel del Gateway (`* 1000` en lugar de `* 100`).
- **Informe de resultados** con las métricas de Grafana y los números medidos, y el **ADR 012 pasa a *Aceptado*** con los supuestos ajustados a la evidencia.
- No cambia ningún contrato HTTP ni de eventos de los servicios.
- **Alcance de la primera entrega:** la base común (observabilidad, integridad SQL, lanzador y datos de prueba) y los escenarios de apertura y lectura. Los de contención, caos y resistencia, la corrida completa y el informe siguen después; ninguno depende de los changes 11 (devoluciones) y 13 (web v2).

## Capabilities

### New Capabilities
- `stress-test-suite`: ejecución reproducible de los escenarios de carga del ADR 012 contra el stack real por el Gateway, con escala parametrizable y umbrales que determinan pasa o falla.
- `stress-test-integrity`: comprobaciones SQL posteriores a cada corrida que demuestran 0 dobles ventas, capacidad conservada por zona y 0 eventos perdidos.

### Modified Capabilities
- `observability-stack`: se agregan el scrape de las métricas de la sala de espera, el tablero de la prueba de estrés y la unidad correcta de la latencia del Gateway.

## Impact

- Código nuevo: `scripts/stress/` (escenarios, comprobaciones SQL y lanzador), un perfil `stress` en `docker-compose.yml`.
- Configuración de observabilidad: `docker/observability/prometheus/prometheus.yml` y `docker/observability/grafana/provisioning/dashboards/`.
- Tests: `src/backend/tests/` (integridad por SQL contra Postgres y validación de la configuración de observabilidad).
- Documentación: informe en `docs/stress-test/`, ADR 012 (a *Aceptado*) y ADR 003 (cifra de latencia desactualizada), README.
- Dependencias: k6, que corre en un contenedor del perfil `stress` (ver `design.md`, D1); no se agrega a las imágenes de los servicios.
- ADR: se actualiza el 012 (Actualizar/Aceptar, según el plan); no se requiere un ADR nuevo porque no cambia la arquitectura, solo la valida.

# Spec Delta

## ADDED Requirements

### Requirement: Métricas de la sala de espera en Prometheus
Prometheus SHALL scrapear el endpoint `GET /metrics` del servicio `waiting-room`, de modo que `waiting_room_queue_length`, `waiting_room_active` y `waiting_room_admitted_total` puedan consultarse y graficarse en Grafana.

#### Scenario: Target de la sala de espera activo
- **GIVEN** el stack levantado con `waiting-room` sano
- **WHEN** se consulta `up{job="waiting-room"}` en Prometheus
- **THEN** el valor es 1

#### Scenario: Métricas de la cola disponibles
- **GIVEN** usuarios en la cola de un evento
- **WHEN** se consulta `waiting_room_queue_length` en Prometheus
- **THEN** devuelve la longitud de la cola de ese evento

### Requirement: Tablero de la prueba de estrés
Grafana SHALL provisionar automáticamente un tablero "ByteTicket — Stress test RNF" con, como mínimo, el p95 de latencia por servicio, la tasa de respuestas 5xx, el hit ratio de la caché, la longitud de la cola, los compradores activos y las admisiones por segundo de la sala de espera.

#### Scenario: Tablero provisionado
- **WHEN** Grafana arranca con el aprovisionamiento por archivos
- **THEN** el tablero "ByteTicket — Stress test RNF" existe sin importarlo a mano y todos sus paneles consultan métricas existentes

#### Scenario: Paneles con datos durante la carga
- **GIVEN** una corrida de la suite en curso
- **WHEN** se abre el tablero
- **THEN** cada panel muestra datos distintos de cero

### Requirement: Latencia del Gateway en milisegundos
El panel que compara la duración total del Gateway con su tiempo de autenticación SHALL expresar ambas series en milisegundos, convirtiendo segundos a milisegundos con el mismo factor.

#### Scenario: Misma unidad en ambas series
- **WHEN** se inspecciona el panel "Gateway: duration_ms vs auth_ms"
- **THEN** las dos consultas multiplican el cuantil en segundos por 1000

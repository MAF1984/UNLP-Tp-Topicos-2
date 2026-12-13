# stress-test-integrity Specification

## Purpose

Define las comprobaciones SQL que se ejecutan tras cada corrida de la prueba de estrés para demostrar que la carga no produjo dobles ventas ni pérdida o retraso excesivo de eventos, el criterio de éxito del ADR 012.

## Requirements

### Requirement: Cero dobles ventas
Tras cada corrida, la suite SHALL comprobar con SQL sobre el esquema de Ticketing que ningún asiento de un evento tiene más de una asignación activa (`HELD` o `SOLD`), y SHALL fallar nombrando cada asiento que la incumpla.

#### Scenario: Inventario consistente
- **GIVEN** una corrida que terminó sin violaciones
- **WHEN** la suite ejecuta la comprobación
- **THEN** informa 0 asientos con más de una asignación activa y la comprobación pasa

#### Scenario: Doble asignación detectada
- **GIVEN** una base con dos asignaciones activas sobre el mismo asiento y evento
- **WHEN** la suite ejecuta la comprobación
- **THEN** falla e informa el evento y el asiento afectados

### Requirement: Capacidad conservada por zona
Tras cada corrida, la suite SHALL comprobar con SQL que en cada zona general la capacidad es igual a los lugares disponibles más los retenidos (`HELD`) más los vendidos (`SOLD`), y SHALL fallar nombrando cada zona que no cierre.

#### Scenario: Zonas que cierran
- **GIVEN** zonas cuyos lugares disponibles, retenidos y vendidos suman su capacidad
- **WHEN** la suite ejecuta la comprobación
- **THEN** la comprobación pasa

#### Scenario: Zona que no cierra
- **GIVEN** una zona con capacidad 50, 10 disponibles, 20 retenidos y 25 vendidos
- **WHEN** la suite ejecuta la comprobación
- **THEN** falla e informa la zona con los valores de cada término

### Requirement: Cero eventos perdidos
Tras la recuperación de los servicios, la suite SHALL esperar un plazo configurable hasta que todas las filas de los outbox de Catalog, Ticketing y Payments tengan `published_at`, y SHALL fallar si al terminar el plazo quedan filas sin publicar, informando cuántas y de qué tipo.

#### Scenario: Outbox vaciado tras el caos
- **GIVEN** filas pendientes en los outbox después de detener RabbitMQ y volver a levantarlo
- **WHEN** la suite espera la publicación dentro del plazo
- **THEN** todas las filas quedan con `published_at` y la comprobación pasa

#### Scenario: Filas sin publicar al vencer el plazo
- **GIVEN** filas que siguen sin `published_at` al vencer el plazo
- **WHEN** la suite evalúa la comprobación
- **THEN** falla e informa la cantidad de filas pendientes por tipo de evento

### Requirement: Lag de publicación del outbox
Tras cada corrida, la suite SHALL calcular con SQL, por cada outbox de Catalog, Ticketing y Payments, el p95 de la diferencia entre `published_at` y `created_at` de las filas publicadas durante la corrida, y SHALL fallar si supera los 10 s. Esta medida aproxima el lag de consumidores del ADR 012 desde el lado del productor: mide el retraso hasta la publicación, no el consumo.

#### Scenario: Lag dentro del límite
- **GIVEN** filas publicadas cuyo p95 de `published_at − created_at` es de 2 s
- **WHEN** la suite ejecuta la comprobación
- **THEN** pasa e informa el p95 de cada outbox

#### Scenario: Lag por encima del límite
- **GIVEN** filas publicadas cuyo p95 de `published_at − created_at` es de 12 s en el outbox de Ticketing
- **WHEN** la suite ejecuta la comprobación
- **THEN** falla e informa el outbox y su p95

### Requirement: Comprobaciones por esquema, sin cruzar servicios
Cada comprobación SHALL consultar un solo esquema de servicio, sin JOINs entre esquemas de servicios distintos, y SHALL imprimir la consulta ejecutada y su resultado en el resumen.

#### Scenario: Consulta por esquema
- **WHEN** la suite ejecuta las comprobaciones
- **THEN** cada consulta lee únicamente tablas de un esquema y el resumen incluye su texto y su resultado

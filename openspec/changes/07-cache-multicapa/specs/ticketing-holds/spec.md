# Spec Delta

## ADDED Requirements

### Requirement: Los holds no usan ni se guardan en caché
Ticketing SHALL resolver la creación y la liberación de holds consultando siempre PostgreSQL, sin leer disponibilidad cacheada, y SHALL responder `POST /holds` y `DELETE /holds/{hold_id}` con `Cache-Control: no-store`.

#### Scenario: Disponibilidad cacheada desactualizada
- **GIVEN** una entrada de disponibilidad en caché que muestra un asiento libre y ese asiento ya vendido en PostgreSQL
- **WHEN** un cliente envía `POST /holds` sobre ese asiento
- **THEN** responde HTTP 409 con `code = "SEAT_UNAVAILABLE"` y no crea el hold

#### Scenario: Cabecera en la respuesta
- **WHEN** un cliente crea un hold con `POST /holds`
- **THEN** la respuesta HTTP 201 incluye `Cache-Control: no-store`

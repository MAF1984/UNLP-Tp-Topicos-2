# Spec Delta

## ADDED Requirements

### Requirement: Rutas de la sala de espera virtual
La tabla declarativa de rutas del Gateway SHALL declarar `POST /waiting-room/events/{event_id}/join`, `GET /waiting-room/events/{event_id}/position` y `DELETE /waiting-room/events/{event_id}/position` como privadas, solo para el rol `client` y hacia el upstream `waiting-room`. El Gateway SHALL reenviar `X-Admission-Token` a Ticketing sin modificarlo.

#### Scenario: Cliente en la cola
- **WHEN** un cliente autenticado invoca `POST /waiting-room/events/{event_id}/join`
- **THEN** el Gateway reenvía la solicitud a `waiting-room` con su JWT y devuelve su respuesta

#### Scenario: Sin credenciales o con otro rol
- **WHEN** se invoca una ruta de la sala de espera sin JWT, o con rol `admin` o `event_owner`
- **THEN** el Gateway responde HTTP 401 o HTTP 403 sin consultar al upstream

#### Scenario: Token de admisión en la compra
- **WHEN** un cliente invoca `POST /holds` con `X-Admission-Token`
- **THEN** el Gateway reenvía la cabecera intacta a `ticketing`

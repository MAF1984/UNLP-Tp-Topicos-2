## ADDED Requirements

### Requirement: Un evento cancelado no admite holds nuevos
El servicio Ticketing SHALL rechazar con 409 `EVENT_NOT_ON_SALE`, sin crear hold ni consumir inventario, todo `POST /holds` sobre un evento cuyo `event_sale` esté en `CANCELLED`. Los holds y las órdenes ya existentes SHALL no verse afectados por la cancelación.

#### Scenario: Hold sobre evento cancelado
- **GIVEN** un evento con `event_sale` en `CANCELLED` y un asiento libre
- **WHEN** un cliente envía `POST /holds` sobre ese asiento
- **THEN** responde 409 con `code = "EVENT_NOT_ON_SALE"` y el asiento sigue sin asignación

#### Scenario: Hold previo a la cancelación
- **GIVEN** un cliente con un hold `HELD` vigente y el evento recién cancelado
- **WHEN** el cliente envía `POST /orders` con ese hold
- **THEN** la orden se crea con el flujo normal de pago (los reembolsos por cancelación corresponden al ADR 008)

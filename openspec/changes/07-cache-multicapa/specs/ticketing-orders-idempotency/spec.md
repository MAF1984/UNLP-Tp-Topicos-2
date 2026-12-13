# Spec Delta

## ADDED Requirements

### Requirement: Las respuestas de órdenes no son almacenables
Ticketing SHALL responder `POST /orders` y `GET /orders/{order_id}` con `Cache-Control: private, no-store`, igual que `GET /orders`, y SHALL resolver la creación de órdenes sin leer de la caché.

#### Scenario: Cabecera al crear y consultar una orden
- **GIVEN** un cliente con un hold vigente
- **WHEN** crea la orden con `POST /orders` y la consulta con `GET /orders/{order_id}`
- **THEN** las dos respuestas incluyen `Cache-Control: private, no-store`

# Spec Delta

## ADDED Requirements

### Requirement: Configuración de sala de espera virtual al crear un evento
El formulario de creación de eventos del organizador (`/owner/events/new`) SHALL incluir una opción booleana para activar la sala de espera virtual (`requires_queue`, desactivada por defecto) y SHALL enviarla en el payload de `POST /events`, mostrando luego un distintivo visible en el detalle del evento cuando esté habilitada.

#### Scenario: Organizador crea un evento con sala de espera virtual activada
- **GIVEN** un `event_owner` autenticado en `/owner/events/new`
- **WHEN** marca la opción `requires_queue` y envía un formulario válido con token CSRF
- **THEN** la web invoca `POST /events` incluyendo `"requires_queue": true` y redirige al detalle del evento en `DRAFT`

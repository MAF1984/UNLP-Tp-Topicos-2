# Spec Delta

## ADDED Requirements

### Requirement: Propagación del token de admisión al retener
Cuando un cliente crea un hold (`POST /events/<event_id>/hold`), la web SHALL adjuntar la cabecera `X-Admission-Token` si la sesión de servidor posee un token de admisión vigente para ese `event_id`. Si el Gateway responde HTTP 403 `ADMISSION_REQUIRED`, la web SHALL descartar cualquier token previo de ese evento y redirigir a `/events/<event_id>/waiting-room`.

#### Scenario: Hold en evento con cola envía X-Admission-Token guardado en sesión
- **GIVEN** un `client` autenticado cuya sesión de servidor guarda un `admission_token` vigente para `event_id`
- **WHEN** envía la selección de entradas en `POST /events/<event_id>/hold`
- **THEN** la web llama a `POST /holds` incluyendo la cabecera `X-Admission-Token` con ese token

#### Scenario: Hold rechazado por ADMISSION_REQUIRED redirige a la sala de espera
- **GIVEN** un `client` sin token de admisión o con token vencido para un evento con `requires_queue = true`
- **WHEN** `POST /holds` responde HTTP 403 `ADMISSION_REQUIRED`
- **THEN** la web limpia el token de ese evento en sesión y redirige a `/events/<event_id>/waiting-room`

### Requirement: Mis tickets persistentes desde el historial de órdenes
La vista "Mis tickets" (`/tickets`) SHALL consultar el historial paginado de órdenes del cliente mediante `GET /orders`, complementando los títulos de eventos (`GET /events/{id}` deduplicado, con degradación silenciosa) y etiquetas locales de asientos/zonas cuando existan en sesión, de modo que las compras pagadas y su estado de devolución sobrevivan al cierre e inicio de sesión, sin renderizar códigos QR.

#### Scenario: Mis tickets sobreviven a una nueva sesión tras cerrar sesión
- **GIVEN** un `client` que inicia una sesión nueva (sin historial local de órdenes en sesión) y tiene órdenes `PAID` en `GET /orders`
- **WHEN** abre `/tickets`
- **THEN** la web lista sus órdenes pagadas con el título del evento, detalle de tickets, total y estado/solicitud de devolución

#### Scenario: Cliente sin órdenes en su cuenta
- **GIVEN** un `client` para el cual `GET /orders` devuelve `items` vacío
- **WHEN** abre `/tickets`
- **THEN** la web muestra un estado vacío claro con enlace al catálogo de eventos

## REMOVED Requirements

### Requirement: Mis tickets desde la sesión
**Reason**: Ticketing ya expone el listado paginado persistente `GET /orders` para el rol `client`, eliminando la limitación efímera de la demo de Etapa I.
**Migration**: Reemplazado por `Mis tickets persistentes desde el historial de órdenes`, manteniendo el enriquecimiento con etiquetas de sesión cuando estén disponibles.

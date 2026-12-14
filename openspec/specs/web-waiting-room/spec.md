# web-waiting-room Specification

## Purpose

Define el flujo de sala de espera virtual en ByteTicket Web para eventos con alta demanda (`requires_queue = true`): ingreso a la cola, seguimiento periódico por HTMX, resguardo del token de admisión exclusivamente en sesión de servidor, salida de la cola y manejo de degradación cuando la sala no está disponible.

## Requirements

### Requirement: Ingreso y seguimiento en la sala de espera virtual
La web SHALL ofrecer la ruta `/events/<event_id>/waiting-room` exclusiva para usuarios con rol `client`, que invoca `POST /waiting-room/events/{event_id}/join` al entrar y actualiza el estado mediante polling HTMX hacia `GET /events/<event_id>/waiting-room/status` (consultando `GET /waiting-room/events/{event_id}/position` y respetando `poll_after_ms`).

#### Scenario: Cliente entra en cola y ve su posición
- **GIVEN** un `client` autenticado que abre `/events/<event_id>/waiting-room`
- **WHEN** el Gateway responde 200 con `status = "WAITING"`, `position = 12`, `ahead = 11` y `poll_after_ms = 3000`
- **THEN** la web muestra su posición (`12`), la cantidad de personas delante (`11`) y configura el refresco HTMX cada `3000 ms`

#### Scenario: Visitante anónimo u otro rol intenta entrar a la sala de espera
- **WHEN** un visitante sin sesión abre `/events/<event_id>/waiting-room`
- **THEN** la web redirige a `/login`
- **AND** si un `event_owner` o `admin` intenta acceder, la web responde HTTP 403 sin invocar al Gateway

#### Scenario: Evento no requiere sala de espera (409)
- **WHEN** el Gateway responde HTTP 409 `QUEUE_NOT_REQUIRED` al intentar unirse
- **THEN** la web redirige al detalle del evento `/events/<event_id>` para continuar la compra normalmente

### Requirement: Resguardo en servidor del token de admisión
Cuando el Gateway devuelve `status = "ADMITTED"` con `admission_token` y `expires_at`, la web SHALL almacenar ese token únicamente en la sesión de servidor indexado por `event_id`, MUST NOT incluir el valor del token en el HTML ni en cabeceras hacia el navegador, y SHALL ofrecer el enlace directo para seleccionar entradas en `/events/<event_id>`.

#### Scenario: Cliente admitido recibe acceso sin exponer el token al navegador
- **GIVEN** un `client` en `/events/<event_id>/waiting-room`
- **WHEN** el polling recibe `status = "ADMITTED"` con `admission_token`
- **THEN** la web guarda el token en la sesión de servidor, muestra el acceso al detalle del evento y ninguna parte del HTML ni de las cabeceras contiene el texto del token

### Requirement: Salida de la cola y manejo de indisponibilidad
La web SHALL permitir abandonar la cola mediante `POST /events/<event_id>/waiting-room/leave` protegido con CSRF (invocando `DELETE /waiting-room/events/{event_id}/position` y limpiando el token local), y SHALL mostrar un mensaje claro en español con `request_id` ante `503 QUEUE_UNAVAILABLE` o `429 TOO_MANY_REQUESTS`.

#### Scenario: Cliente abandona la sala de espera
- **GIVEN** un `client` en cola o admitido en un evento
- **WHEN** envía `POST /events/<event_id>/waiting-room/leave` con token CSRF válido
- **THEN** la web llama a `DELETE /waiting-room/events/{event_id}/position`, elimina cualquier token de admisión guardado para ese evento y redirige al detalle del evento

#### Scenario: Sala de espera no disponible (503)
- **WHEN** el Gateway responde HTTP 503 `QUEUE_UNAVAILABLE`
- **THEN** la web muestra una página o aviso de servicio temporalmente no disponible con el `request_id` y sin error 500

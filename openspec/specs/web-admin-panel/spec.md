# web-admin-panel Specification

## Purpose

Define el panel de administración de ByteTicket Web (`/admin`), exclusivo para usuarios autenticados con rol `admin`, permitiendo gestionar devoluciones pendientes (aprobar y rechazar) y administrar roles y estado activo de usuarios a través del API Gateway.

## Requirements

### Requirement: Acceso exclusivo del rol admin al panel de administración
La web SHALL exponer las rutas bajo `/admin` únicamente a usuarios autenticados con rol `admin`. Un visitante anónimo SHALL ser redirigido a `/login`, y un usuario con rol `client` o `event_owner` SHALL recibir HTTP 403 sin invocar al API Gateway.

#### Scenario: Visitante sin sesión intenta abrir /admin
- **WHEN** un visitante anónimo solicita `GET /admin`
- **THEN** la web redirige a `/login?next=/admin`

#### Scenario: Cliente u organizador intenta abrir /admin
- **GIVEN** un usuario autenticado con rol `client` o `event_owner`
- **WHEN** solicita `GET /admin` o cualquier acción administrativa
- **THEN** la web responde HTTP 403 sin invocar al API Gateway

### Requirement: Gestión administrativa de devoluciones
El panel `/admin` SHALL listar devoluciones paginadas vía `GET /refunds` (filtro opcional por `status`, por defecto `REQUESTED`), enriquecer cada fila con el título del evento (`GET /events/{event_id}`, con degradación silenciosa) y el correo del usuario (`GET /admin/users`), permitir aprobar y rechazar con motivo obligatorio protegidos con CSRF, traducir `409 REFUND_INVALID_STATE` y enlazar cada fila para filtrar/precargar al usuario en la sección de usuarios.

#### Scenario: Administrador aprueba una devolución pendiente
- **GIVEN** un `admin` viendo una devolución en estado `REQUESTED` en `/admin`
- **WHEN** envía el formulario de aprobación con una nota y `csrf_token` válido
- **THEN** la web invoca `POST /refunds/{refund_id}/approve`, muestra confirmación y redirige al panel

#### Scenario: Administrador rechaza una devolución con motivo
- **GIVEN** un `admin` viendo una devolución `REQUESTED`
- **WHEN** envía el rechazo con un motivo no vacío y `csrf_token` válido
- **THEN** la web invoca `POST /refunds/{refund_id}/reject`, muestra confirmación y redirige al panel

#### Scenario: Rechazo sin motivo es rechazado en validación local
- **GIVEN** un `admin` en `/admin` intentando rechazar una devolución
- **WHEN** envía el formulario de rechazo con motivo vacío o solo espacios
- **THEN** la web muestra un aviso de validación en español y no invoca al API Gateway

#### Scenario: Devolución ya procesada devuelve conflicto 409
- **GIVEN** una devolución que fue aprobada o rechazada concurrentemente por otro administrador
- **WHEN** el administrador envía aprobar o rechazar y el Gateway responde HTTP 409 `REFUND_INVALID_STATE`
- **THEN** la web muestra un aviso en español indicando que la devolución ya fue procesada y redirige al panel sin error 500

#### Scenario: Atajo desde una devolución precarga el usuario en gestión de usuarios
- **GIVEN** un `admin` consultando `/admin` con al menos una devolución listada
- **WHEN** sigue el enlace "Gestionar usuario" de una fila (con parámetro `user_id` o email)
- **THEN** el panel `/admin` enfoca y precarga ese usuario en la sección de gestión de usuarios

#### Scenario: Fila de devolución muestra título del evento y correo del solicitante
- **GIVEN** una devolución en `GET /refunds` con `event_id` y `user_id`
- **WHEN** el `admin` abre `/admin`
- **THEN** la fila muestra el título del evento y el correo electrónico del solicitante; si la consulta de evento falla, degrada mostrando el identificador sin romper la vista

### Requirement: Gestión administrativa de roles y estados de usuarios
El panel `/admin` SHALL listar usuarios paginados consultando `GET /admin/users` con buscador por correo (`user_q`) y filtro por rol (`user_role`), permitiendo actualizar rol (`PATCH /admin/users/{user_id}/role`) y estado activo (`PATCH /admin/users/{user_id}/status` con `{"is_active": true|false}`) directamente desde cada fila sin copiar UUIDs, manteniendo validación de UUID y traduciendo `404`, `409 LAST_ADMIN_PROTECTED` y `422` al español.

#### Scenario: Listado y búsqueda de usuarios por correo
- **GIVEN** un `admin` autenticado en `/admin`
- **WHEN** busca usuarios con `?user_q=cliente`
- **THEN** la web consulta `GET /admin/users?q=cliente` y muestra la tabla con email, rol, estado (Habilitado/Deshabilitado) y formularios CSRF de cambio de rol y estado por fila

#### Scenario: Cambio de rol exitoso
- **GIVEN** un `admin` autenticado en `/admin`
- **WHEN** envía el formulario con un `user_id` UUID válido, rol `event_owner` y `csrf_token` válido
- **THEN** la web invoca `PATCH /admin/users/{user_id}/role` con `{"role": "event_owner"}` y muestra un aviso de éxito

#### Scenario: Cambio de estado activo exitoso
- **GIVEN** un `admin` autenticado en `/admin`
- **WHEN** envía el formulario de estado con un `user_id` UUID válido, acción deshabilitar (`is_active=false`) y `csrf_token` válido
- **THEN** la web invoca `PATCH /admin/users/{user_id}/status` con `{"is_active": false}` y muestra un aviso de éxito

#### Scenario: Protección del último administrador activo (409)
- **GIVEN** un `admin` intentando degradar o deshabilitar al único administrador activo del sistema
- **WHEN** el API Gateway responde HTTP 409 `LAST_ADMIN_PROTECTED`
- **THEN** la web muestra un mensaje claro en español explicando que no se puede quitar ni deshabilitar al último administrador activo

#### Scenario: UUID inválido al gestionar usuario
- **WHEN** el administrador envía un identificador que no es un UUID válido
- **THEN** la web muestra un error de validación en español sin invocar al API Gateway

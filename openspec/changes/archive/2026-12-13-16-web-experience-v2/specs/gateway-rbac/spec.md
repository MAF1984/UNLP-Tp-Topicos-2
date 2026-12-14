# Spec Delta

## ADDED Requirements

### Requirement: Ruta administrativa de listado de usuarios hacia Identity
La tabla declarativa de rutas del API Gateway SHALL declarar `GET /admin/users` como ruta protegida exclusiva para el rol `admin` dirigida al upstream `identity`, propagando `Authorization`, `X-Request-ID`, `traceparent` y los parámetros de consulta (`q`, `role`, `page`, `page_size`), y descartando cabeceras `X-User-*`.

#### Scenario: Administrador consulta GET /admin/users vía Gateway
- **GIVEN** un `admin` autenticado con JWT ES256 válido
- **WHEN** invoca `GET /admin/users?q=cliente&page=1`
- **THEN** el Gateway reenvía la solicitud al upstream `identity` preservando la query y `Authorization`, y devuelve HTTP 200 con la página de usuarios

#### Scenario: Cliente u organizador rechazado en GET /admin/users
- **WHEN** un usuario con rol `client` o `event_owner` invoca `GET /admin/users`
- **THEN** el Gateway responde HTTP 403 `FORBIDDEN_ROLE` sin contactar al upstream `identity`

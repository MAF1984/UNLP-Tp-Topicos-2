# Spec Delta

## ADDED Requirements

### Requirement: Listado administrativo paginado de usuarios
`GET /admin/users` SHALL permitir exclusivamente al rol `admin` listar usuarios de forma paginada (`page >= 1`, `page_size` entre 1 y 50, por defecto 20), con filtro opcional `q` (búsqueda insensible a mayúsculas por subcadena de `email`) y filtro opcional `role`, devolviendo `{items, total, page, page_size}` sin exponer jamás `password_hash`.

#### Scenario: Administrador lista y filtra usuarios por correo y rol
- **GIVEN** usuarios registrados en Identity con distintos emails y roles
- **WHEN** un `admin` autenticado invoca `GET /admin/users?q=demo&role=client&page=1&page_size=10`
- **THEN** Identity responde HTTP 200 con `{items, total, page, page_size}` filtrados correctamente y ningún elemento contiene `password_hash`

#### Scenario: Rol insuficiente o falta de autenticación
- **WHEN** un visitante anónimo o un usuario con rol `client` o `event_owner` invoca `GET /admin/users`
- **THEN** Identity responde HTTP 401 `UNAUTHENTICATED` o HTTP 403 `FORBIDDEN_ROLE`

#### Scenario: Parámetros de filtro o paginación inválidos
- **WHEN** un `admin` invoca `GET /admin/users` con un `role` inexistente o `page_size` fuera de rango (`0` o `51`)
- **THEN** Identity responde HTTP 422 `VALIDATION_ERROR`

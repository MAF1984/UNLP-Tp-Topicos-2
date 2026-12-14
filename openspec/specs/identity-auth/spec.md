# identity-auth Specification

## Purpose

Gestiona identidad y autenticación: registro seguro, login protegido contra fuerza bruta, tokens JWT stateless con roles, refresh rotativo, administración de usuarios con auditoría inmutable y publicación de claves públicas, sin acoplar a otros microservicios a su base de datos.

## Requirements

### Requirement: Formato de error estable
Toda respuesta de error de Identity SHALL usar el cuerpo `{"error": {"code", "message", "request_id"}}` con un `code` estable en mayúsculas, sin trazas ni detalles internos.

#### Scenario: Error de validación
- **WHEN** una petición no cumple el esquema de entrada
- **THEN** responde HTTP 422 con `error.code = "VALIDATION_ERROR"` y el `request_id` recibido en `X-Request-ID`

### Requirement: Registro de usuarios
Identity SHALL permitir `POST /auth/register` con email y contraseña, aceptando solo los roles `client` y `event_owner`. El email se normaliza (trim y minúsculas) y la contraseña (10 a 128 caracteres, distinta del email) se guarda con Argon2id.

#### Scenario: Registro exitoso
- **GIVEN** que no existe `ana@example.com`
- **WHEN** se envía `POST /auth/register` válido con rol `client` o `event_owner`
- **THEN** responde HTTP 201 con `id`, `email`, `role` y `created_at`, sin exponer hash alguno

#### Scenario: Email duplicado sin distinguir mayúsculas
- **GIVEN** que existe `ana@example.com`
- **WHEN** se registra `  Ana@Example.COM `
- **THEN** responde HTTP 409 con `error.code = "EMAIL_ALREADY_EXISTS"` y no crea usuario

#### Scenario: Datos inválidos
- **WHEN** el email es malformado, la contraseña tiene menos de 10 o más de 128 caracteres, o es igual al email
- **THEN** responde HTTP 422 `VALIDATION_ERROR` y no persiste nada

#### Scenario: Intento de autoasignarse admin
- **WHEN** se envía `POST /auth/register` con rol `admin`
- **THEN** responde HTTP 403 con `error.code = "FORBIDDEN_ROLE"` y no persiste nada

### Requirement: Bootstrap idempotente del primer admin
Al iniciar, Identity SHALL crear un usuario `admin` a partir de `BOOTSTRAP_ADMIN_EMAIL` y `BOOTSTRAP_ADMIN_PASSWORD` solo si no existe ningún admin, sin duplicarlo en reinicios.

#### Scenario: Primer arranque con variables definidas
- **GIVEN** que no existe ningún admin y las variables están definidas
- **WHEN** Identity inicia
- **THEN** existe exactamente un admin activo y puede iniciar sesión

#### Scenario: Reinicio o variables ausentes
- **WHEN** Identity inicia con un admin ya existente, o sin variables definidas
- **THEN** no crea ni modifica usuarios y, sin variables y sin admin, registra una advertencia

### Requirement: Inicio de sesión
Identity SHALL autenticar con `POST /auth/login` y emitir un access token y un refresh token. Credenciales incorrectas, email inexistente y usuario deshabilitado SHALL ser indistinguibles en respuesta y en tiempo de procesamiento.

#### Scenario: Login exitoso
- **GIVEN** un usuario activo con credenciales válidas
- **WHEN** envía `POST /auth/login`
- **THEN** responde HTTP 200 con `access_token`, `refresh_token`, `token_type: "bearer"` y `expires_in` en segundos (900)

#### Scenario: Credenciales inválidas o usuario deshabilitado
- **WHEN** la contraseña es incorrecta, el email no existe o el usuario está deshabilitado
- **THEN** responde HTTP 401 con `error.code = "INVALID_CREDENTIALS"` y verifica igualmente un hash para igualar tiempos

### Requirement: Bloqueo progresivo de login
Tras 5 fallos consecutivos para un email, Identity SHALL bloquear el login de ese email 1 minuto, duplicando el bloqueo en cada nuevo ciclo hasta 15 minutos. Un login exitoso reinicia el contador.

#### Scenario: Bloqueo por fallos repetidos
- **WHEN** ocurren 5 logins fallidos consecutivos del mismo email
- **THEN** el siguiente intento, incluso con contraseña correcta, responde HTTP 429 con `error.code = "ACCOUNT_LOCKED"` y header `Retry-After` en segundos

#### Scenario: Login exitoso reinicia el contador
- **GIVEN** 3 fallos consecutivos sin llegar al bloqueo
- **WHEN** el usuario inicia sesión correctamente
- **THEN** el contador de fallos vuelve a 0

### Requirement: Access token JWT ES256
El access token SHALL ser un JWT firmado con ES256 que incluya `sub`, `role`, `iss = "ticketera-identity"`, `aud = "ticketera-api"`, `iat`, `exp` (15 minutos), `jti` y el `kid` de la clave en el header.

#### Scenario: Claims del token emitido
- **WHEN** un login exitoso emite un access token
- **THEN** decodificado con la clave pública del `kid`, contiene todos los claims obligatorios, `exp - iat = 900` y su `role` es el vigente del usuario

### Requirement: Rotación de refresh tokens
`POST /auth/refresh` SHALL canjear un refresh token vigente (7 días) por un nuevo par, invalidando el anterior de forma atómica y leyendo el rol y el estado actuales del usuario. La reutilización SHALL revocar toda la familia.

#### Scenario: Renovación exitosa
- **GIVEN** un refresh token vigente y no usado
- **WHEN** se envía `POST /auth/refresh`
- **THEN** responde HTTP 200 con nuevo par de tokens, el anterior queda revocado y el nuevo access token refleja el rol actual

#### Scenario: Reutilización de un token ya rotado
- **WHEN** se reenvía un refresh token ya consumido
- **THEN** se revoca toda su familia y responde HTTP 401 con `error.code = "REFRESH_TOKEN_REUSED"`

#### Scenario: Token desconocido, expirado o usuario deshabilitado
- **WHEN** el refresh token no existe, expiró o pertenece a un usuario deshabilitado
- **THEN** responde HTTP 401 con `error.code = "INVALID_REFRESH_TOKEN"`

#### Scenario: Canje concurrente del mismo token
- **WHEN** 10 solicitudes simultáneas canjean el mismo refresh token vigente
- **THEN** exactamente una responde HTTP 200 y las demás HTTP 401

### Requirement: Logout
`POST /auth/logout` SHALL revocar la familia del refresh token recibido. El access token ya emitido sigue vigente hasta su expiración.

#### Scenario: Logout exitoso e idempotente
- **WHEN** un usuario autenticado envía `POST /auth/logout` con su refresh token, incluso repetido
- **THEN** responde HTTP 204 y ese refresh token ya no puede canjearse

### Requirement: Perfil propio
`GET /auth/me` SHALL devolver el perfil del usuario autenticado según el `sub` del token.

#### Scenario: Perfil con token válido
- **WHEN** se invoca `GET /auth/me` con un access token válido
- **THEN** responde HTTP 200 con `id`, `email`, `role`, `is_active` y `created_at`

### Requirement: Identity valida el token por sí mismo
Identity SHALL verificar firma, `iss`, `aud` y `exp` del token en cada endpoint protegido y SHALL derivar identidad y rol solo del JWT, ignorando cualquier header `X-User-*`.

#### Scenario: Acceso directo sin token o con rol insuficiente
- **WHEN** se invoca un endpoint protegido directamente sin token, o con rol insuficiente, o con `X-User-Role: admin` falsificado
- **THEN** responde HTTP 401 `UNAUTHENTICATED` sin token válido o HTTP 403 `FORBIDDEN_ROLE` con rol insuficiente

### Requirement: Publicación de claves públicas
`GET /.well-known/jwks.json` SHALL publicar solo claves públicas activas, incluida la anterior durante la ventana de rotación, con `Cache-Control: public, max-age=600`.

#### Scenario: Consulta de JWKS
- **WHEN** se solicita `GET /.well-known/jwks.json`
- **THEN** responde HTTP 200 con las claves y su `kid`, sin material privado

#### Scenario: Rotación de clave de firma
- **GIVEN** que se configura una nueva clave y se conserva la anterior como pública
- **WHEN** se solicita el JWKS
- **THEN** lista ambos `kid`, y los tokens firmados con la clave anterior siguen siendo verificables hasta expirar

### Requirement: Administración de roles
`PATCH /admin/users/{id}/role` SHALL permitir a un admin cambiar el rol de un usuario (`admin`, `event_owner`, `client`), registrando auditoría en la misma transacción. El sistema SHALL impedir dejar el sistema sin admin activo.

#### Scenario: Cambio de rol exitoso con auditoría
- **WHEN** un admin cambia el rol de un usuario existente a un rol válido
- **THEN** responde HTTP 200 y registra en `audit_log` actor, acción, estado anterior y posterior y `trace_id` en la misma transacción

#### Scenario: Usuario inexistente o rol inválido
- **WHEN** el usuario no existe o el rol no es válido
- **THEN** responde HTTP 404 `USER_NOT_FOUND` o HTTP 422 `VALIDATION_ERROR` sin modificar datos

#### Scenario: Protección del último admin
- **GIVEN** que existe un único admin activo
- **WHEN** se intenta degradar su rol o deshabilitarlo, incluso a sí mismo
- **THEN** responde HTTP 409 con `error.code = "LAST_ADMIN_PROTECTED"` sin modificar datos

### Requirement: Habilitar y deshabilitar usuarios
`PATCH /admin/users/{id}/status` SHALL permitir a un admin activar o desactivar un usuario. Desactivar revoca todas sus familias de refresh tokens y queda auditado.

#### Scenario: Deshabilitar usuario
- **WHEN** un admin desactiva a un usuario activo
- **THEN** responde HTTP 200, el usuario no puede iniciar sesión ni refrescar y la acción queda en `audit_log`

### Requirement: Auditoría inmutable
La tabla `audit_log` SHALL ser append-only: el rol de BD de Identity solo tiene permiso INSERT sobre ella.

#### Scenario: Intento de modificar la auditoría
- **WHEN** el rol de BD de Identity ejecuta UPDATE o DELETE sobre `audit_log`
- **THEN** la base de datos rechaza la operación por falta de permisos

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

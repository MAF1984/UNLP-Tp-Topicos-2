# Spec Delta: identity-auth

## Purpose

Gestiona el ciclo de vida de identidad y autenticación de usuarios en la plataforma mediante registro seguro, emisión de tokens JWT stateless con roles y rotación de refresh tokens sin acoplar el resto de los microservicios a la base de datos de usuarios.

## ADDED Requirements

### Requirement: Registro de usuarios con roles y credenciales seguras
El Identity Service SHALL permitir el registro de nuevos usuarios mediante `POST /auth/register` validando unicidad de email, formato de entrada y rol permitido (`client`, `event_owner`), almacenando la contraseña hasheada con Argon2id.

#### Scenario: Registro exitoso de un cliente
- **GIVEN** que no existe un usuario registrado con el email `ana@example.com`
- **WHEN** se envía `POST /auth/register` con email válido, contraseña que cumple política mínima y rol `client`
- **THEN** el sistema responde con código HTTP 201 (Created) y retorna el perfil creado (`id`, `email`, `role`, `created_at`) sin exponer el hash de la contraseña

#### Scenario: Registro rechazado por email duplicado
- **GIVEN** que ya existe un usuario registrado con el email `ana@example.com`
- **WHEN** se envía `POST /auth/register` con el mismo email
- **THEN** el sistema responde con código HTTP 409 (Conflict) y un código de error estable `EMAIL_ALREADY_EXISTS`

#### Scenario: Registro rechazado por datos inválidos o autoasignación de rol admin
- **WHEN** se envía `POST /auth/register` con email malformado, contraseña demasiado corta o intentando registrarse directamente con rol `admin`
- **THEN** el sistema responde con código HTTP 422 (Unprocessable Entity) o 403 (Forbidden) respectivamente y no persiste ningún usuario

### Requirement: Inicio de sesión y emisión de JWT stateless
El Identity Service SHALL autenticar usuarios mediante `POST /auth/login` verificando sus credenciales contra el hash almacenado y emitiendo un access token JWT firmado asimétricamente junto con un refresh token opaco rotativo.

#### Scenario: Login exitoso con credenciales válidas
- **GIVEN** que existe un usuario activo con credenciales válidas y rol `event_owner`
- **WHEN** se envía `POST /auth/login` con su email y contraseña correctos
- **THEN** el sistema responde con código HTTP 200 (OK) retornando `access_token` (JWT con claims `sub`, `role`, `iss`, `aud`, `exp`, `jti`, `kid` y vida corta de 15 minutos), `refresh_token`, `token_type: "bearer"` y `expires_in`

#### Scenario: Login rechazado por credenciales inválidas o usuario deshabilitado
- **WHEN** se envía `POST /auth/login` con contraseña incorrecta, email inexistente o usuario deshabilitado
- **THEN** el sistema responde con código HTTP 401 (Unauthorized) con mensaje genérico `INVALID_CREDENTIALS` sin revelar si el email existe

### Requirement: Rotación segura de refresh tokens
El Identity Service SHALL permitir renovar el access token mediante `POST /auth/refresh` rotando el refresh token en cada uso y revocando toda la familia de tokens si se detecta reutilización.

#### Scenario: Renovación exitosa con refresh token vigente
- **GIVEN** que el usuario posee un refresh token vigente y no utilizado
- **WHEN** envía `POST /auth/refresh` con dicho refresh token
- **THEN** el sistema responde con código HTTP 200 (OK), invalida el refresh token anterior y entrega un nuevo par `access_token` y `refresh_token`

#### Scenario: Detección de reutilización de refresh token
- **GIVEN** que un refresh token ya fue rotado previamente
- **WHEN** se reenvía `POST /auth/refresh` con ese refresh token ya consumido
- **THEN** el sistema revoca toda la familia de refresh tokens asociada a esa sesión y responde con código HTTP 401 (Unauthorized)

### Requirement: Publicación de claves públicas JWKS y gestión administrativa de roles
El Identity Service SHALL exponer sus claves públicas en `GET /.well-known/jwks.json` para validación local stateless y permitir a administradores consultar o actualizar roles de usuarios registrando auditoría inmutable.

#### Scenario: Consulta de JWKS pública
- **WHEN** un servicio interno o el API Gateway solicita `GET /.well-known/jwks.json`
- **THEN** el sistema responde con código HTTP 200 (OK) entregando el conjunto de claves públicas activas con su `kid` correspondiente

#### Scenario: Cambio de rol de usuario por administrador con auditoría
- **GIVEN** que un usuario con rol `admin` invoca `PATCH /admin/users/{user_id}/role` con un rol válido (`admin`, `event_owner`, `client`)
- **WHEN** el usuario objetivo existe en el esquema `identity`
- **THEN** el sistema actualiza el rol, registra el cambio en la tabla `audit_log` dentro de la misma transacción y responde con código HTTP 200 (OK)

# Spec Delta: gateway-rbac

## Purpose

Centraliza en el API Gateway la validación stateless de tokens JWT y el control de acceso basado en roles (RBAC) con denegación por defecto, protegiendo las rutas de negocio sin introducir llamadas síncronas al Identity Service en cada solicitud.

## ADDED Requirements

### Requirement: Validación stateless de JWT en el API Gateway
El API Gateway SHALL validar localmente la firma, expiración (`exp`), emisor (`iss`) y audiencia (`aud`) de todo token Bearer recibido en rutas protegidas utilizando las claves públicas JWKS cacheadas.

#### Scenario: Acceso con token JWT válido sin consultar a Identity
- **GIVEN** que el API Gateway tiene en caché la clave pública correspondiente al `kid` del token
- **WHEN** un cliente invoca una ruta protegida enviando `Authorization: Bearer <jwt_valido>`
- **THEN** el API Gateway valida el token localmente, extrae `user_id` (`sub`) y `role` al contexto del request y permite continuar hacia el destino

#### Scenario: Rechazo por token ausente, malformado o expirado
- **WHEN** un cliente invoca una ruta protegida sin header `Authorization`, con firma inválida, `aud` incorrecta o token expirado
- **THEN** el API Gateway rechaza la solicitud inmediatamente con código HTTP 401 (Unauthorized) y error estructurado sin invocar servicios aguas abajo

### Requirement: Control de acceso basado en roles (RBAC) con denegación por defecto
El API Gateway SHALL aplicar una matriz de permisos por ruta y método HTTP exigiendo que el rol del JWT (`admin`, `event_owner`, `client`) esté explícitamente autorizado; toda ruta no marcada como pública requerirá autenticación.

#### Scenario: Acceso permitido según rol autorizado
- **GIVEN** que un usuario autenticado posee rol `admin`
- **WHEN** invoca un endpoint administrativo protegido (por ejemplo `PATCH /admin/users/{id}/role` o `GET /admin/ping`)
- **THEN** el API Gateway autoriza la solicitud y retorna la respuesta exitosa del servicio (HTTP 200)

#### Scenario: Acceso denegado por rol insuficiente
- **GIVEN** que un usuario autenticado posee rol `client` o `event_owner`
- **WHEN** intenta invocar un endpoint reservado exclusivamente para `admin`
- **THEN** el API Gateway rechaza la solicitud con código HTTP 403 (Forbidden) y código de error `FORBIDDEN_ROLE`

#### Scenario: Rutas públicas accesibles sin autenticación
- **WHEN** un cliente anónimo invoca `GET /health`, `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh` o `GET /.well-known/jwks.json`
- **THEN** el API Gateway permite el paso sin exigir header `Authorization`

### Requirement: Enrutamiento proxy hacia Identity Service con propagación de contexto
El API Gateway SHALL actuar como punto único de entrada reenviando las peticiones de `/auth/*` y `/admin/users/*` hacia el Identity Service con timeout explícito y propagando `X-Request-ID` y los encabezados de identidad verificada.

#### Scenario: Proxy exitoso hacia Identity Service
- **WHEN** un cliente realiza `POST /auth/login` o `GET /auth/me` contra el API Gateway
- **THEN** el API Gateway reenvía la petición al Identity Service propagando `X-Request-ID` y devuelve al cliente el código HTTP y payload resultantes

#### Scenario: Identity Service no disponible
- **WHEN** el Identity Service no responde dentro del timeout configurado o se encuentra caído
- **THEN** el API Gateway responde con código HTTP 503 (Service Unavailable) o 504 (Gateway Timeout) controlado sin exponer trazas internas

# Spec Delta: gateway-http-logging

## Purpose

Garantiza observabilidad completa en el borde mediante un middleware transversal que cronometra cada petición, valida y propaga identificadores de correlación, identifica al actor y emite exactamente un registro JSON sanitizado, cualquiera sea el desenlace.

## ADDED Requirements

### Requirement: Un registro JSON por solicitud
El Gateway SHALL emitir en stdout exactamente un registro JSON por solicitud con `timestamp` (ISO 8601 UTC), `service`, `request_id`, `trace_id`, `user_id`, `role`, `method`, `path` (sin query string), `route` (plantilla o `null`), `status_code`, `duration_ms`, `auth_ms` y `outcome`.

#### Scenario: Solicitud autenticada exitosa
- **GIVEN** un usuario autenticado con `sub = "usr-123"`
- **WHEN** el Gateway responde HTTP 200
- **THEN** el registro contiene `user_id: "usr-123"`, `status_code: 200`, `duration_ms` mayor o igual a 0 y `outcome: "OK"`

#### Scenario: Errores de cualquier etapa
- **WHEN** la respuesta es HTTP 401, 403, 404, 405, 413, 422, 500, 503 o 504
- **THEN** se emite igualmente el registro con el `status_code` real, `user_id: null` si no hubo autenticación, y `outcome` en `CLIENT_ERROR`, `AUTH_FAILED` o `SERVER_ERROR` según corresponda

#### Scenario: Corte del cliente
- **WHEN** el cliente cierra la conexión antes de completar la respuesta
- **THEN** se emite un único registro con `outcome: "ABORTED"`

#### Scenario: Excepción no controlada
- **WHEN** un handler lanza una excepción inesperada
- **THEN** responde HTTP 500 `INTERNAL_ERROR` sin traza en el cuerpo y el registro incluye solo la clase de la excepción

### Requirement: Duración total incluye autenticación
`duration_ms` SHALL medirse con reloj monotónico desde antes de cualquier procesamiento hasta el fin de la respuesta, e incluir `auth_ms`.

#### Scenario: Medición completa
- **WHEN** una solicitud protegida se autentica en 5 ms y el handler tarda 20 ms
- **THEN** el registro tiene `auth_ms` cercano a 5 y `duration_ms` mayor o igual a `auth_ms` más el tiempo del handler

### Requirement: Identificadores de correlación
El Gateway SHALL aceptar `X-Request-ID` solo si cumple `^[A-Za-z0-9._-]{1,64}$` (si no, genera un UUID v4) y SHALL propagar `traceparent` W3C (generándolo si falta). Ambos se devuelven en la respuesta y se reenvían a upstreams.

#### Scenario: X-Request-ID inválido
- **WHEN** el cliente envía `X-Request-ID` con saltos de línea, caracteres no permitidos o más de 64 caracteres
- **THEN** el Gateway lo descarta, genera un UUID v4 y lo usa en logs, respuesta y upstream

#### Scenario: Propagación de traceparent
- **WHEN** llega un `traceparent` válido
- **THEN** el registro usa su `trace_id` y la respuesta y el upstream lo reciben

### Requirement: Sanitización por lista blanca
El registro SHALL contener únicamente los campos definidos: nunca headers, cookies, query strings, cuerpos, contraseñas ni tokens.

#### Scenario: Credenciales y token en la solicitud
- **WHEN** se envía `POST /auth/login?debug=1` con contraseña en el body, o cualquier ruta con `Authorization: Bearer <token>`
- **THEN** el registro no contiene la contraseña, el token, el header `Authorization` ni el query string

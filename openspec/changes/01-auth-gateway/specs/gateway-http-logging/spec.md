# Spec Delta: gateway-http-logging

## Purpose

Garantiza observabilidad operativa completa en el borde de la plataforma mediante un middleware transversal obligatorio que cronometra cada petición HTTP, identifica al actor autenticado, propaga `X-Request-ID` y emite una bitácora JSON estructurada y sanitizada para cualquier desenlace.

## ADDED Requirements

### Requirement: Bitácora JSON estructurada obligatoria en cada petición HTTP
El middleware transversal del API Gateway SHALL iniciar un temporizador de alta precisión al recibir cada solicitud, procesar la autenticación, propagar `X-Request-ID` y emitir exactamente un registro JSON en stdout al finalizar con los campos `timestamp`, `request_id`, `user_id`, `method`, `path`, `status_code` y `duration_ms`.

#### Scenario: Registro completo de petición autenticada exitosa
- **GIVEN** que un usuario autenticado con `sub = "usr-123"` realiza una solicitud a una ruta protegida
- **WHEN** el API Gateway procesa la solicitud y responde HTTP 200
- **THEN** el middleware emite una línea JSON con `timestamp`, `request_id`, `user_id: "usr-123"`, `method`, `path`, `status_code: 200` y `duration_ms` numérico mayor o igual a 0, e incluye `X-Request-ID` en los headers de respuesta

#### Scenario: Registro obligatorio ante errores de autenticación, autorización o servidor
- **WHEN** una solicitud finaliza con código HTTP 401, 403, 404, 422 o 500
- **THEN** el middleware igual emite el registro JSON estructurado con el `status_code` real, `duration_ms` total incluyendo la etapa de autenticación, y `user_id: null` si el usuario no pudo autenticarse

### Requirement: Sanitización estricta de información sensible en bitácora
El middleware transversal del API Gateway SHALL excluir de la bitácora HTTP todo encabezado `Authorization`, `Cookie`, contraseñas, tokens JWT y cuerpos de solicitud con credenciales.

#### Scenario: Solicitud con credenciales y token Bearer no filtra secretos en logs
- **WHEN** un cliente envía `POST /auth/login` con contraseña en el body o cualquier ruta con `Authorization: Bearer <token>`
- **THEN** el registro JSON emitido en stdout no contiene el valor del token, ni la contraseña, ni el header `Authorization`

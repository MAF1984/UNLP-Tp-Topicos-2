# ticketing-admission-control Specification

## Purpose

Define cómo Ticketing proyecta si un evento exige cola y valida localmente el token de admisión al crear holds, de acuerdo con los ADR 002, 003 y 010.

## Requirements

### Requirement: Proyección de requires_queue en Ticketing
Ticketing SHALL guardar en `event_sale` el valor de `requires_queue` que reciben `catalog.event.published.v1` y `catalog.event.updated.v1`, con el mismo tratamiento idempotente y de reordenamiento que el resto de la proyección. Un evento sin valor proyectado SHALL tratarse como sin cola.

#### Scenario: Evento publicado con cola
- **WHEN** Ticketing procesa `catalog.event.published.v1` con `requires_queue = true`
- **THEN** `event_sale.requires_queue` queda en `true`

#### Scenario: Cambio posterior
- **GIVEN** un evento proyectado con `requires_queue = true`
- **WHEN** Ticketing procesa un `catalog.event.updated.v1` más nuevo con `requires_queue = false`
- **THEN** `event_sale.requires_queue` pasa a `false`, y un mensaje más viejo que llega después no lo revierte

### Requirement: Token de admisión obligatorio al crear holds de eventos con cola
`POST /holds` de un evento con `requires_queue = true` SHALL exigir la cabecera `X-Admission-Token` y SHALL responder HTTP 403 `ADMISSION_REQUIRED` si falta, está mal formada, tiene firma inválida, venció, su `sub` no es el usuario autenticado o su `evt` no es el evento del hold. Con un token válido SHALL continuar como hoy.

#### Scenario: Sin token
- **GIVEN** un evento con `requires_queue = true`
- **WHEN** un cliente autenticado invoca `POST /holds` sin `X-Admission-Token`
- **THEN** responde HTTP 403 con `error.code = "ADMISSION_REQUIRED"` y no reserva inventario

#### Scenario: Token de otro usuario, de otro evento o vencido
- **WHEN** el cliente envía un token cuyo `sub` es otro usuario, o cuyo `evt` es otro evento, o cuyo `exp` ya pasó
- **THEN** cada solicitud responde HTTP 403 con `error.code = "ADMISSION_REQUIRED"`

#### Scenario: Token válido
- **GIVEN** un token válido emitido por el Waiting Room para ese usuario y ese evento
- **WHEN** el cliente invoca `POST /holds` con `Idempotency-Key` y el token
- **THEN** responde HTTP 201 con el hold creado

#### Scenario: Un 403 no consume la Idempotency-Key
- **GIVEN** un `POST /holds` sin token que respondió HTTP 403 `ADMISSION_REQUIRED` con la clave K
- **WHEN** el cliente obtiene su token y repite la solicitud con la misma clave K
- **THEN** responde HTTP 201 con el hold creado, porque ADMISSION_REQUIRED no se guarda como respuesta de la clave

#### Scenario: Reintento idempotente tras el vencimiento
- **GIVEN** un `POST /holds` exitoso con su `Idempotency-Key`
- **WHEN** el cliente reintenta la misma solicitud después de que venció el token
- **THEN** responde HTTP 201 con la misma respuesta guardada

### Requirement: Los eventos sin cola no cambian
Para un evento con `requires_queue = false`, o sin valor proyectado, `POST /holds` SHALL comportarse exactamente como antes y SHALL ignorar la cabecera `X-Admission-Token`, aunque sea inválida.

#### Scenario: Evento sin cola con token inválido
- **GIVEN** un evento con `requires_queue = false`
- **WHEN** el cliente invoca `POST /holds` con un `X-Admission-Token` inválido
- **THEN** responde HTTP 201 y el token no se evalúa

### Requirement: Validación local con claves cacheadas
Ticketing SHALL validar la firma y los claims del token con las claves públicas del JWKS del Waiting Room cacheadas en memoria, sin llamar al Waiting Room por cada solicitud. Si no tiene ninguna clave disponible y no puede obtenerla, SHALL responder HTTP 503 `ADMISSION_UNAVAILABLE` solo para los eventos con cola.

#### Scenario: Sin llamadas por solicitud
- **GIVEN** las claves ya cacheadas
- **WHEN** Ticketing valida 100 tokens
- **THEN** no realiza ninguna llamada HTTP al Waiting Room

#### Scenario: Waiting Room caído sin claves
- **GIVEN** un arranque en frío con el JWKS inalcanzable
- **WHEN** se crea un hold de un evento con cola y otro de un evento sin cola
- **THEN** el primero responde HTTP 503 `ADMISSION_UNAVAILABLE` y el segundo HTTP 201

#### Scenario: Rotación de clave
- **GIVEN** un token firmado con una clave nueva cuyo `kid` Ticketing no conoce
- **WHEN** valida el token
- **THEN** refresca el JWKS una vez y lo acepta si la clave está publicada

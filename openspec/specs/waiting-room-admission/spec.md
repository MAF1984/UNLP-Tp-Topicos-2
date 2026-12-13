# waiting-room-admission Specification

## Purpose

Define cómo el Waiting Room admite personas hacia la compra (tasa y tope de compradores simultáneos), cómo firma el token de admisión y cómo libera los cupos, de acuerdo con los ADR 003 y 010.

## Requirements

### Requirement: Admisión con tasa máxima y tope de compradores activos
El controlador de admisión SHALL ejecutarse cada segundo y admitir, por evento, como máximo N personas por ciclo (`WR_ADMIT_PER_SECOND`) sin superar K compradores activos (`WR_MAX_ACTIVE`), tomando siempre a las primeras de la fila. Con varias instancias del servicio SHALL seguir respetando N y K.

#### Scenario: Tasa acotada
- **GIVEN** una cola con 1.000 personas, `WR_ADMIT_PER_SECOND = 10` y `WR_MAX_ACTIVE = 500`
- **WHEN** transcurren 5 ciclos
- **THEN** se admitieron como máximo 50 personas, las primeras de la fila

#### Scenario: Tope de compradores
- **GIVEN** `WR_MAX_ACTIVE = 20` y 20 compradores activos
- **WHEN** corre el controlador
- **THEN** no admite a nadie hasta que se libere algún cupo

#### Scenario: Dos instancias
- **GIVEN** dos instancias del Waiting Room sobre la misma cola
- **WHEN** corren sus controladores a la vez durante 10 ciclos
- **THEN** el total admitido no supera N por ciclo ni K activos

### Requirement: Solo se admite a quien sigue presente
El controlador SHALL admitir únicamente a quienes registraron presencia en los últimos 60 s y SHALL quitar de la cola a quienes no lo hicieron, sin consumir cupo de admisión.

#### Scenario: Primera persona ausente
- **GIVEN** una cola donde la primera persona no consulta su posición hace 90 s
- **WHEN** corre el controlador
- **THEN** la quita de la cola y admite a la siguiente persona presente

### Requirement: Token de admisión firmado
Al ser admitida, la persona SHALL recibir en su consulta de posición `status = "ADMITTED"`, un `admission_token` y `expires_at`. El token SHALL ser un JWT ES256 con `iss = "ticketera-waiting-room"`, `aud = "ticketera-admission"`, `sub` (el usuario), `evt` (el evento), `exp` (10 min), `jti` y `kid`. Consultar de nuevo antes de `exp` SHALL devolver el mismo token.

#### Scenario: Emisión
- **GIVEN** una persona admitida
- **WHEN** consulta su posición
- **THEN** responde HTTP 200 con `status = "ADMITTED"` y un token cuyo `sub` es su usuario, cuyo `evt` es el evento y cuyo `exp` es 10 min posterior a la admisión

#### Scenario: Consulta repetida
- **GIVEN** una persona admitida que ya recibió su token
- **WHEN** consulta otra vez antes de que venza
- **THEN** recibe el mismo `admission_token` y no consume otro cupo

#### Scenario: Token vencido
- **GIVEN** un token admitido hace más de 10 min
- **WHEN** la persona consulta su posición
- **THEN** responde HTTP 404 `NOT_IN_QUEUE` y debe volver a entrar en la cola

### Requirement: Publicación de la clave de verificación
El Waiting Room SHALL exponer `GET /.well-known/jwks.json` con las claves públicas de firma, públicas y sin autenticación, y SHALL poder conservar la clave anterior durante la rotación (`kid`). Sin clave configurada SHALL generar una efímera solo si `WR_ALLOW_EPHEMERAL_KEY = true`.

#### Scenario: JWKS
- **WHEN** se consulta `GET /.well-known/jwks.json`
- **THEN** responde HTTP 200 con al menos una clave EC P-256 y su `kid`, sin material privado

#### Scenario: Clave obligatoria
- **GIVEN** `WR_ALLOW_EPHEMERAL_KEY = false` y sin clave privada configurada
- **WHEN** arranca el servicio
- **THEN** el arranque falla con un mensaje que indica la variable que falta

### Requirement: Liberación de cupos de compra
Un cupo activo SHALL liberarse cuando vence el token de admisión o cuando el Waiting Room procesa `ticketing.order.paid.v1` o `ticketing.order.failed.v1` del usuario y el evento. El consumo SHALL ser idempotente.

#### Scenario: Compra completada
- **GIVEN** un comprador activo que paga su orden
- **WHEN** se procesa `ticketing.order.paid.v1`
- **THEN** su cupo se libera y el siguiente de la fila puede ser admitido

#### Scenario: Entrega duplicada
- **GIVEN** un `ticketing.order.paid.v1` ya procesado
- **WHEN** el broker lo entrega otra vez
- **THEN** no libera un segundo cupo

#### Scenario: Vencimiento
- **GIVEN** un comprador activo cuyo token venció sin comprar
- **WHEN** corre el controlador
- **THEN** su cupo vuelve a estar disponible

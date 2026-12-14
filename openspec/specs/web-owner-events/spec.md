# web-owner-events Specification

## Purpose

Define el panel básico del `event_owner` en la web demo: ver sus eventos, crearlos, definir su inventario y publicarlos para que luego puedan comprarse.

## Requirements

### Requirement: Listado de eventos propios
La web SHALL mostrar a un `event_owner` sus eventos con `GET /events/mine`, con su estado (`DRAFT`, `PUBLISHED`, `CANCELLED`) y paginación, y MUST NOT ofrecer ese panel a otros roles.

#### Scenario: Owner con eventos
- **GIVEN** un `event_owner` con un evento en `DRAFT` y otro `PUBLISHED`
- **WHEN** abre su panel
- **THEN** la web lista ambos con su estado

#### Scenario: Panel vedado a clientes
- **GIVEN** un usuario con rol `client`
- **WHEN** abre el panel del owner
- **THEN** la web responde 403 sin llamar al Gateway

### Requirement: Creación de un evento
La web SHALL permitir crear un evento con `POST /events` (título, descripción, categoría, fechas de inicio y fin interpretadas como UTC, sede y participantes), dejándolo en `DRAFT`, y mostrar los errores de validación del Gateway sin perder los datos ingresados.

#### Scenario: Creación exitosa
- **GIVEN** el formulario con datos válidos y un participante "Banda X:Músico"
- **WHEN** el owner lo envía y el Gateway responde 201
- **THEN** la web redirige al detalle del evento en `DRAFT`

#### Scenario: Fechas inválidas
- **WHEN** el Gateway responde 422 porque `ends_at` no es posterior a `starts_at`
- **THEN** la web muestra el formulario con el error y los datos ingresados conservados

### Requirement: Alta de secciones
La web SHALL permitir agregar secciones a un evento propio con `POST /events/{id}/sections`: `NUMBERED` definiendo filas con su cantidad de asientos, y `GENERAL` con su capacidad; en ambos casos con nombre y precio en unidades de moneda convertido a `price_cents`.

#### Scenario: Sección numerada por filas
- **GIVEN** el formulario con tipo `NUMBERED`, nombre "Platea", precio 15000 y filas "A:5" y "B:5"
- **WHEN** el owner lo envía
- **THEN** la web llama al Gateway con `price_cents` 1500000 y `rows` con las filas A y B de 5 asientos, y muestra la sección creada

#### Scenario: Sección general
- **GIVEN** el formulario con tipo `GENERAL`, nombre "Campo", precio 5000 y capacidad 500
- **WHEN** el owner lo envía y el Gateway responde 201
- **THEN** la web muestra la sección "Campo" con capacidad 500

#### Scenario: Nombre duplicado
- **WHEN** el Gateway responde 409 `SECTION_ALREADY_EXISTS`
- **THEN** la web informa que ya existe una sección con ese nombre

#### Scenario: Filas mal formadas
- **WHEN** el owner ingresa una fila con formato inválido
- **THEN** la web muestra el error de formato y no llama al Gateway

### Requirement: Publicación del evento
La web SHALL permitir publicar un evento propio con `POST /events/{id}/publish` y SHALL traducir los rechazos del Gateway (por ejemplo, sin secciones) a mensajes claros.

#### Scenario: Publicación exitosa
- **GIVEN** un evento propio en `DRAFT` con al menos una sección
- **WHEN** el owner pulsa publicar y el Gateway responde 200
- **THEN** la web muestra el evento como `PUBLISHED` y visible en el listado público

#### Scenario: Aviso de venta no habilitada tras publicar
- **GIVEN** un evento recién publicado por el owner
- **WHEN** la web muestra el resultado de la publicación
- **THEN** informa que el evento quedó publicado en el catálogo y que la venta requiere sembrar su inventario en Ticketing
- **AND** no ofrece ningún control de compra al owner

#### Scenario: Publicación rechazada
- **GIVEN** un evento en `DRAFT` sin secciones
- **WHEN** el Gateway rechaza la publicación con un 4xx
- **THEN** la web muestra el motivo en español y el evento sigue en `DRAFT`

### Requirement: Configuración de sala de espera virtual al crear un evento
El formulario de creación de eventos del organizador (`/owner/events/new`) SHALL incluir una opción booleana para activar la sala de espera virtual (`requires_queue`, desactivada por defecto) y SHALL enviarla en el payload de `POST /events`, mostrando luego un distintivo visible en el detalle del evento cuando esté habilitada.

#### Scenario: Organizador crea un evento con sala de espera virtual activada
- **GIVEN** un `event_owner` autenticado en `/owner/events/new`
- **WHEN** marca la opción `requires_queue` y envía un formulario válido con token CSRF
- **THEN** la web invoca `POST /events` incluyendo `"requires_queue": true` y redirige al detalle del evento en `DRAFT`

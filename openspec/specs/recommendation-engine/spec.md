# recommendation-engine Specification

## Purpose

Define el comportamiento funcional, de indexación vectorial por eventos, búsqueda híbrida (RAG), generación estructurada con LLM y anti-alucinación, resiliencia con Circuit Breaker, privacidad y observabilidad del microservicio `recommendation` (ADR 007 rev. 2).

## Requirements

### Requirement: Ingesta asíncrona, idempotente e indexación vectorial de eventos
El servicio `recommendation` SHALL consumir eventos desde el exchange `ticketera.events` (`catalog.event.published.v1`, `catalog.event.updated.v1`, `catalog.event.cancelled.v1` y `ticketing.order.paid.v1`) manteniendo su propia réplica e índice vectorial en el esquema `reco` sin leer bases ajenas, e ignorando redeliveries duplicados mediante clave `(message_id, consumer)`.

#### Scenario: Indexación al publicar o editar un evento
- **WHEN** llega `catalog.event.published.v1` (o `catalog.event.updated.v1`) con `event_id`, `title`, `category`, `owner_id`, `participants` (`[{name, role}]`), `starts_at`, `status` (y opcionalmente `description` y `venue_city`)
- **THEN** el servicio actualiza la proyección local en `reco`, genera y almacena el vector de embedding del evento y lo vuelve recuperable por búsqueda híbrida

#### Scenario: Cancelación excluye inmediatamente el evento
- **WHEN** llega `catalog.event.cancelled.v1` para un evento existente
- **THEN** el evento pasa a estado `CANCELLED` en `reco` y deja de aparecer en cualquier recomendación

#### Scenario: Idempotencia ante redelivery de compra
- **WHEN** llega `ticketing.order.paid.v1` (con `order_id`, `user_id`, `event_id`) dos veces con el mismo `message_id`
- **THEN** la compra y los puntajes de afinidad se registran exactamente una vez

### Requirement: Recomendación híbrida (RAG + perfil) y salida estructurada del LLM
El servicio SHALL exponer `GET /recommendations` (HTTP 200) aceptando `q` opcional (texto libre) y `limit` (`1..50`, default `5`), recuperando top-k candidatos reales (futuros, `PUBLISHED`, no comprados por el usuario) mediante búsqueda híbrida (similitud vectorial + palabras clave + afinidad de perfil/co-compra/popularidad) y delegando al puerto `LLMRerankerPort` el ordenamiento y la explicación con esquema Pydantic (`event_id`, `motivo` de hasta 140 caracteres, `afinidad` en `[0, 1]`).

#### Scenario: Consulta en lenguaje libre devuelve recomendaciones explicadas
- **GIVEN** eventos indexados en `reco` incluyendo shows acústicos familiares y recitales de rock
- **WHEN** un usuario consulta `GET /recommendations?q=algo+tranqui+para+ir+con+chicos&limit=3`
- **THEN** responde HTTP 200 con hasta 3 eventos futuros publicados relevantes, cada uno con `motivo` (<= 140 caracteres) y `afinidad` en `[0, 1]`

#### Scenario: Usuario con historial sin consulta libre recibe recomendaciones por afinidad
- **GIVEN** un cliente autenticado con compras previas en categoría `"Musica"`
- **WHEN** solicita `GET /recommendations?limit=5` sin `q`
- **THEN** responde HTTP 200 priorizando eventos futuros publicados afines a su historial (sin incluir eventos ya comprados, cancelados ni pasados)

#### Scenario: Usuario nuevo o anónimo sin consulta libre recibe populares
- **GIVEN** un usuario sin historial de compras (o sin token)
- **WHEN** solicita `GET /recommendations?limit=5` sin `q`
- **THEN** responde HTTP 200 con los eventos futuros publicados más populares sin invocar al LLM

#### Scenario: Parámetro limit fuera de rango
- **WHEN** se solicita `GET /recommendations?limit=0` o `limit=100`
- **THEN** responde HTTP 422 Unprocessable Entity

### Requirement: Validación anti-alucinación sobre la salida del LLM
El servicio SHALL validar toda salida del LLM contra los candidatos recuperados por el retriever y las restricciones de esquema: el LLM nunca puede introducir eventos que no hayan sido devueltos por el retriever.

#### Scenario: LLM devuelve un event_id inventado
- **GIVEN** el retriever devolvió los candidatos `["ev-1", "ev-2"]`
- **WHEN** el LLM responde incluyendo un `event_id: "ev-alucinado"` que no estaba en los candidatos
- **THEN** el servicio descarta `"ev-alucinado"` antes de responder y devuelve solo los `event_id` válidos pertenecientes al conjunto recuperado

#### Scenario: LLM devuelve lista vacía o motivo que excede 140 caracteres
- **WHEN** la salida estructurada del LLM es inválida o vacía teniendo candidatos recuperados
- **THEN** el servicio trunca o descarta la salida inválida y degrada al ordenamiento del retriever sin devolver HTTP 500

### Requirement: Circuit Breaker del LLM, caché Redis y degradación controlada
El servicio SHALL proteger las llamadas al LLM con timeout y Circuit Breaker, cachear resultados en Redis (TTL 10 min) degradando a PostgreSQL si Redis cae, y nunca romper la carga de la Home en ByteTicket Web.

#### Scenario: LLM caído o Circuit Breaker abierto degrada a top-k sin explicación
- **GIVEN** el proveedor LLM no responde, excede timeout, no tiene API key o el Circuit Breaker está abierto
- **WHEN** se solicita `GET /recommendations?q=jazz`
- **THEN** el servicio responde HTTP 200 con `degraded: true` y los top-k candidatos del retriever/afinidad con `motivo: null`

#### Scenario: Caída de Redis no rompe las recomendaciones
- **GIVEN** Redis no disponible
- **WHEN** se solicita `GET /recommendations`
- **THEN** el servicio responde HTTP 200 calculando desde PostgreSQL (`reco`) sin devolver HTTP 5xx

#### Scenario: Servicio recommendation caído no rompe la Home de ByteTicket
- **GIVEN** el servicio `recommendation` detenido o excediendo el timeout del Gateway
- **WHEN** un visitante o cliente abre `GET /` en ByteTicket Web
- **THEN** la Home responde HTTP 200 mostrando el catálogo normal sin error visible

### Requirement: Privacidad, opt-out e historial del usuario
El servicio SHALL exponer `GET /recommendations/preferences` (HTTP 200), `PATCH /recommendations/preferences` (HTTP 200) y `DELETE /recommendations/preferences/history` (HTTP 200) exclusivamente para usuarios autenticados (HTTP 401 sin token), sin almacenar PII.

#### Scenario: Personalización desactivada devuelve solo populares
- **GIVEN** un cliente autenticado que desactivó la personalización (`{"personalization_enabled": false}`)
- **WHEN** solicita `GET /recommendations` sin `q`
- **THEN** responde HTTP 200 devolviendo solo populares sin usar su historial

#### Scenario: Borrado de historial de preferencias
- **GIVEN** un cliente autenticado con afinidades acumuladas
- **WHEN** invoca `DELETE /recommendations/preferences/history`
- **THEN** responde HTTP 200, elimina sus compras/afinidades en `reco` e invalida su caché

### Requirement: Observabilidad extendida con tokens y latencia de LLM
El servicio SHALL emitir logs JSON ADR 005 con `trace_id`, `request_id`, `llm_ms` y `llm_tokens` (0 cuando no se invocó al LLM) y exponer métricas Prometheus en `GET /metrics`.

#### Scenario: Registro de latencia y tokens del LLM
- **WHEN** una solicitud `GET /recommendations?q=rock` invoca al LLM exitosamente
- **THEN** el log JSON del request incluye `llm_ms` >= 0 y `llm_tokens` >= 0, y `GET /metrics` expone `http_server_duration_seconds`

### Requirement: Enriquecimiento retrocompatible de ticketing.order.paid.v1
`Ticketing` SHALL incluir `user_id` y `event_id` en el payload de `ticketing.order.paid.v1` conservando todos los campos existentes (`order_id`, `hold_id`, `payment_id`, `total_minor`, `currency`).

#### Scenario: Orden pagada emite user_id y event_id
- **WHEN** una orden pasa a `PAID` en `Ticketing`
- **THEN** el mensaje `ticketing.order.paid.v1` en `outbox` contiene `order_id`, `hold_id`, `payment_id`, `total_minor`, `currency`, `user_id` y `event_id`

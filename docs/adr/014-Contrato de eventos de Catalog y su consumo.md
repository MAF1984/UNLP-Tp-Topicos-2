## ADR 014: Contrato de eventos de Catalog y su consumo

**Estado:** Aceptado (alineado con `06-catalog-ticketing-relay`) · **Fecha:** 12/12/2026 · **Etapa:** I (Catalog → Ticketing) y II (Recommendation, caché)

**Drivers:** Catalog registraba sus eventos en el outbox pero nadie los publicaba y su payload no coincidía con lo que Ticketing esperaba; el ADR 007 (Recommendation) y el ADR 004 (invalidación reactiva) dependen de que esos eventos circulen por el broker con un contrato estable, versionado y compartido por todos los consumidores.

**Contexto:** el ADR 009 fija el Outbox, el inbox y el envelope `{message_id, type, version, occurred_at, trace_id}`; el ADR 011 fija que Ticketing es dueño del estado de venta y Catalog de la definición del evento. Faltaba el contrato concreto de los eventos de Catalog y cómo se consumen. Detalle y alternativas: [`design.md` del change](../../openspec/changes/06-catalog-ticketing-relay/design.md) (D2, D3, D5, D7, D14).

**Alternativas consideradas:**

- *Que Catalog adopte la forma que Ticketing esperaba (`limits`, `hold_ttl_seconds`, `price_minor`)*: descartada; contamina el contrato con política de venta de Ticketing y lo acopla a un consumidor.
- *Publicar un `.v2` con la forma nueva*: innecesaria; no existían consumidores de `.v1` y los cambios son aditivos.
- *Catalog es la fuente y Ticketing traduce con una capa anticorrupción*: **elegida** (D2).

**Decisión:**

1. **Eventos y routing key** (exchange `topic` durable `ticketera.events`, routing key = nombre del evento, envelope del ADR 009 con `message_id` = `id` de la fila del outbox y `version` derivada del sufijo `.v<N>`):

| Evento | Payload (además del envelope) |
|---|---|
| `catalog.event.published.v1` | `event_id`, `title`, `description`, `category`, `owner_id`, `participants[{name, role}]`, `starts_at` (UTC), `venue_city`, `status = "PUBLISHED"`, `published_at`, `sections[{section_id, name, section_type, price_cents, currency, capacity, max_per_order, seats[{seat_id, row, number}]}]` (`seats` solo en `NUMBERED`, un elemento por asiento) |
| `catalog.event.cancelled.v1` | el mismo snapshot del evento con `status = "CANCELLED"`, más `previous_status` y `cancelled_at` |
| `catalog.event.updated.v1` | el snapshot vigente (con `description` y `venue_city`, como en `published`) más `changed_fields[]`; solo si el evento está `PUBLISHED` y cambió `title`, `description`, `category` o `participants` (D5) |
| `catalog.section.capacity_changed.v1` | `event_id`, `section_id`, `previous_capacity`, `new_capacity` |

2. **Versionado aditivo:** dentro de `v1` solo se agregan campos opcionales y todo consumidor ignora los campos que no conoce; un cambio incompatible exige un sufijo `.v2` publicado en paralelo. Ejemplo aplicado: a pedido de Recommendation (Mariano) se agregaron `description` (puede ser vacía) y `venue_city` a `published` y `updated`; `cancelled` y `capacity_changed` no los llevan, y Ticketing los ignora. `venue_city` es `venue.city` del evento (inmutable una vez publicado, por eso nunca figura en `changed_fields`).
3. **Consumo en Ticketing:** una capa anticorrupción (`catalog_contract.py`) traduce `section_type → type` y `price_cents → price_minor`; una cola propia `ticketing.catalog-events` con bindings `catalog.event.#` **y** `catalog.section.#` (el segundo es necesario: `capacity_changed` empieza con `catalog.section.`), inbox, esperas por intento y DLQ como en el ADR 009. `published` proyecta `event_sale`, secciones, asientos y zonas; `cancelled` detiene las ventas nuevas (409 `EVENT_NOT_ON_SALE`) sin borrar nada; `capacity_changed` ajusta la zona; `updated` se registra en el inbox y no tiene efecto (Ticketing no replica metadatos). Un payload inválido sigue el reintento normal y termina en la DLQ.
4. **Orden y reentregas (D7):** el orden global no se garantiza (ADR 009). El `occurred_at` del envelope es la hora de alta en el outbox; Ticketing guarda el del último evento de estado aplicado (`event_sale.last_event_at`) y el del último ajuste de capacidad (`zone_inventory.capacity_event_at`) y **ignora, sin error, todo evento más viejo**: una `published` demorada nunca reabre la venta de un evento cancelado.
5. **Tamaño (D3):** `published` lleva la lista de asientos. Con 4 secciones de 5.000 asientos pesa ≈ 1,5 MB en JSON compacto; un test fija el techo en 2 MiB, Catalog avisa con un `WARNING` por encima de 1 MiB y Ticketing inserta los asientos por lotes con `unnest` en una sola transacción. Si el tamaño se volviera un problema, la salida aditiva es partir el layout por sección.
6. **Mensajes no ruteables (D14):** Catalog publica con `mandatory=True` y publisher confirms (el canal debe abrirse con `on_return_raises=True`). Si ninguna cola está enlazada a la routing key, la fila no se marca como publicada, suma `attempts` y guarda `last_error = 'UNROUTABLE: <routing key>'`; el orden se conserva (cabeza de línea) y el orden de arranque deja de ser un requisito de corrección.

**Implicancias:**

- Positivas: un contrato único y probado de punta a punta (tests compartidos de productor y consumidor); Recommendation y la caché reutilizan los mismos mensajes; sin siembra manual de inventario.
- Negativas / riesgos: `published` es grande; un evento de Catalog sin binding bloquea el outbox (lo cubre un test de topología); un consumidor que se suma tarde no recibe el histórico (replay fuera de alcance); una reducción de capacidad por debajo de lo vendido se aplica acotada y con `WARNING` (ADR 011 rev. 3).

**Criterio de verificación:** (1) un evento publicado por la API de Catalog queda vendible en Ticketing sin pasos manuales; (2) el mismo `published` entregado 3 veces produce un solo efecto; (3) un `published` más viejo que la `cancelled` del mismo evento no reabre la venta; (4) con RabbitMQ detenido, publicar responde 200 y el evento se entrega al recuperarse el broker; (5) un payload sin `sections` termina en `ticketing.catalog-events.dlq` con `x-attempt = 5`; (6) los cuatro tipos de evento tienen binding en `ticketing.catalog-events`.

**Nota (07-cache-multicapa):** Catalog pasa a **consumir sus propios eventos** para invalidar su caché de lectura (ADR 004 rev. 3), con la cola `catalog.cache-invalidation` enlazada a `catalog.event.#` y `catalog.section.#` (con colas de espera y DLQ como `ticketing.catalog-events`; un binding más sobre el exchange, sin cambios en el contrato). Efecto por tipo de evento: `published`, `updated` y `cancelled` borran el detalle del evento y suben la versión del namespace de listados; `capacity_changed` borra solo el detalle; únicamente `cancelled` invalida las grillas de asientos. Detalle y alternativas en [`design.md` del change](../../openspec/changes/07-cache-multicapa/design.md) (D5 y D6). Un tipo nuevo bajo `catalog.event.#` se ignora con un `WARNING` hasta que se le asigne efecto.

**Nota (12-virtual-waiting-room):** `catalog.event.published.v1` y `catalog.event.updated.v1` suman el campo **aditivo y opcional `requires_queue`** (booleano; si falta, los consumidores lo tratan como `false`). Es el flag que el ADR 003 define para los eventos con sala de espera virtual: lo proyecta Ticketing en `event_sale.requires_queue` (para exigir el token de admisión en `POST /holds`) y el Waiting Room en su propio directorio de eventos, con una cola `waiting-room.catalog-events` enlazada a `catalog.event.#`. Cambiarlo en un evento publicado genera `updated` con `changed_fields = ["requires_queue"]`. Se mantiene `v1` porque el cambio es aditivo, como fija la decisión 2; los consumidores anteriores ignoran el campo y no hace falta publicar un `.v2`.


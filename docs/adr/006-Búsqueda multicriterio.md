## ADR 006: Búsqueda multicriterio

**Estado:** Aceptado (rev. 3; dividido del ADR 006 de la v1) · **Fecha:** 15/11/2026 · **Etapa:** III (el modelo de datos se prepara en la Etapa I)

**Drivers:** el enunciado pide buscar eventos por tipo, organizador, participante y fecha, con ordenamiento por relevancia, y ubica la búsqueda avanzada en la Etapa III; no hay que retrasar el núcleo transaccional ni forzar migraciones masivas.

**Contexto:** la v1 agrupaba búsqueda y recomendaciones en la Etapa II, lo que contradice el enunciado (recomendación en la II, búsqueda avanzada en la III). Se separan: las recomendaciones pasan al ADR 007.

**Alternativas consideradas:**

- *SQL con `LIKE` / `ILIKE`*: descartado; sin scoring de relevancia, sin tolerancia a errores tipográficos y con índices ineficientes.
- *Motor dedicado (OpenSearch o Elasticsearch) desde el día 1*: descartado; riesgo para el lanzamiento del núcleo y costo operativo.
- *PostgreSQL Full-Text Search con `pg_trgm`* (alternativa intermedia que la v1 no consideraba): elegida como primera implementación. `tsvector` con pesos (título A, participantes B, organizador C, descripción D), `ts_rank` para relevancia, `pg_trgm` para typos, índices GIN y filtros por tipo, fecha y organizador. No suma infraestructura.
- *OpenSearch administrado*: queda como evolución si FTS no alcanza (volumen, facetas, latencia).

**Decisión:**

1. El servicio Search mantiene una proyección de lectura (`event_search`, con `tsvector` y campos filtrables) alimentada por eventos de dominio de Catalog (`catalog.event.published.v1`, `updated`, `cancelled`) y de Ticketing (`ticketing.order.paid.v1`, para señales de popularidad). Los consumidores son idempotentes (inbox).
2. La proyección puede reconstruirse por completo (*reindex*) desde Catalog, que es la fuente de verdad. Cada documento lleva una versión para descartar eventos viejos.
3. El acceso es mediante un puerto `SearchPort`: PostgreSQL FTS es el primer adaptador y OpenSearch sería el segundo, sin cambiar a los consumidores.
4. API: `GET /events/search?q=&type=&organizer=&participant=&from=&to=&sort=relevance|date&cursor=`, con paginación por cursor y resultados cacheados 30 s (ADR 004). Se configura el diccionario `spanish`.
5. **Etapa I:** el modelo de Catalog incluye desde el inicio organizador, participantes o artistas (N:M con rol), tipo de evento, categorías y tags, venue, fecha y hora de inicio y fin, y estado de publicación. Los eventos de dominio se escriben en la tabla `outbox` (ADR 009) aunque el relay al broker se conecte después.
6. La proyección es eventualmente consistente (lag objetivo < 5 s, supuesto). Lo que muestra la búsqueda es informativo; la compra siempre se confirma contra Ticketing.

**Implicancias:**

- Positivas: relevancia y filtros múltiples sin nueva infraestructura; el núcleo transaccional sale primero; una migración futura queda aislada detrás del puerto.
- Negativas / riesgos: FTS tiene límites (facetas, escala, análisis lingüístico); hay que mantener la proyección y el reindex; el lag de indexación es visible; el estado entre la fuente de verdad y la proyección puede divergir temporalmente.

**Criterio de verificación:** (1) buscar por participante, organizador, tipo y rango de fechas devuelve exactamente el conjunto esperado; (2) una consulta con typo (por ejemplo, “Festival de Jaz”) encuentra el evento; (3) una coincidencia en el título rankea por encima de una coincidencia en la descripción; (4) borrar la proyección y reindexar produce resultados idénticos; (5) procesar dos veces el mismo evento no duplica documentos; (6) un evento publicado aparece en la búsqueda en ≤ 5 s.

### Revisión 3 (change `10-search-multicriterio`, Etapa III)

La implementación mantiene la decisión de fondo (PostgreSQL FTS con `pg_trgm`, `SearchPort`, `spanish`, caché de 30 s) pero **simplifica dos puntos de la rev. 2**. Cada uno se justifica a continuación; el resto de las decisiones 2 a 6 de la rev. 2 se reemplazan por lo que sigue.

**1. La búsqueda queda en Catalog y no en un servicio Search aparte con proyección `event_search`.**

- *Por qué:* Catalog ya es dueño de todos los datos buscables (título, descripción, categoría, sede, participantes, organizador, fechas y secciones con precio). El índice vive en `catalog.events` y un trigger lo recalcula en la misma transacción que el alta o la edición: la consistencia es inmediata, sin lag de indexación, sin reindex y sin posibilidad de que una proyección diverja de la fuente de verdad. No suma servicios, bases ni consumidores idempotentes para un catálogo que cabe en una tabla.
- *Qué se conserva:* el puerto `SearchPort` (la API y el servicio no conocen a PostgreSQL) y el contrato público `GET /events/search`. Pasar a un servicio Search separado o a OpenSearch es agregar un adaptador, no rediseñar la API.
- *Cuándo se revierte:* si el volumen, las facetas o la latencia superan lo que PostgreSQL FTS resuelve, o si la búsqueda debe escalar con independencia de Catalog, se retoma el diseño de servicio con proyección y reindex de la rev. 2.
- *Consecuencia:* el lag objetivo de indexación (< 5 s) pasa a ser 0 en PostgreSQL; el único retraso visible es el de la caché (≤ 30 s de TTL, invalidada por `catalog.event.published.v1`, `updated` y `cancelled` en menos de 5 s). Las señales de popularidad (`ticketing.order.paid.v1`) quedan fuera de esta etapa.

**2. La paginación es por página (`page` y `page_size`) y no por cursor.**

- *Por qué:* mantiene el contrato de `GET /events`, que el frontend y el Gateway ya consumen; simplifica la clave de caché (una entrada por página, sin cursores opacos que dependan del orden y de la versión del índice); y alcanza para el volumen de esta etapa, con `page_size` acotado a 100 y un `total` exacto para la interfaz.
- *Límite aceptado:* el `OFFSET` profundo se degrada linealmente y una página puede desplazarse si el catálogo cambia entre dos solicitudes.
- *Evolución:* si el catálogo crece, se agrega paginación por cursor sobre `(puntaje, starts_at, id)` detrás del mismo puerto, de forma compatible con la actual.

**Modelo de índice.** `catalog.events` agrega `search_vector` (título A, participantes B, categoría y sede C, descripción D, configuración `catalog.search_es` con `unaccent` y stemmer español) y `search_participants`, con un índice GIN de texto completo y dos índices GIN de trigramas (título y participantes). `pg_trgm` y `unaccent` se instalan en el schema `catalog` porque el rol de runtime no tiene acceso a `public`. El organizador es `owner_id` (el modelo no guarda su nombre).

**API.** `GET /events/search?q=&category=&city=&from=&to=&min_price_cents=&max_price_cents=&organizer=&participant=&sort=relevance|date&page=&page_size=`. El parámetro `type` de la rev. 2 se llama `category`, igual que en `GET /events`. La relevancia combina `ts_rank_cd` con pesos (D 0.1, C 0.2, B 0.4, A 1.0) y la similitud de trigramas del título para tolerar typos.

**Criterio de verificación (rev. 3).** Se mantienen los puntos (1), (2) y (3) de la rev. 2. El (4) pasa a ser: la migración `upgrade`, `downgrade` y `upgrade` produce resultados idénticos. El (5) deja de aplicar (no hay consumidor ni proyección). El (6) pasa a ser: un evento publicado aparece de inmediato sin caché y en ≤ 5 s con caché. Se agrega: p95 < 500 ms con al menos 2.000 eventos publicados (ADR 012).

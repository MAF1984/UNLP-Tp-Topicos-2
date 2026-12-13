    ## ADR 004: Estrategia de caché multicapa

**Estado:** Aceptado (rev. 3 — alineado con `07-cache-multicapa`; rev. 2 en la Etapa II inicial) · **Fecha:** 15/11/2026 · **Etapa:** II (el cacheo HTTP de assets puede adelantarse a la Etapa I)

**Drivers:** el portal de clientes es fuertemente de lectura; el enunciado pide definir qué cachear, dónde (cliente, CDN, servicio, distribuido), política de invalidación y TTL según el tipo de dato.

**Contexto:** consultar repetidamente la base primaria por catálogo, imágenes y disponibilidad es ineficiente y costoso. El riesgo principal es mostrar como “disponible” un evento que acaba de agotarse.

**Alternativas consideradas:**

- *Todo en la base primaria*: descartado por latencia y límites de conexiones.
- *Solo caché de cliente*: insuficiente para usuarios nuevos. La v1 la descartaba por completo, pero `Cache-Control` y ETag son casi gratuitos y se incluyen como una capa más.
- *Una única caché distribuida*: descartada; convierte a Redis en punto único de falla de lectura.

**Decisión:** caché en cuatro capas: navegador (`Cache-Control`, ETag), CDN/edge, in-process por servicio y distribuida (Redis).

| Dato | Capa | TTL | Invalidación |
|---|---|---|---|
| Assets estáticos con hash en el nombre (CSS, JS) | Navegador + CDN | 1 año, `immutable` | Nuevo nombre de archivo en cada build |
| Imágenes de eventos | CDN + navegador | 24 h | Purga por surrogate key al editar el evento |
| Detalle de evento publicado | Redis (+ CDN opcional) | 60 s ± jitter | Eventos `event.updated`, `cancelled`, `published` |
| Listados y resultados de búsqueda | Redis | 30 s | Versión de namespace; TTL |
| Disponibilidad por zona (informativa) | Redis | 5 s | TTL; push opcional desde Ticketing |
| Mapa de asientos (informativo) | Redis | 2–5 s | TTL; push por SSE en eventos calientes |
| Grilla de asientos de una sección publicada (layout inmutable) | Redis | 10 min ± jitter | `catalog.event.cancelled.v1` |
| Datos de referencia (categorías, tipos, venues) | In-process | 5 min | TTL |
| Claves públicas JWKS | In-process | 10 min | TTL; refresco ante `kid` desconocido |
| Perfil, órdenes, tickets, pagos | Sin caché compartida | — | `Cache-Control: private, no-store` |

Reglas:

1. **El camino de compra nunca lee de caché.** Hold, orden y pago consultan siempre PostgreSQL (ADR 002). La disponibilidad cacheada es solo informativa y la UI tolera un 409 al intentar comprar.
2. **Redis de caché es una instancia distinta** de la del Waiting Room y de cualquier dato de estado: política `allkeys-lru` con `maxmemory`. Ningún dato cacheado es fuente de verdad. Si cae, las lecturas degradan a PostgreSQL con circuit breaker y límite de concurrencia, sin devolver errores.
3. **Invalidación explícita** por eventos de dominio (borran claves y purgan la CDN por surrogate key); el TTL actúa como red de seguridad. En listados se usa una clave con número de versión del namespace.
4. **Protección contra cache stampede:** request coalescing (*single-flight*), `stale-while-revalidate`, jitter de ±10–20 % en los TTL y precalentamiento de los eventos por abrir.
5. Nunca se cachea en capas compartidas contenido personalizado o sensible.

**Implicancias:**

- Positivas: reducción drástica de latencia y de carga sobre la base primaria; degradación controlada ante la caída de Redis.
- Negativas / riesgos: inconsistencia acotada por los TTL (el rango de 10–30 s de la v1 era excesivo para el mapa de asientos); más piezas operativas; posibles invalidaciones perdidas (mitigadas por el TTL).

**Criterio de verificación:** (1) con caché caliente, el p95 del detalle de evento es < 200 ms con un hit ratio ≥ 90 % (supuesto) en el stress test; (2) tras `event.updated`, el cambio es visible en ≤ 5 s; (3) con Redis detenido, el catálogo responde desde PostgreSQL sin errores 5xx; (4) 1.000 requests simultáneos sobre una clave expirada generan una sola consulta a la base; (5) los endpoints de compra devuelven `Cache-Control: no-store`.

**Nota (06-catalog-ticketing-relay):** el evento `event.updated` de esta tabla se materializa como `catalog.event.updated.v1` (ADR 014): Catalog lo emite cuando cambian `title`, `description`, `category` o `participants` de un evento `PUBLISHED`, con `changed_fields[]`. `catalog.event.published.v1` y `catalog.event.cancelled.v1` completan la invalidación del detalle.

**Rev. 3 (`07-cache-multicapa`): cómo se implementa.** Detalle y alternativas en [`design.md` del change](../../openspec/changes/07-cache-multicapa/design.md):

- **La caché vive en el servicio dueño del dato** (Catalog y Ticketing), con lógica look-aside en la capa de aplicación detrás de un puerto y un adaptador Redis; no en el Gateway, que no sabe qué respuestas dependen de la identidad (D1). Solo se guarda lo que no depende de quién pregunta: el detalle de un evento `PUBLISHED`, los listados públicos, la grilla de asientos de una sección publicada y la disponibilidad (D3).
- **Una única instancia `redis-cache`** (`maxmemory`, `allkeys-lru`, sin persistencia), distinta del Redis de sesiones y estado, compartida por Catalog y Ticketing con prefijos de clave por servicio (D2). `CACHE_ENABLED=false` vuelve a leer siempre de PostgreSQL.
- **Invalidación reactiva** por los eventos de Catalog (ADR 014): el detalle se borra con `published`, `updated`, `cancelled` y `capacity_changed`; los listados usan una versión de namespace en la clave; la grilla de asientos solo se invalida con `cancelled`. Una lectura que empezó antes de la invalidación no repone un valor viejo gracias a un contador de generación con escritura condicional (D5). Ticketing invalida la disponibilidad al aplicar la proyección, después del commit (D7). El TTL sigue siendo la red de seguridad.
- **Degradación**: plazo corto por operación, circuit breaker y límite de concurrencia de las lecturas directas; con Redis caído se responde desde PostgreSQL sin 5xx (D8). El single-flight es por instancia: con N instancias puede haber hasta N cargas simultáneas por clave.
- **El camino de compra no tiene puerto de caché** y responde `Cache-Control: no-store` (regla 1 de este ADR).
- **Observabilidad**: cabecera `X-Cache` (`HIT`, `MISS`, `STALE`, `BYPASS`) y métricas Prometheus (ADR 013).

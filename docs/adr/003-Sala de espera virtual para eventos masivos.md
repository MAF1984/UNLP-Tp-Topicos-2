## ADR 003: Sala de espera virtual para eventos masivos

**Estado:** Aceptado (rev. 3) · **Fecha:** 15/11/2026 · **Etapa:** III (la API de compra de la Etapa I ya acepta un admission token opcional)

**Drivers:** el enunciado pide encolar solicitudes, notificar la posición, procesar en orden, aplicar backpressure y notificar en tiempo real; hay que proteger a Ticketing y a PostgreSQL de los picos de apertura de ventas.

**Contexto:** la apertura de un evento masivo genera una demanda muy superior a la capacidad sostenida de Ticketing y su base de datos (ver ADR 012). Procesar cada solicitud en el momento provoca fallas en cascada.

**Alternativas consideradas:**

- *Rate limiting duro con error 503*: descartado como mecanismo principal por la experiencia de usuario. Se mantiene como defensa complementaria en el borde (por IP y usuario) contra abuso.
- *Autoscaling reactivo*: insuficiente por sí solo; la base de datos no escala en segundos. Se usa como complemento en servicios stateless.
- *Message broker como cola de espera*: descartado. Un broker procesa trabajo asíncrono, pero no entrega la posición en la fila, no controla la admisión y no permite expulsar usuarios abandonados. El broker se usa para eventos y sagas (ADR 009).

**Decisión:** un servicio aislado, **Waiting Room**, desplegado separado de los nodos de frontend.

1. **Una cola por evento** (bulkhead), activada por el flag `requires_queue` del evento (decisión del administrador o umbral de capacidad configurable). Un evento masivo no degrada a los demás.
2. **Posición:** ZSET por evento en una instancia Redis dedicada (ADR 004). El usuario recibe un `queue_token` firmado (evento, usuario, id de cola, exp).
3. **Equidad y anti-bots:** quienes llegan antes de la hora de apertura se ordenan aleatoriamente al abrir; luego rige FIFO. Un usuario autenticado tiene una sola posición por evento. Rate limiting por IP y usuario, y CAPTCHA opcional al ingresar.
4. **Admission controller:** cada segundo admite hasta N usuarios, con N = mínimo entre un tope configurado y una capacidad dinámica derivada de señales de salud (p95 de Ticketing, ocupación del pool de conexiones, consumer lag). Además limita la cantidad de compradores simultáneos en checkout (K tokens activos); el slot se libera al completar, cancelar o expirar la compra. Es backpressure adaptativo.
5. **Admission token** firmado (evento, usuario, expiración de 10 min (supuesto)), obligatorio en los endpoints de compra de los eventos con cola. Ticketing lo valida localmente (firma y exp) sin llamar al Waiting Room, así que no hay acoplamiento síncrono. Sin token válido: 403 `ADMISSION_REQUIRED`.
6. **Heartbeat:** el cliente confirma presencia cada 20 s (supuesto), implícito en la conexión SSE. Sin señal durante 60 s se libera la posición, para que la cola no se trabe con usuarios abandonados.
7. **Notificaciones:** SSE (más simple que WebSockets y suficiente para tráfico unidireccional), servido por el propio Waiting Room y no por los nodos de frontend. La posición se emite agrupada cada 3–5 s, no por cada cambio, para evitar un fan-out O(n) por tick. Fallback: polling con jitter. Una reconexión retoma la posición con el `queue_token`.
8. **Fallas:** si Redis del Waiting Room cae, los eventos con cola pausan la venta (*fail closed*); los demás no se ven afectados. No hay riesgo de doble venta, porque la corrección vive en PostgreSQL (ADR 002).
9. **Objetivo medible:** se reemplaza “100 % de uptime” (no verificable) por un SLO. Durante una apertura, Ticketing mantiene p95 < 400 ms en la creación de holds y errores 5xx < 1 %, y la sala de espera acepta ≥ 99,9 % de los ingresos válidos (supuestos, ver ADR 012).

**Implicancias:**

- Positivas: Ticketing y PostgreSQL operan siempre dentro de sus límites; la experiencia de espera es predecible y justa.
- Negativas / riesgos: un servicio y una instancia Redis más; las conexiones SSE abiertas consumen memoria y deben dimensionarse; los bots no se eliminan por completo; los tokens firmados exigen gestión de claves y tolerancia al desfase de relojes.

**Criterio de verificación:** (1) con 10.000 usuarios virtuales en una apertura simulada, las admisiones hacia Ticketing no superan la tasa configurada y el pool de PostgreSQL no se satura; (2) un usuario sin heartbeat durante 60 s libera su posición; (3) una compra sin admission token válido devuelve 403 `ADMISSION_REQUIRED`; (4) mientras un evento masivo está en cola, la latencia de otro evento no se degrada; (5) una reconexión recupera la posición original.

### Revisión 3 (change `12-virtual-waiting-room`, Etapa III)

La implementación mantiene el núcleo de la decisión (servicio Waiting Room aislado, una cola FIFO por evento en una Redis dedicada, admission controller con tasa y tope de compradores, token de admisión firmado validado localmente por Ticketing, *fail closed*) y **corrige una premisa y recorta el alcance**. Cada punto se justifica a continuación.

**Corrección de la premisa.** La rev. 2 decía que "la API de compra de la Etapa I ya acepta un admission token opcional". Verificado en el código y en `docs/api/ticketing.openapi.yaml`, **no existía**: Ticketing solo validaba el JWT del usuario. El change 12 construye las dos mitades (emisión en el Waiting Room y validación en Ticketing) y agrega el flag `requires_queue` a Catalog (nota en el ADR 014).

**Qué se implementa.**

- Servicio `waiting-room` con `redis-queue` propia (`noeviction`, AOF `everysec`): una instancia distinta de `redis` (sesiones) y de `redis-cache` (con `allkeys-lru` expulsaría posiciones que no se pueden recomputar).
- Cola por evento (ZSET) ordenada por un contador, una sola posición por usuario autenticado; la posición se liga al `sub` del JWT.
- Controlador de admisión cada segundo: hasta N admisiones por segundo (`WR_ADMIT_PER_SECOND`) sin superar K compradores activos (`WR_MAX_ACTIVE`); solo admite a quien sigue presente (60 s).
- Token ES256 de 10 min con clave propia del Waiting Room y JWKS (`aud = ticketera-admission`, ligado a `sub` y al evento), validado por Ticketing con claves cacheadas.
- Cupos liberados al vencer el token y con `ticketing.order.paid.v1` / `ticketing.order.failed.v1`.

**Qué se difiere, y por qué.**

| Punto del ADR | Estado en el change 12 | Motivo |
|---|---|---|
| Notificación por **SSE** con posición agrupada cada 3 a 5 s | Se usa **polling** con espera sugerida creciente (`poll_after_ms`), *jitter* y un límite de una consulta por segundo por usuario. El ADR ya prevé el polling con *jitter* como *fallback*. | El proxy del Gateway lee la respuesta completa (no hace *streaming*): SSE exige cambiar el Gateway, y el cliente web que lo consumiría es del change 13. El polling cumple el requisito de informar la posición sin ese cambio. |
| **CAPTCHA** al ingresar | Fuera de alcance. | Exige un proveedor externo y UI (change 13); en el entorno del TP no hay a quién validar. Queda la barrera de la autenticación y una sola posición por usuario. |
| **Límite por IP** (y por usuario) en el borde | Solo el límite por usuario en la consulta de posición. | El Gateway no tiene *rate limiting* y agregarlo es un cambio transversal que afecta a todas las rutas; se plantea en un change propio. |
| **Orden aleatorio** de quienes llegan antes de la apertura | Rige FIFO desde el primer ingreso. | El modelo no tiene una hora de apertura de ventas distinta de la publicación del evento; sin ese dato no hay "antes de la apertura". |
| **Capacidad dinámica** del admission controller (p95 de Ticketing, pool de conexiones, *consumer lag*) | N y K fijos por configuración, detrás de un puerto `CapacityPolicy`. | Las señales de salud no están expuestas hoy entre servicios; el puerto permite incorporarlas sin tocar el controlador. |
| **`queue_token`** firmado de la cola | No se emite: la posición se identifica por el `sub` del JWT. | Una reconexión desde otro dispositivo recupera la posición sin un segundo token que gestionar y rotar. |
| Token exigido en **todos los endpoints de compra** | Solo en `POST /holds`. | La orden solo se crea sobre un hold propio y existente, así que ya está detrás de la admisión; exigirlo también allí rompería compras legítimas, porque el token dura 10 min y el hold hasta 13. |
| Liberar el cupo al **completar, cancelar o expirar la compra** | Se libera al pagar, al fallar la orden y al vencer el token. | Ticketing no publica eventos de hold liberado ni expirado; un comprador que abandona ocupa su cupo hasta que vence el token (10 min). |
| **10.000** usuarios virtuales en el criterio de verificación | Este change verifica con 1.000 usuarios simulados. | La carga de 10.000 es el *stress test* del change 14; aquí se prueba la tasa, el orden y el 403. |

**Cómo se revierte lo diferido.** Cada punto es aditivo: el SSE se agrega como una ruta nueva con un proxy con *streaming*, el límite por IP vive en el Gateway, y la capacidad dinámica reemplaza la `CapacityPolicy` fija. Ninguno cambia el contrato de la cola ni el del token.

**Criterio de verificación (rev. 3).** Se mantienen los puntos (2), (3), (4) y (5) de la rev. 2. El (1) se verifica con 1.000 usuarios simulados: las admisiones no superan N por segundo ni K activos y el pool de PostgreSQL no se satura. Se agrega: con `requires_queue = false` la compra se comporta como antes, y con `redis-queue` detenido el `join` responde 503 `QUEUE_UNAVAILABLE` mientras quien ya tiene token sigue comprando.

**Verificación en vivo (change 12, `scripts/e2e_waiting_room.sh`, y actualización en changes 14 y 15).** Con 1.000 usuarios virtuales entrando a la vez a un evento con cola: los 1.000 fueron admitidos y compraron, en orden de llegada (0 inversiones), a 9,8 admisiones por segundo de media (máx. 10,5/s en una ventana de 10 s, con N = 10) y con 90 compradores activos como máximo (K = 100); un evento sin cola mantuvo un p95 de 237 ms en `POST /holds` durante la apertura (referencia sin carga: 11 ms; objetivo < 400 ms). *Nota (changes `15-gateway-connection-pool` y `14-stress-test-rnf`):* la cifra de 237 ms correspondía al proxy del Gateway antes de incorporar el pool de conexiones HTTP reutilizables (`15`); tras ese fix y la validación completa con k6 (`14`), `POST /holds` bajo carga sostenida en resistencia registró **`p95 = 13,5 ms`** (`p99 = 20,2 ms`, `0 %` 5xx) — ver [`docs/stress-test/README.md`](../stress-test/README.md). Sin token, las 20 compras de control respondieron 403 `ADMISSION_REQUIRED`. Con `redis-queue` detenido, `join` y `position` respondieron 503 `QUEUE_UNAVAILABLE`, quien ya tenía token compró y el evento sin cola siguió vendiendo; al volver, el servicio se recuperó solo. Los 10.000 usuarios del criterio (1) de la rev. 2 quedan soportados en el preajuste `--full` de `scripts/stress.sh`.

**Detalles de implementación que la rev. 3 fija.** El límite de N admisiones por segundo vale entre instancias (una ventana mínima de 900 ms entre ciclos de un mismo evento, dentro del script atómico de Redis); el vencimiento del token y los cupos usan el reloj de cada instancia, con 30 s de tolerancia al validar; y un `403 ADMISSION_REQUIRED` no consume la `Idempotency-Key`, para poder reintentar con la misma clave una vez admitido.


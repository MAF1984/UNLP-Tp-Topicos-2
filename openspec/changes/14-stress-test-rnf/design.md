# Design

## Context

Hoy hay cuatro scripts de carga en `src/backend/e2e/` (`perf_smoke.py`, `cache_perf_smoke.py`, `waiting_room_smoke.py`, `checkout_flow.py`), todos de biblioteca estándar, que corren dentro de la red de Compose, usan ids de evento fijos o los crean por el Gateway y miden de a un endpoint con escalas de 200 solicitudes a 1.000 usuarios. Solo `e2e_checkout.sh` y `e2e_waiting_room.sh` los invocan; `perf_smoke.py` y `cache_perf_smoke.py` no los ejecuta ningún script ni el CI.

Lo que ya existe y condiciona el diseño:
- Prometheus (ADR 013) scrapea gateway, identity, catalog, ticketing, payments, web y recommendation cada 10 s, pero **no** `waiting-room`; no hay exporters de Redis, RabbitMQ, Postgres ni de contenedores. Grafana tiene dos tableros (HTTP/salud y logs/trazas).
- El inventario de Ticketing tiene el índice único parcial `uq_seat_active` sobre `seat_allocation (event_id, seat_id) WHERE status IN ('HELD','SOLD')`, y `zone_inventory (capacity, available)` más `zone_hold (qty, status)` para las zonas generales. Catalog, Ticketing y Payments tienen un `outbox` con `published_at`.
- Database-per-Service: las comprobaciones SQL no pueden cruzar esquemas.
- El Gateway no tiene *rate limiting* (diferido por el ADR 003) y Identity hashea con Argon2, lo que encarece dar de alta miles de usuarios.

Ver `proposal.md` para la motivación. Las decisiones D1 a D11 están confirmadas, salvo el reparto de trabajo (D10), que es tentativo hasta confirmarlo con Mariano.

## Goals / Non-Goals

**Goals:**
- Repetir la prueba con un comando y obtener pasa/falla contra la tabla del ADR 012.
- Medir por el Gateway, de punta a punta, y contrastar con las métricas del lado de los servicios.
- Demostrar 0 dobles ventas y 0 eventos perdidos con SQL, no solo con códigos HTTP.

**Non-Goals:**
- Validar disponibilidad mensual, RPO/RTO, vida del access token ni retención de logs (no se verifican con una prueba local).
- Agregar *rate limiting* al Gateway o capacidad dinámica a la sala de espera.
- Reproducir producción: el entorno local solo permite escalas relativas, que el informe extrapola con cautela.

## Decisions

**D1. Herramienta de carga: k6 en un contenedor del perfil `stress` (decidido).** k6 es un binario liviano (Go), sostiene miles de usuarios virtuales en un portátil, y sus *thresholds* (`p(95)<400`, `rate<0.01`) mapean directo a la tabla de RNFs y fijan el código de salida.
- *Alternativa: Locust.* Reutilizaría los helpers Python existentes y tiene interfaz web, pero consume bastante más memoria y CPU por usuario virtual (Python), lo que limita la escala local, y los umbrales hay que programarlos a mano.
- Consecuencia: las rutinas de alta de usuarios y de creación de eventos se reescriben en JavaScript; se mantienen los scripts Python actuales como pruebas de humo del CI.

**D2. Ubicación y ejecución.** Escenarios en `scripts/stress/` (excluido de Sonar como el resto de `scripts/**`), lanzador `scripts/stress.sh` (con `.bat` espejo, como los demás scripts) y perfil `stress` en `docker-compose.yml` con el servicio de la herramienta. El perfil no se levanta con `docker compose up`. El informe vive en `docs/stress-test/`.

**D3. Escalas.** Dos preajustes: *reducido* (por defecto: 1.000 usuarios, escenarios de 2 minutos, resistencia de 5 minutos) y *completo*, opcional y explícito (10.000 usuarios, resistencia de 30 minutos), más variables `STRESS_USERS` y `STRESS_DURATION`. El resumen siempre imprime la escala real. El informe explica cómo se extrapola desde la escala corrida a la del ADR 012 y qué no se puede concluir de un entorno local.

**D4. Umbrales y dónde se evalúan.** Los umbrales de latencia y errores se evalúan del lado del cliente (por el Gateway), que es lo que ve el usuario; el hit ratio y la cola se leen de las métricas de los servicios. Los 5xx se evalúan por ventana de 5 minutos en la resistencia; el 1 % por ventana es un supuesto razonable a revisar con la primera corrida.

**D5. Preparación de datos.** Un paso de *setup* da de alta los usuarios con registro y login reales (cuyo costo de Argon2 se absorbe antes de medir) y crea por el Gateway un evento con cola, uno sin cola, uno con un asiento numerado y uno con una zona general de capacidad 50, siguiendo el patrón de `waiting_room_smoke.py` y `checkout_flow.py`.

**D6. Integridad por SQL.** `scripts/stress/integrity.sql` se ejecuta con `psql` en el contenedor de Postgres, una consulta por esquema (Ticketing: dobles asignaciones y conservación por zona; Catalog, Ticketing y Payments: outbox sin publicar y lag de publicación), y se prueba con pytest contra Postgres sembrando bases correctas e incorrectas para demostrar que detecta las violaciones.

**D7. Caos.** El lanzador detiene y levanta Redis (`redis-cache`), Payments y RabbitMQ con `docker compose stop/start` en instantes fijos de la corrida, con la carga de compra en segundo plano; después espera el vaciado de los outbox y corre las comprobaciones.

**D8. Observabilidad.** Se agrega el job `waiting-room` a `prometheus.yml`, un tablero provisionado "Stress test RNF". El panel "Gateway: duration_ms vs auth_ms" ya convierte a milisegundos con `* 1000` en ambas series (se había sospechado un `* 100` por un error de lectura); un test lo deja como guarda. No se agregan exporters en este change: la cola, el hit ratio y las latencias ya salen de los servicios y el lag se deriva de los outbox (D11). Sin *remote write* de la herramienta a Prometheus: se evita tocar la configuración de Prometheus y el informe usa las métricas de los servicios más el resumen de la herramienta.

**D10. Reparto y orden de entrega (tentativo, a confirmar con Mariano).** El documento asigna el change a ambos sin dividirlo. Propuesta: Julián hace la base común (observabilidad, integridad SQL, lanzador y datos de prueba) y los escenarios de apertura y de lectura, que son los de sus changes 7 y 12; Mariano, los de contención, caos y resistencia; el informe, la corrida completa y la presentación, entre los dos. Esta primera entrega cubre la base común y los escenarios de Julián; ninguna parte depende de los changes 11 y 13.

**D11. Lag de consumidores.** El ADR 012 pide p95 < 10 s de lag de consumidores y no hay una métrica expuesta. Se deriva del lado del productor como `published_at − created_at` de cada outbox (las tres tablas tienen ambas columnas): mide el retraso hasta la publicación, no el consumo, y el informe lo dice así.

**D9. ADR.** Se actualizan el ADR 012 (a *Aceptado*, con los valores medidos y los supuestos corregidos) y el ADR 003 (la cifra de 237 ms quedó obsoleta tras el fix del pool del Gateway). No se crea un ADR nuevo porque el change valida la arquitectura sin cambiarla.

### Flujo de la apertura masiva

```mermaid
sequenceDiagram
    participant R as Lanzador
    participant K as Herramienta de carga
    participant G as Gateway
    participant W as Waiting Room
    participant T as Ticketing
    participant P as Prometheus/Grafana
    participant DB as Postgres

    R->>K: setup (usuarios y eventos)
    R->>K: apertura (N usuarios)
    K->>G: POST /waiting-room/events/{id}/join (todos a la vez)
    G->>W: join
    loop polling hasta ser admitido
        K->>G: GET /waiting-room/events/{id}/position
        G->>W: position
        W-->>K: posición o admission_token
    end
    K->>G: POST /holds con X-Admission-Token
    G->>T: hold
    T-->>K: 201
    P->>W: scrape de waiting_room_* cada 10 s
    K-->>R: resumen y umbrales
    R->>DB: integrity.sql
    DB-->>R: 0 dobles ventas
```

### Flujo del caos

```mermaid
sequenceDiagram
    participant R as Lanzador
    participant K as Herramienta de carga
    participant S as Servicio (Redis, Payments o RabbitMQ)
    participant G as Gateway
    participant DB as Postgres

    R->>K: carga de compras en segundo plano
    K->>G: holds y órdenes
    R->>S: docker compose stop
    K->>G: solicitudes durante la caída
    G-->>K: degradación esperada (BYPASS, 503 PAYMENTS_UNAVAILABLE o 2xx)
    R->>S: docker compose start
    R->>DB: espera published_at en los outbox
    R->>DB: integrity.sql
    DB-->>R: 0 dobles ventas, 0 eventos perdidos
    R-->>R: pasa o falla
```

## Risks / Trade-offs

- **[10.000 usuarios no caben en el equipo o el alta con Argon2 es demasiado lenta]** → alta previa fuera de la medición, preajuste reducido por defecto y declaración explícita de la escala en el informe.
- **[El generador de carga compite por CPU con el stack en la misma máquina y distorsiona la latencia]** → se midió ese efecto en el change 12 (p95 de 1.950 ms causado por el Gateway, no por la máquina); el informe registra la carga del equipo y compara con la medición de referencia sin carga.
- **[Umbrales del ADR 012 son supuestos]** → es esperable ajustarlos con evidencia; cada ajuste queda justificado en el ADR 012 y no se hace para "hacer pasar" la corrida.
- **[Dos herramientas de carga en el repo (smokes en Python y la nueva)]** → los smokes quedan como chequeos rápidos del CI y la nueva suite como validación completa; se documenta cuándo usar cada una.
- **[Un contenedor más y una dependencia nueva]** → solo en el perfil `stress`, fuera de las imágenes de servicio y de `scripts/test.sh`.

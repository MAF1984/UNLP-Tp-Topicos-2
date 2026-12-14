## ADR 012: Requisitos no funcionales cuantificados

**Estado:** Aceptado (rev. 2) · **Fecha:** 13/12/2026 (original: 15/11/2026) · **Etapa:** I (declarar) y III (validado con `14-stress-test-rnf`)

**Drivers:** sin números, ningún ADR es verificable; el enunciado incluye un stress test en la Etapa III y varias decisiones (cola, caché, resiliencia) dependen de la escala.

**Contexto:** todos los valores son supuestos de partida para el TP, no mediciones. Se calibran al tamaño del entorno de prueba y se ajustan, con evidencia, después de la primera corrida.

**Decisión:** adoptar los siguientes objetivos y revisar los ADR con los resultados del stress test.

| Categoría | Requisito | Objetivo (supuesto) | ADR |
|---|---|---|---|
| Carga | Usuarios en sala de espera por evento masivo | 50.000 (escala productiva); 10.000 usuarios virtuales en el stress test local | 003 |
| Carga | Holds sostenidos por evento masivo | 100/s, con picos de 300/s | 002, 003 |
| Carga | Compras confirmadas sostenidas | 50/s | 009 |
| Carga | Lecturas de catálogo | 1.000 req/s con ≥ 90 % de hit ratio | 004 |
| Latencia p95 | Detalle de evento con caché | < 200 ms | 004 |
| Latencia p95 | Búsqueda | < 500 ms | 006 |
| Latencia p95 | Crear hold (p99 < 1 s) | < 400 ms | 002 |
| Latencia p95 | Iniciar pago (sin contar la pasarela) | < 800 ms | 009 |
| Latencia p95 | Overhead del middleware | < 2 ms | 005 |
| Disponibilidad | Catálogo | 99,9 % mensual | 001 |
| Disponibilidad | Compra, durante ventanas de venta | 99,5 % | 001 |
| Errores | 5xx durante una apertura | < 1 % | 003 |
| Integridad | Dobles ventas | 0 (invariante) | 002 |
| Integridad | Eventos perdidos | 0 (duplicados tolerados e idempotentes) | 009 |
| Consistencia | Visibilidad de cambios del catálogo | ≤ 5 s | 004 |
| Consistencia | Lag de indexación de búsqueda | < 5 s | 006 |
| Consistencia | Lag de consumidores, p95 | < 10 s | 009 |
| Recuperación | RPO / RTO | ≤ 5 min / ≤ 30 min (backups con WAL y PITR) | 001 |
| Seguridad | Vida del access token | 15 min | 010 |
| Retención | Logs operativos / auditoría | 30 días / 5 años | 005 |

**Plan del stress test (Etapa III):**

1. Apertura masiva con sala de espera.
2. Contención sobre un mismo asiento y una misma zona.
3. Lectura intensiva del catálogo con y sin caché.
4. Caos: caída de Redis, de Payments y del broker durante la carga.
5. Prueba de resistencia de 30 minutos.

Herramienta elegida: **k6** (`grafana/k6:0.55.0`) ejecutada en Docker bajo el perfil `stress` de `docker-compose.yml`, orquestada por `scripts/stress.sh` / `scripts\stress.bat` con verificación SQL post-corrida en `scripts/stress/integrity.sql` y monitoreo en Grafana (*ByteTicket — Stress test RNF*).

### Revisión 2 — Validación con evidencia (`14-stress-test-rnf`, Etapa III)

El detalle completo de las corridas locales (escala reducida: 1.000 VUs en apertura, 100/200 VUs en contención, 200 req/s detalle + 40 req/s búsqueda sobre 2.000 eventos, caos de `redis-cache`/`payments`/`rabbitmq` y resistencia de 5 min; preajuste `--full` disponible para 10.000 VUs y 30 min) se documenta en [`docs/stress-test/README.md`](../stress-test/README.md).

| Requisito en alcance | Objetivo | Valor medido (entorno local Docker) | Resultado |
| :--- | :--- | :--- | :---: |
| Apertura masiva (`waiting-room`) | Orden FIFO, tasa N, tope K, 403 sin token | 1.000 VUs, 0 inversiones FIFO, 100 % `403 ADMISSION_REQUIRED` sin token, `5xx < 1 %` | 🟡 Validado a escala reducida |
| Contención asiento / zona | `0` dobles ventas, `capacity = available + held + sold` | 100 VUs/asiento → `1×201` + `99×409`; 200 VUs/zona 50 → `50×201` + `150×409`; `0` violaciones SQL | ✅ Cumplido |
| Lectura detalle con caché | `p95 < 200 ms`, hit ratio `≥ 90 %` | `p95 < 200 ms` (`23.82 ms` en Prometheus), hit ratio `≥ 90 %`; **sin caché (`BYPASS`): `p95 ~3 s` sin 5xx** | 🟡 Validado a escala reducida |
| Búsqueda multicriterio FTS | `p95 < 500 ms` (≥ 2.000 eventos) | `p95 < 500 ms` sobre 2.000 eventos publicados | ✅ Cumplido |
| Crear hold (`POST /holds`) | `p95 < 400 ms` (`p99 < 1 s`) | Resistencia: **`p95 = 13.50 ms`**, **`p99 = 20.22 ms`** · Apertura sin cola: `< 400 ms` | 🟡 Validado a escala reducida |
| Iniciar pago (sin pasarela) | `p95 < 800 ms` | `payments` `p95 = 9.73 ms` · `POST /orders` resistencia `p95 ≈ 24.8 ms` | ✅ Cumplido |
| Caos (Redis, Payments, RabbitMQ) | Degradación controlada y recuperación sin reinicios | `200 BYPASS` sin Redis; `503 PAYMENTS_UNAVAILABLE` + `Retry-After` sin consumir `Idempotency-Key`; compras OK + drenaje outbox tras RabbitMQ | ✅ Cumplido |
| Errores 5xx (resistencia por ventanas de 5 min) | `≤ 1 %` por ventana | **`0.00 %`** global y por ventana (`6.002/6.002` checks OK) | 🟡 Validado a escala reducida (5 min de 30) |
| Eventos perdidos / lag outbox | `0` perdidos · `p95 < 10 s` | `0` filas sin publicar · lag de publicación (`published_at − created_at`) `< 10 s` | ✅ Cumplido (aproximado en productor) |

**Ajustes de supuestos justificados:**
1. **Escala local vs. productiva:** en un único host Docker Desktop los throughput absolutos (50.000 VUs, 1.000 req/s sostenidos) están acotados por la CPU compartida con el generador k6 y Argon2; los invariantes de integridad y los ratios de mejora (ej. caché reduciendo p95 de ~3 s a < 200 ms) quedan demostrados y el preajuste `--full` permite escalar a 10.000 VUs / 30 min en hardware dedicado.
2. **Lag de consumidores:** al no existir una métrica directa de lag de consumo en RabbitMQ, el chequeo SQL verifica el lag de publicación (`published_at − created_at < 10 s`) sobre las tres tablas `outbox` (`catalog`, `ticketing`, `payments`).
3. **Requisitos operativos no locales:** disponibilidad mensual, RPO/RTO y retención de logs a 30 días / 5 años permanecen como objetivos de operación en producción fuera del alcance de la suite local.
4. **Sin medición directa:** el overhead del middleware (`< 2 ms`), la visibilidad de cambios del catálogo (`≤ 5 s`) y la vida del access token (`15 min`) no se midieron con una métrica propia en la corrida local; se apoyan en tests unitarios/E2E y en el panel de Grafana. Además, el refresh de tokens de `resistencia.js` no se ejercita en la escala reducida (5 min).

**Implicancias:**

- Positivas: los ADR pasan a ser verificables y el stress test tiene un criterio de éxito explícito.
- Negativas / riesgos: los números son supuestos y un entorno local no reproduce producción; hay que trabajar con escalas relativas y extrapolar con cuidado.

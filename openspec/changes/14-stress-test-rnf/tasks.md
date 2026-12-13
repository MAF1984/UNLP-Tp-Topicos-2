# Tasks

## 1. Observabilidad para la prueba

- [ ] 1.1 Tests en rojo en `src/backend/tests/` que leen `prometheus.yml` y los tableros provisionados y exigen: el job `waiting-room` apunta a `waiting-room:8004`, existe el tablero "ByteTicket — Stress test RNF" con sus paneles mínimos y el panel "Gateway: duration_ms vs auth_ms" multiplica ambas series por 1000; verificar con `bash scripts/test.sh` que fallan por esa razón.
- [ ] 1.2 Agregar el job `waiting-room` a `docker/observability/prometheus/prometheus.yml`, corregir el `* 100` del panel del Gateway y crear el tablero provisionado; verificar que pasan los tests de 1.1 y que `up{job="waiting-room"}` vale 1 con el stack levantado.

## 2. Verificación de integridad por SQL

- [ ] 2.1 Tests en rojo (`src/backend/tests/`, contra Postgres) que siembran una base correcta y otra con una doble asignación, una zona que no cierra, filas de outbox sin publicar y un lag de publicación de 12 s, y exigen que `scripts/stress/integrity.sql` pase en la primera y falle nombrando evento, asiento, zona, tipo u outbox en las demás; verificar que fallan porque el archivo no existe.
- [ ] 2.2 Escribir `scripts/stress/integrity.sql` con una consulta por esquema (sin JOINs entre esquemas), que imprime la consulta y su resultado; verificar que pasan los tests de 2.1.

## 3. Lanzador y perfil de Compose

- [ ] 3.1 Agregar el servicio de la herramienta de carga bajo el perfil `stress` de `docker-compose.yml` y verificar que `docker compose up -d` sin el perfil no lo inicia y que `docker compose --profile stress config` es válido.
- [ ] 3.2 Escribir `scripts/stress.sh` (y su `.bat`) con los preajustes reducido y completo, `STRESS_USERS` y `STRESS_DURATION`, el resumen con la escala real y el código de salida según umbrales e integridad; verificar con una corrida de un escenario que un umbral estricto produce código distinto de 0 y uno razonable produce 0.
- [ ] 3.3 Escribir el *setup* de datos (usuarios con registro y login reales y los eventos de cada escenario por el Gateway) y verificar que deja un evento con cola, uno sin cola, uno con asiento numerado y uno con zona general de capacidad 50.

## 4. Escenarios de carga

- [ ] 4.1 (Julián) Escenario de apertura masiva (403 sin token, orden y tope de la admisión, p95 y 5xx del evento sin cola); verificar con la escala reducida que pasa y que reproduce los resultados de `e2e_waiting_room.sh`.
- [ ] 4.2 (Mariano, tentativo) Escenario de contención (100 clientes por un asiento, 200 por una zona de capacidad 50); verificar 1 de 201 y 99 de 409 `SEAT_UNAVAILABLE`, 50 de 201 y 150 de 409 `ZONE_SOLD_OUT`, y que las comprobaciones de integridad pasan.
- [ ] 4.3 (Julián) Escenario de lectura intensiva (detalle con caché caliente, búsqueda y caché detenida); verificar p95 menor a 200 ms con hit ratio de al menos 90 %, búsqueda menor a 500 ms y `X-Cache: BYPASS` sin 5xx con `redis-cache` detenido.
- [ ] 4.4 (Mariano, tentativo) Escenario de caos con Redis, Payments y RabbitMQ; verificar 503 `PAYMENTS_UNAVAILABLE` con `Retry-After`, compras normales sin RabbitMQ, recuperación sin reiniciar el resto y outbox vaciado en el plazo.
- [ ] 4.5 (Mariano, tentativo) Escenario de resistencia con ventanas de 5 minutos para los 5xx; verificar con la escala reducida que el resumen informa cada ventana y que una ventana con más del 1 % de 5xx marca "falla".

## 5. Corrida completa, informe y ADR

- [ ] 5.1 Correr la suite completa a la escala acordada (D3), con el tablero de Grafana abierto, y guardar el resumen y las capturas o consultas de cada panel; verificar que el resumen declara la escala real.
- [ ] 5.2 Escribir el informe en `docs/stress-test/` con los resultados contra la tabla del ADR 012, los ajustes de supuestos justificados y las limitaciones del entorno; verificar que cada fila del ADR 012 en alcance figura con su valor medido.
- [ ] 5.3 Actualizar el ADR 012 a *Aceptado* con los valores medidos y la herramienta elegida, corregir la cifra de latencia del ADR 003, y sumar la suite al README y a `AGENTS.md`; verificar que los enlaces del README resuelven y que `bash scripts/test.sh` pasa sin filtrar la salida.

## Workflow follow-up

- Primera entrega: grupos 1 a 3 y las tareas 4.1 y 4.3. Las tareas 4.2, 4.4 y 4.5 (reparto tentativo, a confirmar con Mariano) y el grupo 5 quedan para después; no dependen de los changes 11 y 13.

- Abrir el PR hacia `Development` con `Refs #34` e incluir los números de la corrida completa.
- Tras la aprobación del revisor IA y de Mariano: mergear, cerrar el issue #34 a mano y archivar el change (`openspec-archive-change`) en una rama/PR de docs aparte.

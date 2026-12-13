-- Comprobaciones de integridad de la prueba de estrés (change 14-stress-test-rnf, ADR 012).
--
-- Devuelve UNA fila (check_name, detail) por cada violación; sin filas, la corrida es íntegra.
-- Es una sola sentencia, para ejecutarla igual con `psql -f` (lanzador) que desde un test.
-- Cada bloque `-- check:` lee un solo esquema de servicio: no hay JOINs entre esquemas (Database-per-Service).
--
-- Parámetros opcionales (se fijan antes con `SELECT set_config('stress.<nombre>', '<valor>', false)`):
--   stress.since      desde cuándo cuentan las filas del outbox para el lag (por defecto, desde siempre)
--   stress.max_lag_s  p95 máximo de `published_at - created_at` en segundos (por defecto, 10; ADR 012)
--
-- check: double_sale ticketing
SELECT 'double_sale' AS check_name,
       format('event=%s seat=%s asignaciones_activas=%s', event_id, seat_id, count(*)) AS detail
  FROM ticketing.seat_allocation
 WHERE status IN ('HELD', 'SOLD')
 GROUP BY event_id, seat_id
HAVING count(*) > 1
UNION ALL
-- check: zone_capacity ticketing
SELECT 'zone_capacity',
       format('zone=%s capacity=%s available=%s held=%s sold=%s',
              z.zone_id, z.capacity, z.available, coalesce(h.held, 0), coalesce(h.sold, 0))
  FROM ticketing.zone_inventory z
  LEFT JOIN (SELECT zone_id,
                    sum(qty) FILTER (WHERE status = 'HELD') AS held,
                    sum(qty) FILTER (WHERE status = 'SOLD') AS sold
               FROM ticketing.zone_hold
              GROUP BY zone_id) h USING (zone_id)
 WHERE z.capacity <> z.available + coalesce(h.held, 0) + coalesce(h.sold, 0)
UNION ALL
-- check: outbox_pending ticketing
SELECT 'outbox_pending', format('ticketing type=%s pendientes=%s', type, count(*))
  FROM ticketing.outbox
 WHERE published_at IS NULL
 GROUP BY type
UNION ALL
-- check: outbox_pending payments
SELECT 'outbox_pending', format('payments type=%s pendientes=%s', type, count(*))
  FROM payments.outbox
 WHERE published_at IS NULL
 GROUP BY type
UNION ALL
-- check: outbox_pending catalog
SELECT 'outbox_pending', format('catalog type=%s pendientes=%s', event_type, count(*))
  FROM catalog.outbox
 WHERE published_at IS NULL
 GROUP BY event_type
UNION ALL
-- check: outbox_lag ticketing
SELECT 'outbox_lag', format('ticketing p95=%ss max=%ss', round(p95::numeric, 2), max_s)
  FROM (SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM published_at - created_at)) AS p95,
               coalesce(nullif(current_setting('stress.max_lag_s', true), ''), '10')::numeric AS max_s
          FROM ticketing.outbox
         WHERE published_at IS NOT NULL
           AND created_at >= coalesce(nullif(current_setting('stress.since', true), ''), '1970-01-01')::timestamptz) l
 WHERE p95 > max_s
UNION ALL
-- check: outbox_lag payments
SELECT 'outbox_lag', format('payments p95=%ss max=%ss', round(p95::numeric, 2), max_s)
  FROM (SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM published_at - created_at)) AS p95,
               coalesce(nullif(current_setting('stress.max_lag_s', true), ''), '10')::numeric AS max_s
          FROM payments.outbox
         WHERE published_at IS NOT NULL
           AND created_at >= coalesce(nullif(current_setting('stress.since', true), ''), '1970-01-01')::timestamptz) l
 WHERE p95 > max_s
UNION ALL
-- check: outbox_lag catalog
SELECT 'outbox_lag', format('catalog p95=%ss max=%ss', round(p95::numeric, 2), max_s)
  FROM (SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM published_at - created_at)) AS p95,
               coalesce(nullif(current_setting('stress.max_lag_s', true), ''), '10')::numeric AS max_s
          FROM catalog.outbox
         WHERE published_at IS NOT NULL
           AND created_at >= coalesce(nullif(current_setting('stress.since', true), ''), '1970-01-01')::timestamptz) l
 WHERE p95 > max_s
ORDER BY 1, 2;

// Escenario de lectura intensiva del catálogo (change 14-stress-test-rnf, tarea 4.3; ADR 004, 006 y 012).
//
// Dos fases, que lanza scripts/stress.sh como corridas separadas (la segunda con `redis-cache` detenido):
//   PHASE=warm    caché caliente: p95 del detalle de evento < 200 ms con hit ratio >= 90 % y p95 de búsqueda < 500 ms
//   PHASE=bypass  caché detenida: todo responde 200 con `X-Cache: BYPASS` desde PostgreSQL, sin 5xx
// El hit ratio sale de `cache_requests_total` de Catalog (diferencia entre antes y después de la carga), no del cliente.
import http from 'k6/http';
import { check } from 'k6';
import { SharedArray } from 'k6/data';
import { Trend } from 'k6/metrics';
import { assertFreshState, call } from './common/api.js';

const PHASE = __ENV.PHASE || 'warm';
const BYPASS = PHASE === 'bypass';
const DURATION = BYPASS ? __ENV.STRESS_BYPASS_DURATION || '30s' : __ENV.STRESS_DURATION || '2m';
const READ_RATE = parseInt(__ENV.STRESS_READ_RATE || '200', 10);
const SEARCH_RATE = parseInt(__ENV.STRESS_SEARCH_RATE || '40', 10);
const CATALOG_METRICS = __ENV.CATALOG_METRICS_URL || 'http://catalog:8002/metrics';

const state = new SharedArray('state', () => {
  const s = JSON.parse(open('/results/state.json'));
  return [{ created_at: s.created_at, event_ids: s.catalog.event_ids, size: s.catalog.size }];
});
assertFreshState(state[0].created_at);

const cacheHitRatio = new Trend('cache_hit_ratio_pct');

const QUERIES = ['festival', 'jazz', 'rock', 'teatro', 'concierto', 'folklore', 'tango', 'recital', 'stand up', 'gala'];
const CATEGORIES = ['MUSIC', 'THEATER', 'SPORTS', 'COMEDY'];
const CITIES = ['La Plata', 'Rosario', 'Córdoba', 'Buenos Aires', 'Mendoza'];
const pick = (list) => list[Math.floor(Math.random() * list.length)];

function scenario(rate, exec) {
  return {
    executor: 'constant-arrival-rate',
    rate,
    timeUnit: '1s',
    duration: DURATION,
    preAllocatedVUs: Math.min(100, rate),
    maxVUs: Math.max(100, rate),
    exec,
  };
}

export const options = {
  scenarios: { detail: scenario(READ_RATE, 'detail'), search: scenario(SEARCH_RATE, 'search') },
  thresholds: BYPASS
    ? {
        checks: ['rate==1'], // 200 y X-Cache: BYPASS en cada respuesta
        http_req_failed: ['rate<0.01'],
      }
    : {
        'http_req_duration{kind:detail}': ['p(95)<200'], // detalle de evento con caché (ADR 004 y 012)
        'http_req_duration{kind:search}': ['p(95)<500'], // búsqueda (ADR 006 y 012)
        cache_hit_ratio_pct: ['min>=90'],
        checks: ['rate==1'],
        http_req_failed: ['rate<0.01'],
      },
};

const METRIC = /^cache_requests_total\{[^}]*cache="event_detail"[^}]*outcome="([^"]+)"[^}]*\}\s+([0-9.eE+-]+)$/gm;

function readCounters() {
  const res = http.get(CATALOG_METRICS, { tags: { kind: 'catalog_metrics' } });
  const counters = { hit: 0, miss: 0 };
  if (res.status !== 200) return counters;
  METRIC.lastIndex = 0;
  let match;
  while ((match = METRIC.exec(res.body)) !== null) {
    if (match[1] in counters) counters[match[1]] += parseFloat(match[2]);
  }
  return counters;
}

export function setup() {
  if (BYPASS) return {};
  // Calienta la caché con cada evento de la muestra y toma la medida base: los misses del calentamiento no cuentan.
  state[0].event_ids.forEach((id) => call('GET', `/events/${id}`, null, null, {}, { kind: 'warmup' }));
  return { before: readCounters() };
}

export function teardown(data) {
  if (BYPASS) return;
  const after = readCounters();
  const hits = after.hit - data.before.hit;
  const total = hits + (after.miss - data.before.miss);
  const ratio = total > 0 ? (100 * hits) / total : 0;
  console.log(`hit ratio del detalle de evento: ${ratio.toFixed(2)} % (${hits} hits de ${total} lecturas)`);
  cacheHitRatio.add(ratio);
}

function verify(res, kind) {
  check(res, {
    [`${kind}: HTTP 200`]: (r) => r.status === 200,
    ...(BYPASS ? { [`${kind}: X-Cache BYPASS (sin caché)`]: (r) => r.headers['X-Cache'] === 'BYPASS' } : {}),
  });
}

export function detail() {
  verify(call('GET', `/events/${pick(state[0].event_ids)}`, null, null, {}, { kind: 'detail' }), 'detalle');
}

export function search() {
  const q = encodeURIComponent(pick(QUERIES));
  const filters = Math.random() < 0.5 ? `&city=${encodeURIComponent(pick(CITIES))}` : `&category=${pick(CATEGORIES)}`;
  verify(call('GET', `/events/search?q=${q}${filters}&page_size=20`, null, null, {}, { kind: 'search' }), 'búsqueda');
}

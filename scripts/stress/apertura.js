// Escenario de apertura masiva con sala de espera (change 14-stress-test-rnf, tarea 4.1; ADR 003, 012).
//
// Equivale a `waiting_room_smoke.py storm`, pero con k6 y umbrales que fijan el código de salida:
//   control   20 compras sin token en el evento con cola                       -> 403 ADMISSION_REQUIRED
//   baseline  30 holds secuenciales en el evento sin cola (latencia sin carga) -> solo informativo
//   crowd     STRESS_USERS usuarios entran a la vez a la cola, esperan su posición, compran y pagan
//   free      4 holds/s en el evento sin cola durante la apertura               -> p95 < 400 ms y p99 < 1 s (ADR 012)
//   sampler   lee las métricas del Waiting Room cada 0,5 s                      -> tasa N, tope K de activos
// El orden FIFO lo verifica scripts/stress/fifo_check.py con las líneas `FIFO {...}` que escribe cada usuario.
import http from 'k6/http';
import exec from 'k6/execution';
import { check, sleep } from 'k6';
import { SharedArray } from 'k6/data';
import { Rate, Trend } from 'k6/metrics';
import { assertFreshState, call, errorCode, toMs, uuid } from './common/api.js';

const USERS = parseInt(__ENV.STRESS_USERS || '1000', 10);
const N = parseInt(__ENV.WR_ADMIT_PER_SECOND || '10', 10); // admisiones por segundo
const K = parseInt(__ENV.WR_MAX_ACTIVE || '100', 10); // compradores activos a la vez
const STORM = __ENV.STRESS_STORM_TIMEOUT || '5m';
const WR_METRICS = __ENV.WR_METRICS_URL || 'http://waiting-room:8004/metrics';
// Con tasa N la cola tarda USERS / N segundos en vaciarse; margen para comprar y pagar.
const WINDOW_S = Math.ceil((USERS / N) * 1.15 + 25);

const meta = new SharedArray('meta', () => {
  const s = JSON.parse(open('/results/state.json'));
  return [{ created_at: s.created_at, queued: s.queued, free: s.free, probe: s.probe }];
});
const crowd = new SharedArray('crowd', () => JSON.parse(open('/results/state.json')).crowd);
const controls = new SharedArray('controls', () => JSON.parse(open('/results/state.json')).controls);
assertFreshState(meta[0].created_at);
if (crowd.length < USERS) throw new Error(`la preparación dejó ${crowd.length} usuarios y se piden ${USERS}`);

// 4xx son respuestas esperadas (403 sin token, 429 de la consulta de posición): http_req_failed cuenta solo 5xx y fallas.
http.setResponseCallback(http.expectedStatuses({ min: 200, max: 499 }));

const controlDenied = new Rate('control_denied');
const admitted = new Rate('admitted');
const holdOk = new Rate('hold_ok');
const orderOk = new Rate('order_ok');
const wrActive = new Trend('wr_active');
const wrQueue = new Trend('wr_queue_length');
const wrRate10s = new Trend('wr_admit_rate_10s');
const wrRateMean = new Trend('wr_admit_rate_mean');

export const options = {
  scenarios: {
    control: { executor: 'shared-iterations', vus: 20, iterations: 20, maxDuration: '1m', exec: 'control' },
    baseline: { executor: 'per-vu-iterations', vus: 1, iterations: 30, maxDuration: '1m', exec: 'freeBaseline' },
    crowd: {
      executor: 'shared-iterations',
      vus: USERS,
      iterations: USERS,
      maxDuration: STORM,
      startTime: '10s',
      exec: 'crowdUser',
    },
    free: {
      executor: 'constant-arrival-rate',
      rate: 4,
      timeUnit: '1s',
      duration: `${WINDOW_S}s`,
      preAllocatedVUs: 10,
      maxVUs: 40,
      startTime: '10s',
      exec: 'freeHold',
    },
    sampler: { executor: 'constant-vus', vus: 1, duration: `${WINDOW_S}s`, startTime: '10s', exec: 'sampler' },
  },
  thresholds: {
    'http_req_duration{kind:free_hold}': ['p(95)<400', 'p(99)<1000'], // POST /holds del evento sin cola (ADR 012)
    http_req_failed: ['rate<0.01'], // 5xx menos del 1 %
    control_denied: ['rate==1'], // sin token: 403 ADMISSION_REQUIRED
    admitted: ['rate==1'],
    hold_ok: ['rate==1'],
    order_ok: ['rate==1'],
    wr_active: [`max<=${K}`],
    wr_admit_rate_10s: [`max<=${(N * 1.15).toFixed(2)}`],
    wr_admit_rate_mean: [`max<=${(N * 1.05).toFixed(2)}`],
  },
};

function hold(token, event, admission, tags) {
  const extra = { 'Idempotency-Key': uuid() };
  if (admission) extra['X-Admission-Token'] = admission;
  return call('POST', '/holds', { event_id: event.event_id, zones: [{ section_id: event.zone, quantity: 1 }] }, token, extra, tags);
}

export function control() {
  const res = hold(controls[exec.scenario.iterationInTest], meta[0].queued, null, { kind: 'control' });
  const denied = res.status === 403 && errorCode(res) === 'ADMISSION_REQUIRED';
  controlDenied.add(denied);
  check(res, { 'sin token: 403 ADMISSION_REQUIRED': () => denied });
}

export function freeBaseline() {
  const res = hold(meta[0].probe, meta[0].free, null, { kind: 'free_baseline' });
  check(res, { 'baseline sin cola: 201': (r) => r.status === 201 });
  sleep(0.1);
}

export function freeHold() {
  const res = hold(meta[0].probe, meta[0].free, null, { kind: 'free_hold' });
  check(res, { 'evento sin cola vende sin token: 201': (r) => r.status === 201 });
}

export function crowdUser() {
  const index = exec.scenario.iterationInTest;
  const token = crowd[index];
  const queued = meta[0].queued;
  const deadline = Date.now() + toMs(STORM);

  let res = call('POST', `/waiting-room/events/${queued.event_id}/join`, null, token, {}, { kind: 'join' });
  const joinedAt = Date.now();
  let body = res.status === 200 ? res.json() : {};
  while (res.status === 200 && body.status !== 'ADMITTED' && Date.now() < deadline) {
    sleep(Math.max(0.5, (body.poll_after_ms || 2000) / 1000));
    const poll = call('GET', `/waiting-room/events/${queued.event_id}/position`, null, token, {}, { kind: 'position' });
    if (poll.status === 429) {
      sleep(parseFloat(poll.headers['Retry-After'] || '1'));
      continue;
    }
    if (poll.status !== 200) {
      res = poll;
      break;
    }
    body = poll.json();
  }

  const wasAdmitted = res.status === 200 && body.status === 'ADMITTED';
  admitted.add(wasAdmitted);
  if (!wasAdmitted) return;
  // El orden FIFO se verifica fuera de k6, con estas líneas (ver fifo_check.py).
  console.log('FIFO ' + JSON.stringify({ i: index, joined_ms: joinedAt, cycle: body.expires_at }));

  const held = hold(token, queued, body.admission_token, { kind: 'queued_hold' });
  holdOk.add(held.status === 201);
  if (held.status !== 201) return;
  const order = call('POST', '/orders', { hold_id: held.json('hold_id') }, token, { 'Idempotency-Key': uuid() }, { kind: 'order' });
  orderOk.add([200, 201, 202].includes(order.status));
}

// ---- muestreo de las métricas del Waiting Room (estado del lado del servicio)
function gauge(text, name, event) {
  const match = new RegExp(`^${name}\\{event="${event}"\\}\\s+([0-9.eE+-]+)$`, 'm').exec(text);
  return match ? parseFloat(match[1]) : 0;
}

const samples = []; // [segundos, admitidos acumulados]
let firstUp = null;

export function sampler() {
  const res = http.get(WR_METRICS, { tags: { kind: 'wr_metrics' } });
  if (res.status === 200) {
    const event = meta[0].queued.event_id;
    const now = Date.now() / 1000;
    const total = gauge(res.body, 'waiting_room_admitted_total', event);
    wrActive.add(gauge(res.body, 'waiting_room_active', event));
    wrQueue.add(gauge(res.body, 'waiting_room_queue_length', event));
    samples.push([now, total]);
    if (firstUp === null && total > 0) firstUp = [now, total];
    const start = samples.find(([t]) => now - t <= 10);
    if (start && now - start[0] >= 8) wrRate10s.add((total - start[1]) / (now - start[0]));
    if (firstUp && now - firstUp[0] >= 20) wrRateMean.add((total - firstUp[1]) / (now - firstUp[0]));
  }
  sleep(0.5);
}

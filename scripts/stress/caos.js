// Escenario de caos durante la carga (change 14-stress-test-rnf, tarea 4.4; ADR 004, 009, 012).
//
// scripts/stress.sh detiene y levanta de a uno `redis-cache`, `payments` y `rabbitmq`, ejecutando cada fase:
//   PHASE=redis_down        con redis-cache detenido: lecturas 200 X-Cache: BYPASS sin 5xx y compras 201/202
//   PHASE=redis_recover     con redis-cache levantado: lecturas y compras normales sin reiniciar el resto
//   PHASE=payments_down     con payments detenido: dispara el Circuit Breaker y verifica 503 PAYMENTS_UNAVAILABLE con
//                           Retry-After; guarda {hold_id, idempotency_key, token_idx} en /results/chaos_retry.json
//   PHASE=payments_recover  con payments levantado: espera cierre del breaker, reenvía la misma Idempotency-Key
//                           (demostrando que el 503 no la consumió -> 202) y verifica compras normales 2xx
//   PHASE=rabbitmq_down     con rabbitmq detenido: compras 201/202 siguen normales (eventos quedan en outbox)
//   PHASE=rabbitmq_recover  con rabbitmq levantado: compras 201/202 normales sin reiniciar el resto (integrity.sql
//                           valida luego el vaciado completo del outbox)
import http from 'k6/http';
import exec from 'k6/execution';
import { check, sleep } from 'k6';
import { SharedArray } from 'k6/data';
import { Counter, Rate } from 'k6/metrics';
import { assertFreshState, call, errorCode, uuid } from './common/api.js';

const PHASE = __ENV.PHASE || 'redis_down';
const CHAOS_DURATION = __ENV.STRESS_CHAOS_DURATION || '20s';

const meta = new SharedArray('meta', () => {
  const s = JSON.parse(open('/results/state.json'));
  return [{ created_at: s.created_at, free: s.free, event_ids: s.catalog.event_ids.slice(0, 20) }];
});
const crowd = new SharedArray('crowd', () => JSON.parse(open('/results/state.json')).crowd);
assertFreshState(meta[0].created_at);
if (crowd.length === 0) throw new Error('la preparación no dejó usuarios en crowd');

let savedRetry = null;
if (PHASE === 'payments_recover') {
  try {
    savedRetry = JSON.parse(open('/results/chaos_retry.json'));
  } catch (_) {
    savedRetry = null;
  }
}

// En payments_down los 503 PAYMENTS_UNAVAILABLE son el resultado esperado del Circuit Breaker.
if (PHASE === 'payments_down') {
  http.setResponseCallback(http.expectedStatuses({ min: 200, max: 503 }));
} else {
  http.setResponseCallback(http.expectedStatuses({ min: 200, max: 499 }));
}

const bypassOk = new Rate('chaos_bypass_ok');
const purchaseOk = new Rate('chaos_purchase_ok');
const paymentsUnavailableCount = new Counter('chaos_payments_unavailable');
const retryAfterOk = new Rate('chaos_retry_after_ok');
const idempotencyPreserved = new Rate('chaos_idempotency_preserved');
const recoveryOk = new Rate('chaos_recovery_ok');

function buildOptions() {
  if (PHASE === 'redis_down') {
    return {
      scenarios: {
        reads: { executor: 'constant-vus', vus: 5, duration: CHAOS_DURATION, exec: 'redisDownRead' },
        buys: { executor: 'constant-vus', vus: 2, duration: CHAOS_DURATION, exec: 'normalPurchase' },
      },
      thresholds: {
        chaos_bypass_ok: ['rate==1'],
        chaos_purchase_ok: ['rate==1'],
        http_req_failed: ['rate==0'],
      },
    };
  }
  if (PHASE === 'payments_down') {
    return {
      scenarios: {
        trip_and_check: {
          executor: 'shared-iterations',
          vus: 1,
          iterations: 1,
          maxDuration: '3m',
          exec: 'paymentsDownFlow',
        },
      },
      thresholds: {
        chaos_payments_unavailable: ['count>=1'],
        chaos_retry_after_ok: ['rate==1'],
      },
    };
  }
  if (PHASE === 'payments_recover') {
    return {
      scenarios: {
        recover: {
          executor: 'shared-iterations',
          vus: 1,
          iterations: 1,
          maxDuration: '3m',
          exec: 'paymentsRecoverFlow',
        },
      },
      thresholds: {
        chaos_idempotency_preserved: ['rate==1'],
        chaos_recovery_ok: ['rate==1'],
      },
    };
  }
  if (PHASE === 'rabbitmq_down') {
    return {
      scenarios: {
        buys: { executor: 'constant-vus', vus: 3, duration: CHAOS_DURATION, exec: 'normalPurchase' },
      },
      thresholds: {
        chaos_purchase_ok: ['rate==1'],
        http_req_failed: ['rate==0'],
      },
    };
  }
  // redis_recover / rabbitmq_recover
  return {
    scenarios: {
      buys: { executor: 'constant-vus', vus: 3, duration: '15s', exec: 'recoverCheck' },
    },
    thresholds: {
      chaos_recovery_ok: ['rate==1'],
      http_req_failed: ['rate==0'],
    },
  };
}

export const options = buildOptions();

function createHold(token) {
  const { event_id, zone } = meta[0].free;
  return call(
    'POST',
    '/holds',
    { event_id, zones: [{ section_id: zone, quantity: 1 }] },
    token,
    { 'Idempotency-Key': uuid() },
    { kind: `chaos_${PHASE}_hold` },
  );
}

function createOrder(token, holdId, idemKey) {
  return call(
    'POST',
    '/orders',
    { hold_id: holdId },
    token,
    { 'Idempotency-Key': idemKey || uuid() },
    { kind: `chaos_${PHASE}_order` },
  );
}

export function redisDownRead() {
  const ids = meta[0].event_ids;
  const id = ids[Math.floor(Math.random() * ids.length)];
  const res = call('GET', `/events/${id}`, null, null, {}, { kind: 'chaos_redis_read' });
  const ok = res.status === 200 && res.headers['X-Cache'] === 'BYPASS';
  bypassOk.add(ok);
  check(res, { 'sin redis-cache: 200 X-Cache BYPASS': () => ok });
  sleep(0.2);
}

export function normalPurchase() {
  const token = crowd[(exec.vu.idInTest + exec.vu.iterationInScenario) % crowd.length];
  const held = createHold(token);
  if (held.status !== 201) {
    purchaseOk.add(false);
    sleep(0.5);
    return;
  }
  const order = createOrder(token, held.json('hold_id'));
  const ok = [200, 201, 202].includes(order.status);
  purchaseOk.add(ok);
  check(order, { [`${PHASE}: compra 2xx`]: () => ok });
  sleep(0.5);
}

export function recoverCheck() {
  const token = crowd[(exec.vu.idInTest + exec.vu.iterationInScenario) % crowd.length];
  const ids = meta[0].event_ids;
  const read = call('GET', `/events/${ids[0]}`, null, null, {}, { kind: `chaos_${PHASE}_read` });
  const held = createHold(token);
  const order = held.status === 201 ? createOrder(token, held.json('hold_id')) : { status: 0 };
  const ok = read.status === 200 && held.status === 201 && [200, 201, 202].includes(order.status);
  recoveryOk.add(ok);
  check(order, { [`${PHASE}: recuperación 2xx`]: () => ok });
  sleep(0.5);
}

let capturedRetry = null;

export function paymentsDownFlow() {
  // El Circuit Breaker abre tras >=50 % de fallos con mínimo 10 llamadas (ADR 009). Enviamos hasta 25 órdenes para
  // abrirlo y verificar que las siguientes devuelven 503 PAYMENTS_UNAVAILABLE con Retry-After sin consumir la clave.
  for (let i = 0; i < 25; i++) {
    const tokenIdx = i % crowd.length;
    const token = crowd[tokenIdx];
    const held = createHold(token);
    if (held.status !== 201) continue;
    const holdId = held.json('hold_id');
    const idemKey = uuid();
    const order = createOrder(token, holdId, idemKey);
    if (order.status === 503 && errorCode(order) === 'PAYMENTS_UNAVAILABLE') {
      const retryAfter = parseInt(order.headers['Retry-After'] || '0', 10);
      paymentsUnavailableCount.add(1);
      retryAfterOk.add(retryAfter > 0);
      check(order, {
        'sin payments: 503 PAYMENTS_UNAVAILABLE': () => true,
        'sin payments: Retry-After > 0': () => retryAfter > 0,
      });
      if (!capturedRetry) {
        capturedRetry = { hold_id: holdId, idempotency_key: idemKey, token_idx: tokenIdx, retry_after: retryAfter };
        // Se imprime en consola para que scripts/stress.sh lo extraiga a /results/chaos_retry.json antes de recover.
        console.log('CHAOS_RETRY ' + JSON.stringify(capturedRetry));
      }
      if (i >= 14) break;
    }
  }
}

export function paymentsRecoverFlow() {
  if (!savedRetry || !savedRetry.hold_id) {
    idempotencyPreserved.add(false);
    recoveryOk.add(false);
    return;
  }
  // Espera a que el breaker pase de OPEN (30 s por defecto) a HALF_OPEN -> CLOSED y reenvía la MISMA Idempotency-Key.
  const token = crowd[savedRetry.token_idx % crowd.length];
  const deadline = Date.now() + 55000;
  let reusedOk = false;
  while (Date.now() < deadline) {
    const res = createOrder(token, savedRetry.hold_id, savedRetry.idempotency_key);
    if ([200, 201, 202].includes(res.status)) {
      reusedOk = true;
      break;
    }
    if (res.status === 503 && errorCode(res) === 'PAYMENTS_UNAVAILABLE') {
      const waitS = Math.min(5, Math.max(1, parseInt(res.headers['Retry-After'] || '3', 10)));
      sleep(waitS);
      continue;
    }
    break;
  }
  idempotencyPreserved.add(reusedOk);
  check(reusedOk, { 'Idempotency-Key no consumida tras 503: 202 al recuperar Payments': (ok) => ok });

  // Cierra el breaker (3 éxitos en HALF_OPEN) y verifica compras normales sin reiniciar servicios.
  let normalWins = 0;
  for (let i = 0; i < 5; i++) {
    const t = crowd[(savedRetry.token_idx + i + 1) % crowd.length];
    const h = createHold(t);
    if (h.status !== 201) continue;
    const o = createOrder(t, h.json('hold_id'));
    if ([200, 201, 202].includes(o.status)) normalWins += 1;
    sleep(0.3);
  }
  const recovered = normalWins >= 3;
  recoveryOk.add(recovered);
  check(recovered, { 'recuperación sin reiniciar el resto del stack': (ok) => ok });
}

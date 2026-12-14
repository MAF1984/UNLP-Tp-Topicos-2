// Escenario de resistencia sostenida con ventanas de 5 minutos (change 14-stress-test-rnf, tarea 4.5; ADR 012).
//
// Mantiene carga sostenida de compra (holds + órdenes) y lectura durante STRESS_RESISTANCE (5m reducido, 30m completo).
// - Crea su propio evento de alta capacidad (500.000) y un pool de 20 clientes con refresh_token para soportar corridas
//   de 30 minutos sin que venzan los access tokens de 15 minutos (ADR 010).
// - Evalúa p95 < 400 ms, p99 < 1 s en POST /holds y tasa global de 5xx < 1 %.
// - Emite registros `WIN {"w", "total", "err5xx"}` en la consola para que `scripts/stress/window_check.py` verifique que
//   NINGUNA ventana de 5 minutos supera el 1 % de 5xx.
import http from 'k6/http';
import exec from 'k6/execution';
import { check } from 'k6';
import {
  build,
  call,
  createPublishedEvents,
  mustBe,
  PASSWORD,
  signUpMany,
  uuid,
  waitProjected,
} from './common/api.js';

const DURATION = __ENV.STRESS_RESISTANCE || '5m';
const WINDOW_S = parseInt(__ENV.STRESS_WINDOW_S || '300', 10);
const HOLD_RATE = parseInt(__ENV.STRESS_RESISTANCE_RATE || '10', 10);
const CLIENT_POOL = 20;
const REFRESH_EVERY_MS = 10 * 60 * 1000; // refresca a los 10 min (los access tokens vencen a los 15 min)

http.setResponseCallback(http.expectedStatuses({ min: 200, max: 499 }));

export const options = {
  setupTimeout: '5m',
  scenarios: {
    sustained: {
      executor: 'constant-arrival-rate',
      rate: HOLD_RATE,
      timeUnit: '1s',
      duration: DURATION,
      preAllocatedVUs: Math.max(10, HOLD_RATE * 2),
      maxVUs: Math.max(40, HOLD_RATE * 6),
      exec: 'buyFlow',
    },
  },
  thresholds: {
    'http_req_duration{kind:hold}': ['p(95)<400', 'p(99)<1000'], // POST /holds (ADR 012)
    http_req_failed: ['rate<0.01'], // 5xx global < 1 %
  },
};

export function setup() {
  const owner = signUpMany(1, 'event_owner')[0];
  const tag = uuid().slice(0, 6);
  const [ev] = createPublishedEvents(owner, [
    {
      title: `Stress resistencia ${tag}`,
      sections: [{ name: 'General', section_type: 'GENERAL', price_cents: 50000, capacity: 500000 }],
    },
  ]);
  const missing = waitProjected([ev.event_id], 120);
  if (missing.length > 0) throw new Error(`Ticketing no proyectó el evento de resistencia: ${missing}`);

  // Registra y loguea CLIENT_POOL clientes conservando su refresh_token para corridas de 30 minutos.
  const emails = Array.from({ length: CLIENT_POOL }, () => `stress-soak-${uuid().slice(0, 12)}@example.com`);
  const reg = http.batch(
    emails.map((email) => build('POST', '/auth/register', { email, password: PASSWORD, role: 'client' }, null, {}, { kind: 'setup' })),
  );
  reg.forEach((r, i) => mustBe(r, 201, `register ${emails[i]}`));
  const logins = http.batch(
    emails.map((email) => build('POST', '/auth/login', { email, password: PASSWORD }, null, {}, { kind: 'setup' })),
  );
  const clients = logins.map((r) => {
    const body = mustBe(r, 200, 'login resistencia').json();
    return { access: body.access_token, refresh: body.refresh_token };
  });

  return {
    started_ms: Date.now(),
    event_id: ev.event_id,
    zone: ev.sections[0],
    clients,
  };
}

// Estado local por VU para refresco de token (acotado al propio VU).
const vuAuth = {};

function logWindow(startedMs, total, err5xx) {
  const w = Math.max(0, Math.floor((Date.now() - startedMs) / (WINDOW_S * 1000)));
  console.log('WIN ' + JSON.stringify({ w, total, err5xx }));
}

function getToken(data) {
  const slot = exec.vu.idInTest % data.clients.length;
  if (!vuAuth[slot]) {
    vuAuth[slot] = { access: data.clients[slot].access, refresh: data.clients[slot].refresh, at: data.started_ms };
  }
  const entry = vuAuth[slot];
  if (Date.now() - entry.at >= REFRESH_EVERY_MS) {
    const res = call('POST', '/auth/refresh', { refresh_token: entry.refresh }, null, {}, { kind: 'refresh' });
    if (res.status === 200) {
      const body = res.json();
      entry.access = body.access_token;
      if (body.refresh_token) entry.refresh = body.refresh_token;
      entry.at = Date.now();
    }
  }
  return entry.access;
}

export function buyFlow(data) {
  const token = getToken(data);
  const held = call(
    'POST',
    '/holds',
    { event_id: data.event_id, zones: [{ section_id: data.zone, quantity: 1 }] },
    token,
    { 'Idempotency-Key': uuid() },
    { kind: 'hold' },
  );
  let total = 1;
  let err5xx = held.status >= 500 || held.status === 0 ? 1 : 0;
  check(held, { 'resistencia hold: 201': (r) => r.status === 201 });
  if (held.status === 201) {
    const order = call(
      'POST',
      '/orders',
      { hold_id: held.json('hold_id') },
      token,
      { 'Idempotency-Key': uuid() },
      { kind: 'order' },
    );
    total += 1;
    if (order.status >= 500 || order.status === 0) err5xx += 1;
    check(order, { 'resistencia order: 2xx': (r) => [200, 201, 202].includes(r.status) });
  }
  logWindow(data.started_ms, total, err5xx);
}

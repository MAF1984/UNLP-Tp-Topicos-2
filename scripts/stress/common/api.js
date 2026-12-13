// Utilidades compartidas de la prueba de estrés (change 14-stress-test-rnf): todo va por el Gateway.
import http from 'k6/http';
import { sleep } from 'k6';

export const BASE = __ENV.GATEWAY_URL || 'http://gateway:8000';
export const PASSWORD = 'Stress-Password-123!';
const BATCH = 40; // solicitudes simultáneas por lote en la preparación (Identity hashea con Argon2)

export function uuid() {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
  });
}

export function authHeaders(token, extra) {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = `Bearer ${token}`;
  return Object.assign(headers, extra || {});
}

/** Solicitud en el formato de `http.batch`: [método, url, cuerpo, parámetros]. */
export function build(method, path, body, token, extra, tags) {
  const payload = body === undefined || body === null ? null : JSON.stringify(body);
  return [method, BASE + path, payload, { headers: authHeaders(token, extra), tags: tags || {} }];
}

export function call(method, path, body, token, extra, tags) {
  const [m, url, payload, params] = build(method, path, body, token, extra, tags);
  return http.request(m, url, payload, params);
}

export function errorCode(res) {
  try {
    const json = res.json();
    const error = json.error || json;
    return (error && error.code) || '';
  } catch (_) {
    return '';
  }
}

export function mustBe(res, status, what) {
  if (res.status !== status) throw new Error(`${what}: HTTP ${res.status} ${String(res.body).slice(0, 200)}`);
  return res;
}

export function chunks(list, size) {
  const out = [];
  for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size));
  return out;
}

/** Registra y loguea `count` usuarios reales en Identity; devuelve sus access tokens (JWT ES256). */
export function signUpMany(count, role) {
  const tokens = [];
  const indexes = Array.from({ length: count }, (_, i) => i);
  for (const group of chunks(indexes, BATCH)) {
    const emails = group.map(() => `stress-${role}-${uuid().slice(0, 12)}@example.com`);
    const registered = http.batch(
      emails.map((email) => build('POST', '/auth/register', { email, password: PASSWORD, role }, null, {}, { kind: 'setup' })),
    );
    registered.forEach((res, i) => mustBe(res, 201, `POST /auth/register ${emails[i]}`));
    const logged = http.batch(
      emails.map((email) => build('POST', '/auth/login', { email, password: PASSWORD }, null, {}, { kind: 'setup' })),
    );
    logged.forEach((res) => tokens.push(mustBe(res, 200, 'POST /auth/login').json('access_token')));
  }
  return tokens;
}

function eventBody(spec) {
  const starts = new Date(Date.now() + (spec.days || 30) * 86400000);
  const body = {
    title: spec.title,
    description: spec.description || 'Prueba de estrés',
    category: spec.category || 'MUSIC',
    starts_at: starts.toISOString(),
    ends_at: new Date(starts.getTime() + 3 * 3600000).toISOString(),
    venue: { name: spec.venue || 'Estadio Stress', address: 'Av. 25 y 532', city: spec.city || 'La Plata' },
    requires_queue: !!spec.requiresQueue,
  };
  if (spec.participants) body.participants = spec.participants;
  return body;
}

/**
 * Crea y publica eventos por el Gateway, en lotes. Cada `spec` trae `title`, opciones del evento y `sections`
 * (cuerpos de POST /events/{id}/sections). Devuelve [{event_id, sections: [section_id, ...]}] en el mismo orden.
 */
export function createPublishedEvents(owner, specs) {
  const created = [];
  for (const group of chunks(specs, 25)) {
    const events = http.batch(group.map((spec) => build('POST', '/events', eventBody(spec), owner, {}, { kind: 'setup' })));
    const items = group.map((spec, i) => ({
      event_id: mustBe(events[i], 201, `POST /events ${spec.title}`).json('id'),
      sections: [],
    }));
    const depth = Math.max(...group.map((spec) => spec.sections.length));
    for (let level = 0; level < depth; level++) {
      const withSection = group.map((spec, i) => [spec, i]).filter(([spec]) => spec.sections[level]);
      const sections = http.batch(
        withSection.map(([spec, i]) =>
          build('POST', `/events/${items[i].event_id}/sections`, spec.sections[level], owner, {}, { kind: 'setup' })),
      );
      sections.forEach((res, k) => items[withSection[k][1]].sections.push(mustBe(res, 201, 'POST sección').json('id')));
    }
    const published = http.batch(
      items.map((item) => build('POST', `/events/${item.event_id}/publish`, null, owner, {}, { kind: 'setup' })),
    );
    published.forEach((res) => mustBe(res, 200, 'POST /publish'));
    created.push(...items);
  }
  return created;
}

/** Espera a que Ticketing proyecte los eventos (Catalog -> RabbitMQ -> Ticketing). Devuelve los que faltaron. */
export function waitProjected(eventIds, timeoutS) {
  const deadline = Date.now() + (timeoutS || 120) * 1000;
  let pending = eventIds.slice();
  while (pending.length > 0 && Date.now() < deadline) {
    const still = [];
    for (const group of chunks(pending, 50)) {
      const res = http.batch(group.map((id) => build('GET', `/events/${id}/availability`, null, null, {}, { kind: 'setup' })));
      res.forEach((r, i) => {
        if (!(r.status === 200 && r.json('status') === 'ON_SALE')) still.push(group[i]);
      });
    }
    pending = still;
    if (pending.length > 0) sleep(1);
  }
  return pending;
}

/** Espera a que el Waiting Room proyecte `requires_queue` del evento (join y salida de una sonda). */
export function waitQueueProjected(eventId, probeToken, timeoutS) {
  const deadline = Date.now() + (timeoutS || 90) * 1000;
  while (Date.now() < deadline) {
    const res = call('POST', `/waiting-room/events/${eventId}/join`, null, probeToken, {}, { kind: 'setup' });
    if (res.status === 200) {
      call('DELETE', `/waiting-room/events/${eventId}/position`, null, probeToken, {}, { kind: 'setup' });
      return true;
    }
    sleep(1);
  }
  return false;
}

export function percentile(values, p) {
  if (values.length === 0) return 0;
  const ordered = values.slice().sort((a, b) => a - b);
  return ordered[Math.max(0, Math.ceil(ordered.length * p) - 1)];
}

/** Convierte una duración de k6 ('30s', '5m', '1h') a milisegundos. */
export function toMs(duration) {
  const match = /^(\d+)\s*(s|m|h)$/.exec(String(duration).trim());
  if (!match) throw new Error(`duración inválida: ${duration} (use 30s, 5m o 1h)`);
  return parseInt(match[1], 10) * { s: 1000, m: 60000, h: 3600000 }[match[2]];
}

/** Falla al arrancar si los tokens de la preparación están por vencer (access token de 15 minutos, ADR 010). */
export function assertFreshState(createdAt) {
  const ageMin = (Date.now() - createdAt) / 60000;
  if (ageMin > 12) {
    throw new Error(
      `los tokens de la preparación tienen ${ageMin.toFixed(1)} min y vencen a los 15: volvé a correr scripts/stress.sh`,
    );
  }
}

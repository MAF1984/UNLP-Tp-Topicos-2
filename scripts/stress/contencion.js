// Escenario de contención sobre un mismo asiento y una misma zona (change 14-stress-test-rnf, tarea 4.2; ADR 002, 012).
//
// Dos sub-escenarios sobre los eventos creados por prepare.js:
//   seat_race  100 clientes compiten a la vez por el mismo asiento numerado  -> 1 HTTP 201 y 99 HTTP 409 SEAT_UNAVAILABLE
//   zone_race  200 clientes compiten a la vez por 1 lugar en zona de cap. 50 -> 50 HTTP 201 y 150 HTTP 409 ZONE_SOLD_OUT
// Al terminar, scripts/stress.sh corre integrity.sql verificando 0 dobles asignaciones y capacity = available + held + sold.
import http from 'k6/http';
import exec from 'k6/execution';
import { check } from 'k6';
import { SharedArray } from 'k6/data';
import { Counter } from 'k6/metrics';
import { assertFreshState, call, errorCode, uuid } from './common/api.js';

const SEAT_CLIENTS = 100;
const ZONE_CLIENTS = 200;
const ZONE_CAPACITY = 50;

const meta = new SharedArray('meta', () => {
  const s = JSON.parse(open('/results/state.json'));
  return [{ created_at: s.created_at, numbered: s.numbered, zone50: s.zone50 }];
});
const crowd = new SharedArray('crowd', () => JSON.parse(open('/results/state.json')).crowd);
assertFreshState(meta[0].created_at);
if (crowd.length === 0) throw new Error('la preparación no dejó usuarios en crowd');

// Los 409 son respuestas esperadas de la contención; http_req_failed cuenta solo 5xx y errores de red.
http.setResponseCallback(http.expectedStatuses({ min: 200, max: 499 }));

const seatWon = new Counter('seat_won');
const seatUnavailable = new Counter('seat_unavailable');
const seatOther = new Counter('seat_other');
const zoneWon = new Counter('zone_won');
const zoneSoldOut = new Counter('zone_sold_out');
const zoneOther = new Counter('zone_other');

export const options = {
  scenarios: {
    seat_race: {
      executor: 'shared-iterations',
      vus: SEAT_CLIENTS,
      iterations: SEAT_CLIENTS,
      maxDuration: '2m',
      exec: 'seatRace',
    },
    zone_race: {
      executor: 'shared-iterations',
      vus: ZONE_CLIENTS,
      iterations: ZONE_CLIENTS,
      maxDuration: '2m',
      startTime: '5s',
      exec: 'zoneRace',
    },
  },
  thresholds: {
    http_req_failed: ['rate==0'],
    seat_won: ['count==1'],
    seat_unavailable: [`count==${SEAT_CLIENTS - 1}`],
    seat_other: ['count==0'],
    zone_won: [`count==${ZONE_CAPACITY}`],
    zone_sold_out: [`count==${ZONE_CLIENTS - ZONE_CAPACITY}`],
    zone_other: ['count==0'],
  },
};

export function seatRace() {
  const idx = exec.scenario.iterationInTest;
  const token = crowd[idx % crowd.length];
  const { event_id, seats } = meta[0].numbered;
  const res = call(
    'POST',
    '/holds',
    { event_id, seat_ids: [seats[0]] },
    token,
    { 'Idempotency-Key': uuid() },
    { kind: 'contencion_seat' },
  );
  if (res.status === 201) {
    seatWon.add(1);
    check(res, { 'asiento ganador: 201': () => true });
  } else if (res.status === 409 && errorCode(res) === 'SEAT_UNAVAILABLE') {
    seatUnavailable.add(1);
    check(res, { 'asiento ocupado: 409 SEAT_UNAVAILABLE': () => true });
  } else {
    seatOther.add(1);
    check(res, { 'asiento respuesta inesperada': () => false });
  }
}

export function zoneRace() {
  const idx = exec.scenario.iterationInTest;
  const token = crowd[idx % crowd.length];
  const { event_id, zone } = meta[0].zone50;
  const res = call(
    'POST',
    '/holds',
    { event_id, zones: [{ section_id: zone, quantity: 1 }] },
    token,
    { 'Idempotency-Key': uuid() },
    { kind: 'contencion_zone' },
  );
  if (res.status === 201) {
    zoneWon.add(1);
    check(res, { 'zona lugar concedido: 201': () => true });
  } else if (res.status === 409 && errorCode(res) === 'ZONE_SOLD_OUT') {
    zoneSoldOut.add(1);
    check(res, { 'zona agotada: 409 ZONE_SOLD_OUT': () => true });
  } else {
    zoneOther.add(1);
    check(res, { 'zona respuesta inesperada': () => false });
  }
}

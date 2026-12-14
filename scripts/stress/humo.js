// Escenario de humo: comprueba que el lanzador y el Gateway responden. Sirve para ver que un umbral estricto
// (STRESS_SMOKE_P95_MS) hace fallar la corrida y uno razonable la deja pasar.
import http from 'k6/http';
import { check } from 'k6';
import { BASE } from './common/api.js';

const P95_MS = parseFloat(__ENV.STRESS_SMOKE_P95_MS || '1000');

export const options = {
  vus: 2,
  duration: '5s',
  thresholds: {
    http_req_duration: [`p(95)<${P95_MS}`],
    http_req_failed: ['rate<0.01'],
  },
};

export default function () {
  const res = http.get(`${BASE}/health`);
  check(res, { 'GET /health responde 200': (r) => r.status === 200 });
}

// Preparación de datos de la prueba de estrés (change 14-stress-test-rnf, tarea 3.3).
//
// Da de alta usuarios reales en Identity y crea, por el Gateway, los eventos de los escenarios:
//   queued   evento con cola (requires_queue) y una zona general amplia      -> apertura
//   free     evento sin cola                                                  -> apertura (latencia de referencia)
//   numbered evento con un asiento numerado (fila A, 10 asientos)             -> contención
//   zone50   evento con una zona general de capacidad 50                      -> contención
// más un catálogo de STRESS_CATALOG_SIZE eventos publicados para la lectura y la búsqueda.
// Escribe /results/state.json (lo leen los escenarios). Los access tokens duran 15 minutos (ADR 010).
import encoding from 'k6/encoding';
import { call, createPublishedEvents, signUpMany, uuid, waitProjected, waitQueueProjected } from './common/api.js';

const USERS = parseInt(__ENV.STRESS_USERS || '1000', 10);
const CATALOG_SIZE = parseInt(__ENV.STRESS_CATALOG_SIZE || '2000', 10);

export const options = {
  setupTimeout: '45m',
  scenarios: { prepare: { executor: 'shared-iterations', vus: 1, iterations: 1 } },
};

const KINDS = ['Festival', 'Concierto', 'Recital', 'Obra', 'Show', 'Gala'];
const STYLES = ['Jazz', 'Rock', 'Folklore', 'Tango', 'Clásica', 'Pop', 'Teatro', 'Stand up'];
const CATEGORIES = ['MUSIC', 'THEATER', 'SPORTS', 'COMEDY'];
const CITIES = ['La Plata', 'Rosario', 'Córdoba', 'Buenos Aires', 'Mendoza'];
const ARTISTS = ['Los Rockeros', 'Banda Uno', 'Orquesta Sur', 'Trío Andino', 'La Compañía'];

function catalogSpecs(count) {
  return Array.from({ length: count }, (_, i) => ({
    title: `${KINDS[i % KINDS.length]} de ${STYLES[i % STYLES.length]} ${i}`,
    description: `Evento de catálogo ${i} de la prueba de estrés`,
    category: CATEGORIES[i % CATEGORIES.length],
    city: CITIES[i % CITIES.length],
    days: 10 + (i % 90),
    participants: [{ name: ARTISTS[i % ARTISTS.length], role: 'ARTIST' }],
    sections: [{ name: 'General', section_type: 'GENERAL', price_cents: 20000 + (i % 14) * 10000, capacity: 500 }],
  }));
}

function subject(token) {
  return JSON.parse(encoding.b64decode(token.split('.')[1], 'rawurl', 's')).sub;
}

export function setup() {
  const owner = signUpMany(1, 'event_owner')[0];
  const tag = uuid().slice(0, 6);
  const [queued, free, numbered, zone50] = createPublishedEvents(owner, [
    {
      title: `Stress con cola ${tag}`,
      requiresQueue: true,
      sections: [{ name: 'Campo', section_type: 'GENERAL', price_cents: 80000, capacity: Math.max(5000, USERS + 100) }],
    },
    {
      title: `Stress sin cola ${tag}`,
      sections: [{ name: 'Campo', section_type: 'GENERAL', price_cents: 80000, capacity: 5000 }],
    },
    {
      title: `Stress asiento numerado ${tag}`,
      sections: [{ name: 'Platea', section_type: 'NUMBERED', price_cents: 150000, rows: [{ row_label: 'A', count: 10 }] }],
    },
    {
      title: `Stress zona de 50 ${tag}`,
      sections: [{ name: 'Campo', section_type: 'GENERAL', price_cents: 80000, capacity: 50 }],
    },
  ]);
  const missing = waitProjected([queued, free, numbered, zone50].map((e) => e.event_id), 120);
  if (missing.length > 0) throw new Error(`Ticketing no proyectó los eventos a tiempo: ${missing}`);

  const tokens = signUpMany(USERS + 21, 'client');
  const controls = tokens.slice(0, 20);
  const probe = tokens[20];
  const crowd = tokens.slice(21);
  if (!waitQueueProjected(queued.event_id, probe, 90)) throw new Error('el Waiting Room no proyectó el evento con cola');

  const seatsRes = call('GET', `/events/${numbered.event_id}/sections/${numbered.sections[0]}/seats`);
  const seatItems = seatsRes.status === 200 ? seatsRes.json() : [];
  const seats = (Array.isArray(seatItems) ? seatItems : seatItems.items || []).map((seat) => seat.id);
  if (seats.length === 0) throw new Error(`el evento numerado no tiene asientos (HTTP ${seatsRes.status})`);

  const catalog = createPublishedEvents(owner, catalogSpecs(CATALOG_SIZE));

  return {
    created_at: Date.now(),
    users: USERS,
    owner_id: subject(owner),
    queued: { event_id: queued.event_id, zone: queued.sections[0] },
    free: { event_id: free.event_id, zone: free.sections[0] },
    numbered: { event_id: numbered.event_id, section_id: numbered.sections[0], seats },
    zone50: { event_id: zone50.event_id, zone: zone50.sections[0] },
    probe,
    controls,
    crowd,
    catalog: { size: catalog.length, event_ids: catalog.slice(0, 200).map((item) => item.event_id) },
  };
}

export default function () {}

export function handleSummary(data) {
  const state = data.setup_data;
  return {
    '/results/state.json': JSON.stringify(state),
    stdout:
      `preparación lista: ${state.crowd.length} usuarios, ${state.catalog.size} eventos de catálogo ` +
      `y 4 eventos de escenario (cola, sin cola, asiento numerado, zona de 50)\n`,
  };
}

# ByteTicket

Demo web de la **Etapa I** de la ticketera virtual (Tópicos de Ingeniería de Software II). Es una app Flask 3 + Jinja2 + HTMX que
actúa como BFF: el navegador habla solo con ByteTicket y ByteTicket habla solo con el API Gateway. **No es el frontend final**
(ese llega en la Etapa III, con su propio ADR); sirve para mostrar funcionando lo construido en el core.

Change de OpenSpec: `04-web` (proposal, specs `web-*`, design y tasks en `openspec/changes/`).

## Alcance de la demo (leer primero)

- **Catalog no alimenta a Ticketing.** Catalog guarda `catalog.event.published.v1` en su outbox, pero todavía no hay relay ni
  consumidor hacia Ticketing; el inventario comprable de Ticketing se carga con `seed_catalog.py`.
- Por eso:
  - el **flujo cliente** (retener, confirmar, pagar) funciona sobre **eventos sembrados** en Ticketing. Un evento publicado que
    no fue sembrado se ve en el catálogo, pero al retener la web avisa que "todavía no está habilitada" la venta;
  - el **flujo owner** muestra creación, secciones y publicación **en Catalog, sin compra**.
- Para que un evento nuevo sea comprable hay que sembrarlo (sección [Sembrar un evento](#sembrar-un-evento-para-poder-comprarlo)).
- Roles soportados: **cliente** y **organizador (event_owner)**. El rol admin no está soportado en la web.
- El relay de Catalog a Ticketing está en el backlog de la Etapa II.

## Levantarla

```bash
docker compose up -d
docker compose ps
```

La web queda en <http://localhost:8080> (puerto configurable con `WEB_PORT`). El Gateway queda en <http://localhost:8000>.
Para bajar todo: `docker compose down`. Bitácora de la web (una línea JSON por request): `docker compose logs -f web`.

> **Base vacía (primera vez o tras un reseteo):** Identity y Catalog migran solos al arrancar, pero **Ticketing y Payments no**.
> Hay que migrarlos una vez, o fallan en segundo plano con `relation "orders" does not exist`:
>
> ```bash
> docker compose run --rm ticketing alembic upgrade head
> docker compose run --rm payments alembic upgrade head
> docker compose restart ticketing payments
> ```

## Variables de entorno

Todas tienen un valor por defecto para desarrollo (ver `.env.example`).

| Variable | Por defecto | Para qué sirve |
|---|---|---|
| `WEB_PORT` | `8080` | Puerto de la web en el host |
| `WEB_SECRET_KEY` | `dev-only-change-me` | Clave de firma de la sesión. **La app no arranca sin ella**; cambiarla fuera de desarrollo |
| `WEB_GATEWAY_URL` | `http://gateway:8000` | URL del Gateway vista desde el contenedor `web` (llega como `GATEWAY_URL`) |
| `GATEWAY_TIMEOUT_S` | `10` | Timeout por llamada; mayor que los 5 s del Gateway para recibir su 504 normalizado |
| `SESSION_REDIS_URL` | `redis://redis:6379/1` | Sesiones en el Redis de Compose, **base 1** (la 0 queda libre) |
| `SESSION_KEY_PREFIX` | `byteticket:session:` | Prefijo de las claves de sesión (los tokens van en `byteticket:session:tokens:<sid>`) |
| `SESSION_COOKIE_SECURE` | `false` | Poner `true` solo detrás de HTTPS |

## Guion de la demo

1. **Organizador.** Ir a *Registrarse*, crear una cuenta de tipo *Organizador de eventos* e ingresar.
2. *Nuevo evento*: completar los datos (las fechas se interpretan como **UTC**), por ejemplo un festival de jazz con un participante
   `Banda de Jazz:Músicos`.
3. En la página del evento agregar una sección **numerada** (por ejemplo `Platea`, precio `15000`, filas `A:5` y `B:5`) y una
   zona **general** (por ejemplo `Campo`, precio `5000`, capacidad `100`). El precio se ingresa sin separador de miles (`15000` o
   `15000,50`).
4. *Publicar evento*. La web avisa que el evento quedó publicado pero que **la venta requiere sembrar el inventario** en Ticketing.
   Sin el paso siguiente, un cliente no puede retener entradas.
5. [Sembrar el evento](#sembrar-un-evento-para-poder-comprarlo).
6. **Cliente.** Registrar una cuenta de tipo *Cliente*, abrir el evento, elegir asientos y una cantidad de la zona y *Retener
   entradas*. Aparece la reserva con **cuenta regresiva de 10 minutos**.
7. *Confirmar compra*: la página de la orden consulta el pago cada 2 s ("Pago en proceso") hasta `PAID` y muestra los tickets.
   *Mis tickets* los lista (solo las compras hechas en la sesión actual).
8. Probar el conflicto: abrir otra sesión (otro navegador o ventana privada), iniciar sesión con otro cliente y pedir un asiento ya
   retenido: la web responde "ya no está disponible" y conserva la selección.

### Cuentas de la demo (solo desarrollo local)

Tras un reseteo hay que volver a crearlas desde *Registrarse*. Las que se usaron para armar la demo:

| Rol | Email | Contraseña |
|---|---|---|
| Organizador | `owner@byteticket.demo` | `ByteTicket-Demo-2026` |
| Cliente | `cliente@byteticket.demo` | `ByteTicket-Demo-2026` |

## Sembrar un evento para poder comprarlo

`catalog_to_seed.py` lee el evento **publicado** por el Gateway (rutas públicas, sin credenciales) y escribe en stdout el mensaje
`catalog.event.published.v1` con los mismos ids que Catalog; `seed_catalog.py` (de Ticketing, sin modificar) lo carga. La siembra es
idempotente (sembrar dos veces no duplica filas). El `<event_id>` es el último tramo de la URL del evento.

```bash
# 1) generar el mensaje (stdout: un JSON de una línea; los avisos de Compose van por stderr)
docker compose run --rm -T web python -m scripts.catalog_to_seed <event_id> > seed.json
# 2) sembrar Ticketing
docker compose run --rm -T -v "$PWD/seed.json:/tmp/seed.json:ro" ticketing python -m scripts.seed_catalog /tmp/seed.json
```

O, sin archivo intermedio:

```bash
docker compose run --rm -T web python -m scripts.catalog_to_seed <event_id> \
  | docker compose run --rm -T ticketing sh -c 'cat > /tmp/seed.json && python -m scripts.seed_catalog /tmp/seed.json'
```

Códigos de salida de `catalog_to_seed`: `0` éxito, `1` error (evento inexistente o no publicado, sin secciones, monedas mezcladas,
Gateway inalcanzable) y `2` uso incorrecto. Se retira cuando exista el relay de Catalog a Ticketing.

## Pago simulado: `MOCK_GATEWAY_BEHAVIOR`

La web **no** conoce la pasarela: muestra lo que informa Ticketing. El resultado lo decide el modo del mock de Payments:

| Modo | Lo que se ve en la web |
|---|---|
| `success` (por defecto) | "Pago en proceso" unos instantes y luego `PAID` con los tickets |
| `reject` | `FAILED`: "El pago fue rechazado. Los lugares fueron liberados." |
| `timeout` | "Pago en proceso" hasta que Payments resuelve el estado desconocido (`MOCK_TIMEOUT_RESOLVES_TO` = `succeeded` o `failed`) |
| `late_confirmation` | "Pago en proceso" unos segundos (`MOCK_LATE_DELAY_S`, 2 por defecto) y luego `PAID` |

`EXPIRED` y `FAILED_LATE_PAYMENT` aparecen cuando el hold vence antes de resolverse el pago (por ejemplo, `timeout` o
`late_confirmation` con una demora mayor que el TTL del hold, 10 minutos); la web los muestra con su mensaje propio.

Cambiar de modo (recrea el contenedor de Payments) y volver al modo por defecto:

```bash
MOCK_GATEWAY_BEHAVIOR=reject docker compose up -d payments
docker compose up -d payments
```

## Resetear las bases de desarrollo antes de la demo

Los usuarios, eventos, órdenes y sesiones de los recorridos persisten en los volúmenes de Compose (Postgres, Redis y RabbitMQ).
Para empezar de cero:

```bash
docker compose down -v
docker compose up -d
docker compose run --rm ticketing alembic upgrade head
docker compose run --rm payments alembic upgrade head
docker compose restart ticketing payments
```

`down -v` **borra todo**: cuentas, eventos, órdenes, sesiones y colas. Después hay que volver a registrar las cuentas, crear el evento
y sembrarlo (guion de arriba). Para comprobar que quedó limpio, el listado de eventos (`http://localhost:8080`) debe mostrar solo el
evento de la demo.

## Tests y calidad

```bash
docker compose exec web pytest -q          # tests de la web (Gateway simulado), dentro del contenedor
docker compose exec web ruff check .       # lint
```

Dentro del contenedor se saltea 1 test: el de contrato que compara el mensaje de `catalog_to_seed` con el JSON de ejemplo de
Ticketing, que solo existe en el repo completo (en el CI sí corre).

El CI los corre en el job `Run Tests`, junto con `ruff check .` y `lint-imports` (contrato: `web_app` no importa paquetes del
backend). Los tests no necesitan el stack levantado: el Gateway se sustituye por un fake que implementa `GatewayPort`.

## Qué mirar en el navegador

- La **cuenta regresiva** de la reserva baja cada segundo y, al llegar a `0:00`, oculta los botones y ofrece volver al evento.
- Los estilos de **Pico.css** y el polling de **HTMX** cargan desde la CDN (en las herramientas de desarrollo → *Network* no debe
  haber errores de integridad SRI; sin red la página queda sin estilos y sin seguimiento del pago).
- Ninguna respuesta lleva un JWT ni el refresh token: la cookie `byteticket_session` es opaca y `HttpOnly`.
- Un **cliente** que abre `/owner/events` recibe un 403 propio; sin sesión, la web redirige a `/login`.

## Límites conocidos

- **Sin ocupación en el mapa:** el backend no expone disponibilidad de asientos ni de zonas; el mapa no marca lugares ocupados y
  el conflicto se descubre al retener (409 con un mensaje claro). No hay paginación del mapa: una sección de 5000 asientos
  genera mucho HTML.
- **Un solo worker** (`gunicorn -w 1 --threads 4`): el lock que serializa el refresh del token es un `threading.Lock` en memoria.
- **Redis compartido:** las sesiones usan la base 1 y un prefijo propio del Redis de Compose; el ADR 004 pide instancias
  separadas por uso (se resuelve en E2/E3).
- **"Mis tickets"** y el hold activo viven en la sesión: se pierden al cerrar sesión (no hay endpoint de listado de órdenes).
- **CDN:** Pico.css 2.1.1 y HTMX 2.0.11 se cargan con versión exacta e integridad SRI; hace falta red.
- **`src/frontend` está fuera de SonarCloud** (deuda técnica de E3); sus tests sí corren en el CI.
- Sin token CSRF (`SameSite=Lax`), sin admin, sin edición ni cancelación de eventos, sin devoluciones ni búsqueda.

Backlog completo de huecos del backend y mejoras para E2/E3: tabla "Backlog para E2 / E3" de
`openspec/changes/04-web/design.md` (o su copia en `openspec/changes/archive/` una vez archivado el change).

## Estructura

```
src/frontend/
  web_app/            app Flask: blueprints (auth, events, purchase, owner, health), GatewayPort + cliente httpx,
                      sesión en Redis y almacén de tokens, plantillas Jinja2
  scripts/            catalog_to_seed.py (herramienta de demo)
  tests/              pytest con FakeGateway (no necesitan el stack)
  Dockerfile          gunicorn -w 1 --threads 4
```

# ByteTicket Web v2

Portal web de **ByteTicket** (Tópicos de Ingeniería de Software 2). Es una app Flask 3 + Jinja2 + HTMX que
actúa como BFF: el navegador habla solo con ByteTicket y ByteTicket habla solo con el API Gateway. Integra el flujo
completo para clientes, organizadores y administradores (búsqueda multicriterio FTS, recomendaciones IA, sala de espera
virtual, disponibilidad real de butacas, historial persistente de tickets, devoluciones, panel `/admin`, protección CSRF
y lock distribuido en Redis para múltiples workers).

Historial OpenSpec: `04-web`, `13-web-v2-admin-hardening` (ADR 015) y `16-web-experience-v2` (archivados en `openspec/changes/archive/`).

## Alcance de la demo (leer primero)

- **Publicar en Catalog habilita la venta.** El relay de Catalog publica `catalog.event.published.v1` en RabbitMQ y Ticketing
  proyecta el inventario (secciones, asientos y cupos de zona) en pocos segundos; no hay que sembrar nada a mano.
  Mientras la proyección no llegó, al retener la web avisa que la venta "todavía no está habilitada".
- El flujo **owner** crea el evento, sus secciones y lo publica en Catalog; el flujo **cliente** (retener, confirmar, pagar)
  funciona sobre los eventos ya proyectados en Ticketing.
- **Recomendaciones semánticas (Etapa II — `08-recommendations-service`):** la Home `/` incluye la caja *"¿Qué tenés ganas de hacer?"* (`?q=`), el bloque **"Recomendados para vos"** (con `motivo` cuando `GEMINI_API_KEY` está configurada) y controles de preferencias/opt-out y borrado de historial para clientes autenticados. Si `recommendation` cae o excede timeout, la Home degrada silenciosamente a `200 OK` mostrando el catálogo normal.
- **Carga automática de eventos de demo:** al levantar el stack con `bash scripts/setup.sh` (o `scripts\setup.bat` en Windows) se publican automáticamente **40 eventos variados** vía Gateway (incluyendo 3 con sala de espera virtual). Para levantar el stack sin eventos iniciales, usá `--no-seed`.
- **Hardening y Panel de Administración (Etapa III — `13-web-v2-admin-hardening`, ADR 015):**
  - Protección **CSRF** por sesión en todas las mutaciones HTTP (`POST`, `PUT`, `PATCH`, `DELETE`) con rotación en login/logout y cabeceras de seguridad estándar (`X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Content-Security-Policy: frame-ancestors 'none'`).
  - **Lock distribuido en Redis** (`SET NX EX` + liberación atómica `WATCH/GET/MULTI/DELETE/EXEC`) para la renovación del *access token*, habilitando múltiples workers Gunicorn (`WEB_WORKERS=2` por defecto).
  - Roles soportados: **cliente**, **organizador (`event_owner`)** y **administrador (`admin`)**. El login de `admin` redirige al panel `/admin` (devoluciones enriquecidas con título del evento y correo del solicitante + tabla paginada y buscador de usuarios por correo vía `GET /admin/users`), mientras el registro público sigue restringido a `client` y `event_owner`.
  - Código productivo (`src/frontend/web_app`) incluido en **SonarCloud** con reporte de cobertura en CI (`coverage-frontend.xml`).
- **Experiencia Web v2 (Etapa III — `16-web-experience-v2`):**
  - Hoja de estilos propia (`web_app/static/styles.css`) oscura de alto contraste WCAG AA (inspirada en `ticketya.app`), navbar fija, *hero* de búsqueda multicriterio FTS (`GET /events/search`), grilla responsiva de *cards* con badges y mapa visual de escenario + butacas.
  - **Disponibilidad real en el detalle** (`GET /events/{id}/availability?include=seats`) marcando asientos ocupados como deshabilitados y mostrando cupo disponible real en zonas (con degradación silenciosa).
  - **Mis tickets persistente** (`GET /orders`): sobrevive al cierre e inicio de sesión, sin códigos QR.
  - **Sala de espera virtual** (`/events/<event_id>/waiting-room`) con polling HTMX, `admission_token` resguardado únicamente en sesión de servidor, envío automático en `X-Admission-Token` al retener y opción `requires_queue` al crear eventos como organizador.

## Levantarla

```bash
bash scripts/setup.sh        # Windows: scripts\setup.bat
```

La web queda en <http://localhost:8080> (puerto configurable con `WEB_PORT`). El Gateway queda en <http://localhost:8000>.
Para bajar todo: `docker compose down`. Bitácora de la web (una línea JSON por request): `docker compose logs -f web`.

Las migraciones de todos los servicios se aplican solas al arrancar.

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
| `WEB_WORKERS` | `2` | Cantidad de procesos worker de Gunicorn (habilitado por el lock distribuido en Redis, ADR 015) |
| `REFRESH_LOCK_WAIT_S` | `12.0` | Espera máxima (segundos) para adquirir el lock distribuido de renovación antes de responder HTTP 503 |

## Guion de la demo

1. **Organizador.** Ir a *Registrarse*, crear una cuenta de tipo *Organizador de eventos* e ingresar.
2. *Nuevo evento*: completar los datos (las fechas se interpretan como **UTC**), por ejemplo un festival de jazz con un participante
   `Banda de Jazz:Músicos`.
3. En la página del evento agregar una sección **numerada** (por ejemplo `Platea`, precio `15000`, filas `A:5` y `B:5`) y una
   zona **general** (por ejemplo `Campo`, precio `5000`, capacidad `100`). El precio se ingresa sin separador de miles (`15000` o
   `15000,50`).
4. *Publicar evento*. El inventario se proyecta en Ticketing solo (la web lo avisa y se puede verificar con
   `GET /events/<event_id>/availability`); pasan unos segundos hasta que la venta queda habilitada.
5. **Cliente.** Registrar una cuenta de tipo *Cliente*, abrir el evento, elegir asientos y una cantidad de la zona y *Retener
   entradas*. Aparece la reserva con **cuenta regresiva de 10 minutos**.
7. *Confirmar compra*: la página de la orden consulta el pago cada 2 s ("Pago en proceso") hasta `PAID` y muestra los tickets.
   *Mis tickets* los lista de forma persistente desde `GET /orders` (incluso tras cerrar sesión y volver a ingresar) y permite solicitar devoluciones.
8. Probar el conflicto: abrir otra sesión (otro navegador o ventana privada), iniciar sesión con otro cliente y pedir un asiento ya
   retenido: la web responde "ya no está disponible" y conserva la selección.

### Cuentas disponibles tras el setup

| Rol | Email | Contraseña | Origen |
|---|---|---|---|
| **Admin** (`/admin`) | `admin@ticketera.local` | `AdminSecret123!` | Bootstrap automático de Identity |
| **Organizador** (`/owner/events`) | `demo-owner@byteticket.local` | `DemoOwner123!` | Creada por el seed de 40 eventos |
| **Cliente** | `cliente@byteticket.demo` *(o registro libre)* | `ByteTicket-Demo-2026` | Registrarse en `/register` |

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
bash scripts/reset.sh        # Windows: scripts\reset.bat
bash scripts/setup.sh        # Windows: scripts\setup.bat
```

El reseteo pide confirmación y **borra todo**: cuentas, eventos, órdenes, sesiones y colas. Después hay que volver a registrar las cuentas, crear el evento
y publicarlo (el inventario se proyecta solo en Ticketing). Para comprobar que quedó limpio, el listado de eventos (`http://localhost:8080`) debe mostrar solo el
evento de la demo.

## Tests y calidad

```bash
docker compose exec web pytest -q          # tests de la web (Gateway simulado), dentro del contenedor
docker compose exec web ruff check .       # lint
```

El CI los corre en el job `Run Tests`, junto con `ruff check .` y `lint-imports` (contrato: `web_app` no importa paquetes del
backend). Los tests no necesitan el stack levantado: el Gateway se sustituye por un fake que implementa `GatewayPort`.

## Qué mirar en el navegador

- La **cuenta regresiva** de la reserva baja cada segundo y, al llegar a `0:00`, oculta los botones y ofrece volver al evento.
- Los estilos de **Pico.css** y el polling de **HTMX** cargan desde la CDN (en las herramientas de desarrollo → *Network* no debe
  haber errores de integridad SRI; sin red la página queda sin estilos y sin seguimiento del pago).
- Ninguna respuesta lleva un JWT ni el refresh token: la cookie `byteticket_session` es opaca y `HttpOnly`.
- Un **cliente** que abre `/owner/events` recibe un 403 propio; sin sesión, la web redirige a `/login`.

## Límites conocidos

- **CDN:** Pico.css 2.1.1 y HTMX 2.0.11 se cargan con versión exacta e integridad SRI; hace falta red (los estilos v2 propios se sirven localmente desde `/static/styles.css`).
- **Redis compartido de sesiones:** las sesiones usan la base 1 y un prefijo propio del Redis de Compose (`byteticket:session:`).

## Estructura

```
src/frontend/
  web_app/            app Flask: blueprints (auth, admin, events, purchase, owner, waiting_room, health),
                      CSRF (csrf.py), static/styles.css, GatewayPort + cliente httpx, sesión y lock distribuido
                      en Redis, plantillas Jinja2
  tests/              pytest con FakeGateway y test de integración del lock contra Redis real
  Dockerfile          gunicorn --workers "${WEB_WORKERS:-2}" --threads 4
```

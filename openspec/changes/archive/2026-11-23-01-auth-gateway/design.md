# Design: 01-auth-gateway

## Context

Ver `proposal.md` para motivación y alcance. Punto de partida (change `00-project-bootstrap` archivado): `docker-compose.yml` con PostgreSQL 16 (esquemas `identity`, `catalog`, `ticketing`, `payments`, `reco`), Redis 7, RabbitMQ 3 y un Gateway en `src/backend/gateway/` con `GET /health` y un `RequestLoggingMiddleware` basado en `BaseHTTPMiddleware` que loguea el `path` crudo, con timestamp epoch y sin identidad.

Lineamientos: [ADR 001](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/001-Arquitectura%20base%20de%20microservicios.md), [ADR 005](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/005-Observabilidad,%20bit%C3%A1cora%20de%20solicitudes%20HTTP%20y%20auditor%C3%ADa.md) y [ADR 010](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/010-Autenticaci%C3%B3n%20y%20autorizaci%C3%B3n.md). Los desvíos están listados en `proposal.md` y se formalizan en esos ADR (tarea 7.3).

## Goals / Non-Goals

**Goals:**
- Identity hexagonal en esquema `identity` con credenciales de BD propias y migraciones Alembic.
- JWT ES256 + JWKS con rotación; refresh rotativo atómico; bloqueo progresivo; auditoría append-only.
- Gateway con tabla declarativa de rutas, JWT local, RBAC default-deny, proxy seguro y middleware ASGI de observabilidad.
- Contrato OpenAPI contract-first, tests TDD (unit, integración, E2E), `import-linter`, Bruno, CI/Sonar.

**Non-Goals:**
- MFA (TOTP), lista de revocación por eventos RabbitMQ y tokens servicio-a-servicio (diferidos; el diseño no los bloquea).
- Rate limiting distribuido en Redis (el bloqueo de login usa contador en BD).
- Frontend (`04-web-frontend`) y outbox/eventos de dominio de Identity.

## Decisions

### 1. Paquetes únicos por servicio (corrige colisión de nombres)
Los paquetes se llaman `gateway_app` e `identity_app`, cada uno con su `main.py` interno (`gateway_app.main:app`, `identity_app.main:app`). Ya no existen `app` ni `main` de nivel superior. `pyproject.toml` fija `pythonpath = ["src/backend/gateway", "src/backend/identity", "src/backend/tests"]`. Tests en `src/backend/tests/{gateway,identity,e2e,shared}/`.
- **Alternativa descartada:** ejecutar pytest por servicio por separado; duplica CI y cobertura.

### 2. JWT ES256 con claves por entorno y rotación (ADR 010)
- Algoritmo fijo **ES256 (P-256)**. Header `kid`; claims `sub`, `role`, `iss="ticketera-identity"`, `aud="ticketera-api"`, `iat`, `exp` (15 min), `jti`.
- Clave privada vía `JWT_PRIVATE_KEY_PEM` y `JWT_KEY_ID`. Claves públicas previas vía `JWT_PREVIOUS_PUBLIC_KEYS_PEM` (solapamiento en rotación). Sin clave configurada Identity falla al iniciar, salvo `JWT_DEV_EPHEMERAL_KEY=true` (solo desarrollo; invalida tokens al reiniciar).
- Gateway e Identity verifican con PyJWT: `algorithms=["ES256"]`, `leeway=30`, `iss`, `aud` y exp obligatorios. Se usa **una audiencia única** para tokens de usuario (desvío de ADR 010: sin tokens servicio-a-servicio en este change).
- **Alternativa descartada:** RS256 (claves y firmas más grandes sin beneficio acá).

### 3. Credenciales, bloqueo y refresh
- **Argon2id** (`argon2-cffi`) detrás de `PasswordHasherPort`, ejecutado en threadpool para no bloquear el event loop. En login con usuario inexistente o deshabilitado se verifica un hash dummy para igualar tiempos.
- **Política de contraseña:** 10 a 128 caracteres y distinta del email (criterio por longitud). Email normalizado (trim + minúsculas).
- **Bloqueo progresivo:** `failed_login_count`, `lock_level`, `locked_until` en `users`. 5 fallos activan bloqueo de 1 min, que se duplica por ciclo hasta 15 min; éxito reinicia. Responde 429 con `Retry-After`.
- **Refresh opaco** de 256 bits, guardado como SHA-256, TTL 7 días. Canje atómico:
  `UPDATE refresh_tokens SET revoked_at = now(), replaced_by = :new WHERE token_hash = :h AND revoked_at IS NULL AND expires_at > now() RETURNING ...`
  Si afecta 0 filas: si el token existe y está revocado, es reutilización (se revoca toda la `family_id`); si no, es inválido o expirado. Al canjear se relee `role` e `is_active`.
- **Trade-off aceptado:** el 409 de registro permite enumerar emails; se acepta por usabilidad y queda mitigado por el bloqueo de login.

### 4. Modelo de datos (solo esquema `identity`)
- `users`: `id UUID PK`, `email` (normalizado, índice único), `password_hash`, `role`, `is_active`, `failed_login_count`, `lock_level`, `locked_until`, `created_at`, `updated_at`.
- `refresh_tokens`: `id`, `user_id FK`, `token_hash UNIQUE`, `family_id` (índice), `expires_at`, `revoked_at`, `replaced_by`, `created_at`.
- `audit_log` (append-only): `id`, `actor_id`, `actor_role`, `action`, `resource_id`, `previous_state JSONB`, `new_state JSONB`, `trace_id`, `created_at`.
- **Roles de BD (ADR 001/005):** la migración, ejecutada con `DATABASE_MIGRATION_URL` (owner), hace `CREATE SCHEMA IF NOT EXISTS identity` (el script de init solo corre en volúmenes vacíos) y crea el rol `identity_svc` con CRUD sobre `users` y `refresh_tokens`, **solo INSERT** sobre `audit_log`, y sin acceso a otros esquemas. Identity corre con `DATABASE_URL` de `identity_svc`.

### 5. Estructura hexagonal
```text
src/backend/
├── identity/
│   ├── identity_app/
│   │   ├── domain/           # entities.py, exceptions.py (sin frameworks)
│   │   ├── application/      # ports.py, auth_service.py, admin_service.py, bootstrap.py
│   │   ├── infrastructure/
│   │   │   ├── db/           # models.py (SQLModel, schema="identity"), session.py, repositories.py
│   │   │   ├── security/     # argon2_hasher.py, jwt_issuer.py, jwt_verifier.py
│   │   │   └── api/          # routes/, dependencies.py (require_role), errors.py, schemas.py
│   │   └── main.py           # lifespan: seed de admin; migraciones en el comando del contenedor
│   ├── alembic/
│   ├── Dockerfile  requirements.txt
├── gateway/
│   ├── gateway_app/
│   │   ├── domain/           # models.py, auth_models.py, route_policy.py (RoutePolicy, matching puro)
│   │   ├── application/      # ports.py, health_service.py, rbac_service.py, proxy_service.py
│   │   ├── infrastructure/
│   │   │   ├── adapters/     # infrastructure_checker.py, jwks_verifier.py, identity_proxy.py
│   │   │   ├── api/
│   │   │   │   ├── middleware.py   # ASGI puro: observabilidad + auth/RBAC
│   │   │   │   └── routes/         # health.py, admin_ping.py, proxy.py (genérico)
│   │   │   └── route_table.py      # tabla declarativa; otros changes agregan filas
│   │   └── main.py
├── tests/{gateway,identity,e2e,shared}/    # shared/jwt_factory.py
docs/api/identity.openapi.yaml              # contrato (contract-first)
bruno/01-auth-gateway/
```
`import-linter` impone: `domain` no importa frameworks (`fastapi`, `starlette`, `sqlalchemy`, `sqlmodel`, `httpx`, `jwt`, `argon2`), y `application` no importa `infrastructure`.

### 6. Tabla de rutas y orden del middleware del Gateway
`route_table.py` declara por fila `(método, plantilla, acceso, upstream)`:

| Método | Plantilla | Acceso | Destino |
|---|---|---|---|
| GET | `/health` | público | local |
| POST | `/auth/register`, `/auth/login`, `/auth/refresh` | público | identity |
| GET | `/.well-known/jwks.json` | público | identity |
| GET | `/auth/me` | cualquier rol | identity |
| POST | `/auth/logout` | cualquier rol | identity |
| PATCH | `/admin/users/{id}/role`, `/admin/users/{id}/status` | `admin` | identity |
| GET | `/admin/ping` | `admin` | local |

El middleware es **ASGI puro** (no `BaseHTTPMiddleware`) para garantizar un único registro incluso ante corte del cliente o excepciones. Orden:
1. Inicia `perf_counter`; valida o genera `X-Request-ID`; toma o genera `traceparent`.
2. Resuelve la ruta en la tabla: sin coincidencia 404, método distinto 405 (antes de autenticar).
3. Ruta pública: ignora `Authorization`. Ruta protegida: verifica JWT con `JWKSVerifier` (mide `auth_ms`) y aplica `RBACService`; 401, 403 o 503 `AUTH_UNAVAILABLE`.
4. Despacha al handler local o al proxy (elimina `X-User-*` y hop-by-hop, reenvía `Authorization`, `X-Request-ID`, `traceparent`; timeout 5 s, límite 1 MiB).
5. Al cerrar la respuesta (o ante excepción, o `http.disconnect`) emite **un** registro JSON con la lista blanca de campos; la excepción registra solo su clase.

`JWKSVerifier`: caché 10 min en memoria, refresco ante `kid` desconocido con cooldown de 30 s, y conserva la caché si Identity falla (*stale-if-error*). Con caché fría y Identity caído responde 503 en rutas protegidas.

### 7. Health con Identity informativo
`InfrastructureHealthPort` suma `check_identity` (GET al `/health` de Identity, 2 s). El código HTTP depende solo de PostgreSQL, Redis y RabbitMQ. Si falla Identity, `status` es `degraded` con HTTP 200. El Gateway no declara `depends_on` de Identity.

### 8. Estrategia de pruebas
- **Unit:** casos de uso con fakes de los puertos, rápidos y sin I/O.
- **Integración (`@pytest.mark.integration`):** repositorios, migraciones, concurrencia de refresh y permisos de `audit_log` contra PostgreSQL real. En local se omiten si la BD no responde; en CI `REQUIRE_INTEGRATION=1` las vuelve obligatorias.
- **E2E en proceso:** Gateway con `IdentityProxy` apuntando por `httpx.ASGITransport` a la app de Identity sobre PostgreSQL.
- **Contrato:** test que compara `app.openapi()` con `docs/api/identity.openapi.yaml`.
- `shared/jwt_factory.py` mintea tokens ES256 de prueba (con overrides de `exp`, `aud`, `kid`, `alg`) y lo reutiliza el change `02-catalog-events`.

### 9. Diagramas de secuencia

#### 9.1 Login con bloqueo progresivo
```mermaid
sequenceDiagram
    autonumber
    actor C as Cliente
    participant GW as Gateway (middleware)
    participant ID as Identity
    participant PG as PostgreSQL (identity)

    C->>GW: POST /auth/login {email, password}
    Note over GW: timer, X-Request-ID, traceparent<br/>ruta pública: sin JWT
    GW->>ID: POST /auth/login (+ headers de correlación)
    ID->>PG: SELECT user (email normalizado)
    alt usuario bloqueado (locked_until > now)
        ID-->>GW: 429 ACCOUNT_LOCKED + Retry-After
    else usuario inexistente / deshabilitado / clave incorrecta
        Note over ID: verifica hash dummy o real (mismo costo)
        ID->>PG: UPDATE failed_login_count (+ lock si llega a 5)
        ID-->>GW: 401 INVALID_CREDENTIALS
    else credenciales válidas
        ID->>PG: UPDATE reset contador; INSERT refresh_token (family nueva)
        ID-->>GW: 200 {access_token ES256, refresh_token, expires_in}
    end
    Note over GW: log JSON (sin password ni tokens)
    GW-->>C: respuesta + X-Request-ID + traceparent
```

#### 9.2 Refresh con detección de reutilización
```mermaid
sequenceDiagram
    autonumber
    actor C as Cliente
    participant ID as Identity
    participant PG as PostgreSQL (identity)

    C->>ID: POST /auth/refresh {refresh_token}
    ID->>PG: UPDATE refresh_tokens SET revoked_at=now() WHERE hash AND revoked_at IS NULL AND not expired RETURNING
    alt 1 fila afectada
        ID->>PG: SELECT user (rol e is_active actuales)
        alt usuario activo
            ID->>PG: INSERT nuevo refresh_token (misma family, replaced_by)
            ID-->>C: 200 nuevo par de tokens
        else deshabilitado
            ID-->>C: 401 INVALID_REFRESH_TOKEN
        end
    else 0 filas
        ID->>PG: SELECT token por hash
        alt existe y estaba revocado
            ID->>PG: UPDATE revoca toda la family_id
            ID-->>C: 401 REFRESH_TOKEN_REUSED
        else no existe o expirado
            ID-->>C: 401 INVALID_REFRESH_TOKEN
        end
    end
```

#### 9.3 Ruta protegida: JWT stateless + RBAC + defensa en Identity
```mermaid
sequenceDiagram
    autonumber
    actor C as Admin
    participant GW as Gateway (middleware)
    participant K as JWKSVerifier (caché)
    participant ID as Identity
    participant PG as PostgreSQL (identity)

    C->>GW: PATCH /admin/users/{id}/role (Bearer JWT)
    Note over GW: timer, ids de correlación
    GW->>GW: resolver ruta en tabla (404 / 405 si no existe)
    GW->>K: clave por kid
    opt kid desconocido y cooldown cumplido
        K->>ID: GET /.well-known/jwks.json
        ID-->>K: JWKS
    end
    alt token inválido
        GW-->>C: 401 UNAUTHENTICATED (WWW-Authenticate)
    else JWKS no disponible y caché fría
        GW-->>C: 503 AUTH_UNAVAILABLE
    else rol != admin
        GW-->>C: 403 FORBIDDEN_ROLE
    else rol admin
        GW->>ID: PATCH (Authorization, sin X-User-*, correlación)
        Note over ID: verifica JWT otra vez y exige rol admin
        ID->>PG: BEGIN; UPDATE users; INSERT audit_log; COMMIT
        alt degrada al último admin
            ID-->>GW: 409 LAST_ADMIN_PROTECTED
        else
            ID-->>GW: 200 usuario actualizado
        end
        GW-->>C: respuesta
    end
    Note over GW: un registro JSON con user_id, route, status, duration_ms, auth_ms
```

## Risks / Trade-offs

- **[Riesgo] Refactor de paquetes rompe lo ya archivado** → *Mitigación:* tarea 1.1 mueve código y tests con los 3 tests actuales en verde antes de agregar nada.
- **[Riesgo] Claves JWT mal gestionadas** → *Mitigación:* falla al iniciar sin clave, bandera explícita para clave efímera de desarrollo y rotación documentada con `kid`.
- **[Riesgo] Bloqueo de login usable como DoS contra un email víctima** → *Mitigación:* bloqueo acotado a 15 min y registrado; MFA y rate limiting por IP quedan para un change posterior.
- **[Riesgo] Conflictos de merge con `02-catalog-events`** (`docker-compose.yml`, tabla de rutas, `tests/`) → *Mitigación:* mergear primero la tarea 1.x y 5.x, documentar cómo agregar rutas en `src/backend/gateway/README.md`.
- **[Trade-off] Rol en el JWT puede quedar viejo hasta 15 min** → se acepta; el refresh relee rol y estado, y deshabilitar revoca refresh tokens.
- **[Trade-off] Auditoría append-only solo en Identity** → el middleware compartido y las demás auditorías llegan con sus servicios.

## Migration Plan

1. Refactor de paquetes y base de pruebas (tareas 1.x), verificando que todo siga en verde.
2. Migración Alembic: esquema, tablas, rol `identity_svc` y permisos. El contenedor ejecuta `alembic upgrade head` y luego `uvicorn`.
3. Variables nuevas en `.env.example`: `JWT_*`, `BOOTSTRAP_ADMIN_*`, `DATABASE_URL`, `DATABASE_MIGRATION_URL`, `IDENTITY_SERVICE_URL`, `LOGIN_LOCK_*`.
4. Si un volumen de PostgreSQL local ya existía, la migración es autosuficiente (`CREATE SCHEMA IF NOT EXISTS`); `docker compose down -v` solo es necesario para recrear roles desde cero.
5. Rollback: `alembic downgrade base` elimina tablas y rol; el Gateway vuelve a operar solo con `/health`.

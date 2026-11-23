# Design: 01-auth-gateway

## Context

Ver `proposal.md` para la motivación y alcance. Actualmente el repositorio cuenta con la Iteración Cero (`00-project-bootstrap`) ya archivada: `docker-compose.yml` con PostgreSQL 16 (esquemas `identity`, `catalog`, `ticketing`, `payments`, `reco`), Redis 7, RabbitMQ 3 y un `API Gateway` base en `src/backend/gateway/` que expone `GET /health` y un `RequestLoggingMiddleware` inicial (sin `user_id` ni validación de autenticación).

Este diseño implementa los lineamientos de:
- [ADR 001 - Arquitectura base de microservicios](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/001-Arquitectura%20base%20de%20microservicios.md)
- [ADR 005 - Observabilidad, bitácora de solicitudes HTTP y auditoría](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/005-Observabilidad,%20bit%C3%A1cora%20de%20solicitudes%20HTTP%20y%20auditor%C3%ADa.md)
- [ADR 010 - Autenticación y autorización](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/010-Autenticaci%C3%B3n%20y%20autorizaci%C3%B3n.md)

## Goals / Non-Goals

**Goals:**
- Construir el microservicio `Identity Service` (`src/backend/identity/`) con Arquitectura Hexagonal estricta, aislado en el esquema PostgreSQL `identity` con migraciones Alembic propias.
- Emitir access tokens JWT stateless firmados asimétricamente (RS256/ES256 con `kid` y JWKS público) y refresh tokens opacos rotativos con detección de reutilización.
- Evolucionar el `API Gateway` (`src/backend/gateway/`) para validar JWT localmente contra JWKS cacheado, aplicar RBAC con denegación por defecto y enrutar solicitudes hacia `Identity Service`.
- Evolucionar el middleware de observabilidad del Gateway para incluir `user_id`, `role`, `auth_ms`, `duration_ms` y sanitización verificable por test automático.
- Entregar colección Bruno (`bruno/01-auth-gateway/`) y suite completa de pruebas TDD con `pytest`.

**Non-Goals:**
- No implementa MFA (TOTP) ni lista distribuida de revocación por eventos RabbitMQ (quedan preparados los puertos/esquema para futuras iteraciones sin bloquear Etapa I).
- No implementa el frontend Flask/HTMX (reservado para `04-web-frontend`).
- No implementa rate limiting distribuido avanzado en Redis (se mantiene el diseño stateless del Gateway listo para incorporarlo luego).

## Decisions

### 1. Firma Asimétrica de JWT (RS256/ES256) y Validación Local vía JWKS (ADR 010)
- **Decisión:** `Identity Service` firma access tokens con par de claves asimétricas (ES256 por defecto, configurable vía variables de entorno o generadas en dev para reproducibilidad local) y expone `GET /.well-known/jwks.json`. El `API Gateway` descarga y cachea las claves públicas en memoria (TTL 10 min, con refresco automático ante `kid` desconocido).
- **Claims obligatorios:** `sub` (UUID del usuario), `role` (`admin` | `event_owner` | `client`), `iss`, `aud`, `exp` (15 min), `iat`, `jti`, `kid`.
- **Alternativa descartada:** Introspección síncrona por request hacia Identity o sesiones en memoria del servidor (rompen escalado horizontal y convierten a Identity en cuello de botella durante picos de venta).
- **Alineación de nombres de rol:** Se estandarizan los valores `admin`, `event_owner` y `client` en minúsculas (en línea con HU-01 y el prompt), correspondiéndose 1:1 con `ADMIN`, `EVENT_OWNER` y `CUSTOMER` de ADR 010.

### 2. Hashing de Contraseñas y Refresh Tokens Rotativos
- **Decisión:** Contraseñas hasheadas con **Argon2id** detrás de un puerto `PasswordHasherPort`. Los refresh tokens son cadenas aleatorias criptográficamente seguras (256 bits), almacenadas únicamente por su hash SHA-256 en `identity.refresh_tokens` con `family_id`, `expires_at`, `revoked_at` y `replaced_by`. Si un token ya rotado vuelve a presentarse, se revocan todos los registros de ese `family_id`.
- **Alternativa descartada:** JWT de larga duración sin refresh token (imposibilita revocación).

### 3. Modelo de Datos en Esquema `identity` (Database-per-Service)
Todas las tablas residen exclusivamente en el esquema PostgreSQL `identity`:
- `identity.users`: `id (UUID PK)`, `email (UNIQUE, indexed)`, `password_hash`, `role`, `is_active`, `created_at`, `updated_at`.
- `identity.refresh_tokens`: `id (UUID PK)`, `user_id (FK -> identity.users.id)`, `token_hash (UNIQUE)`, `family_id (UUID, indexed)`, `expires_at`, `revoked_at`, `created_at`.
- `identity.audit_log`: `id (UUID PK)`, `actor_id`, `actor_role`, `action`, `resource_id`, `previous_state (JSONB)`, `new_state (JSONB)`, `trace_id`, `created_at` (append-only, ADR 005).

### 4. Estructura Hexagonal en `Identity Service` y `API Gateway`
```text
src/backend/
├── identity/
│   ├── app/
│   │   ├── domain/                  # Núcleo puro (sin FastAPI ni SQLAlchemy/SQLModel)
│   │   │   ├── entities.py          # User, Role, RefreshToken, AuditEntry
│   │   │   └── exceptions.py        # EmailAlreadyExistsError, InvalidCredentialsError, TokenReuseError
│   │   ├── application/             # Casos de uso y puertos
│   │   │   ├── ports.py             # UserRepositoryPort, RefreshTokenRepositoryPort, PasswordHasherPort, TokenIssuerPort, AuditLogPort
│   │   │   └── auth_service.py      # Register, Login, Refresh, GetMe, UpdateUserRole
│   │   └── infrastructure/          # Adaptadores concretos
│   │       ├── db/
│   │       │   ├── models.py        # Modelos SQLModel apuntando a schema="identity"
│   │       │   ├── session.py       # AsyncSession factory
│   │       │   └── repositories.py  # Implementaciones PostgreSQL
│   │       ├── security/
│   │       │   ├── argon2_hasher.py
│   │       │   └── jwt_issuer.py    # Firma ES256 + exportación JWKS
│   │       └── api/
│   │           ├── routes/
│   │           │   ├── auth.py      # /auth/register, /auth/login, /auth/refresh, /auth/me, /.well-known/jwks.json
│   │           │   └── admin.py     # /admin/users/{id}/role
│   │           └── schemas.py       # DTOs Pydantic v2
│   ├── alembic/                     # Migraciones aisladas para esquema identity
│   ├── main.py
│   ├── Dockerfile
│   └── requirements.txt
├── gateway/
│   ├── app/
│   │   ├── domain/
│   │   │   ├── models.py            # ComponentStatus, HealthReport
│   │   │   └── auth_models.py       # AuthenticatedUser, RoutePolicy (puro)
│   │   ├── application/
│   │   │   ├── ports.py             # InfrastructureHealthPort, TokenVerifierPort, IdentityProxyPort
│   │   │   ├── health_service.py
│   │   │   └── rbac_service.py      # Evaluación de políticas RBAC con denegación por defecto
│   │   └── infrastructure/
│   │       ├── adapters/
│   │       │   ├── infrastructure_checker.py
│   │       │   ├── jwks_verifier.py # Cache JWKS + verificación local PyJWT
│   │       │   └── identity_proxy.py# Cliente httpx hacia Identity Service (timeout 5s)
│   │       └── api/
│   │           ├── middlewares/
│   │           │   └── request_logging.py # Timer -> X-Request-ID -> Auth/RBAC -> JSON Log sanitizado
│   │           └── routes/
│   │               ├── health.py
│   │               └── auth_proxy.py # Proxy /auth/*, /admin/users/* y /.well-known/jwks.json
└── bruno/
    └── 01-auth-gateway/             # Colección Bruno versionada (bruno.json + requests .bru)
```

### 5. Orden de Ejecución del Middleware Transversal en Gateway (ADR 005)
1. Inicia `start_time = time.perf_counter()`.
2. Extrae `X-Request-ID` (o genera UUID v4) y lo guarda en `request.state.request_id`.
3. Evalúa si la ruta es pública o protegida; si recibe `Authorization: Bearer <token>` (o si la ruta exige autenticación), valida el JWT localmente midiendo `auth_ms`, poblando `request.state.user_id` y `request.state.user_role`.
4. Aplica política RBAC: si falta/falla JWT en ruta protegida devuelve `401`; si el rol no está permitido devuelve `403`.
5. Invoca `call_next(request)` para continuar al handler o proxy.
6. En bloque `finally` / cierre de respuesta (cubriendo `2xx`, `401`, `403`, `422`, `500`), calcula `duration_ms`, adjunta `X-Request-ID` y `X-Response-Time-Ms` y escribe una única línea JSON en stdout:
   `{timestamp, request_id, user_id, role, method, path, status_code, duration_ms, auth_ms}` — **nunca** registrando headers sensibles ni bodies.

### 6. Diagramas de Secuencia (Mermaid)

#### 6.1 Flujo de Login y Emisión de JWT
```mermaid
sequenceDiagram
    autonumber
    actor Client as Cliente / Bruno
    participant GW as API Gateway (Middleware)
    participant ID as Identity Service
    participant PG as PostgreSQL (schema: identity)

    Client->>GW: POST /auth/login {email, password}
    Note over GW: Timer start (perf_counter)<br/>X-Request-ID generado/propagado<br/>Ruta pública -> pasa sin JWT
    GW->>ID: POST /auth/login (Header: X-Request-ID)
    ID->>PG: SELECT user FROM identity.users WHERE email = :email
    PG-->>ID: User(id, password_hash, role, is_active)
    Note over ID: Verificar password con Argon2id<br/>Firmar JWT (ES256, exp 15m)<br/>Generar RefreshToken opaco
    ID->>PG: INSERT INTO identity.refresh_tokens (token_hash, family_id)
    PG-->>ID: OK
    ID-->>GW: 200 OK {access_token, refresh_token, expires_in}
    Note over GW: Timer end -> duration_ms<br/>Log JSON (sin password ni token)
    GW-->>Client: 200 OK + Header X-Request-ID
```

#### 6.2 Flujo de Ruta Protegida con Validación Stateless JWT + RBAC
```mermaid
sequenceDiagram
    autonumber
    actor Client as Cliente / Admin
    participant GW as API Gateway (Middleware + RBAC)
    participant JWKS as Cache JWKS (In-Process)
    participant ID as Identity Service
    participant PG as PostgreSQL (schema: identity)

    Client->>GW: PATCH /admin/users/{id}/role (Authorization: Bearer JWT)
    Note over GW: Timer start (perf_counter)<br/>Extraer/Generar X-Request-ID
    GW->>JWKS: Obtener clave pública por kid
    alt Clave no en caché
        JWKS->>ID: GET /.well-known/jwks.json
        ID-->>JWKS: JWKS JSON
    end
    Note over GW: Verificar firma, exp, iss, aud (auth_ms)<br/>Extraer user_id y role
    alt Token ausente o inválido
        Note over GW: Log JSON (user_id=null, status=401)
        GW-->>Client: 401 Unauthorized
    else Rol != admin
        Note over GW: Log JSON (user_id=sub, status=403)
        GW-->>Client: 403 Forbidden (FORBIDDEN_ROLE)
    else Rol == admin
        GW->>ID: PATCH /admin/users/{id}/role (X-Request-ID, Authorization)
        ID->>PG: BEGIN -> UPDATE identity.users + INSERT identity.audit_log -> COMMIT
        PG-->>ID: OK
        ID-->>GW: 200 OK {user actualizado}
        Note over GW: Log JSON (user_id=sub, status=200, duration_ms)
        GW-->>Client: 200 OK + Header X-Request-ID
    end
```

## Risks / Trade-offs

- **[Riesgo] Desincronización de claves JWKS en el arranque de Docker Compose** → *Mitigación:* El Gateway refresca JWKS de forma perezosa (*lazy*) ante el primer request o `kid` desconocido, con reintento acotado y clave configurable por entorno para tests determinísticos.
- **[Riesgo] Filtración accidental de secretos en logs JSON** → *Mitigación:* Lista blanca estricta de campos logueados y test automatizado en `pytest` que inspecciona la salida capturada del logger verificando ausencia de `Bearer`, JWTs y contraseñas.
- **[Trade-off] Dos servicios Python (`gateway` e `identity`) en monorepo** → *Mitigación:* Dependencias y Dockerfiles independientes, manteniendo ejecución unificada de tests en `pytest` vía `pyproject.toml`.

## Migration Plan

1. Crear migración Alembic inicial en `src/backend/identity/alembic/` para crear las tablas `identity.users`, `identity.refresh_tokens` e `identity.audit_log`.
2. Incorporar el servicio `identity` en `docker-compose.yml` (puerto interno `8001`, salud `/health`, dependiente de `postgres`) y variables de entorno en `.env.example` (`JWT_PRIVATE_KEY`, `JWT_ISSUER`, `JWT_AUDIENCE`, `IDENTITY_SERVICE_URL`).
3. Actualizar el Gateway con proxy hacia `identity`, verificación JWKS y middleware unificado.
4. Ejecutar suite completa de tests TDD (`pytest`) y colección Bruno (`bruno/01-auth-gateway/`).

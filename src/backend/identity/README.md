# Identity Service (`identity_app`)

Microservicio responsable del **Bounded Context de Identidad, Autenticación y Administración de Cuentas** de ByteTicket. Es la única autoridad emisora de identidad de la plataforma: gestiona el registro de usuarios, el inicio de sesión seguro, la firma asimétrica de tokens JWT `ES256`, la publicación de claves públicas vía **JWKS** y la gestión administrativa de roles y estados de cuenta.

| Atributo | Valor |
| :--- | :--- |
| **Puerto interno (Docker)** | `8001` *(sin puerto publicado al host; solo accesible desde la red interna)* |
| **Persistencia** | PostgreSQL 16 — esquema aislado `identity` (rol mínimo privilegio `identity_svc`) |
| **Contrato OpenAPI** | [`docs/api/identity.openapi.yaml`](../../../docs/api/identity.openapi.yaml) |
| **ADRs relacionados** | [ADR 001](../../../docs/adr/001-Arquitectura%20base%20de%20microservicios.md) · [ADR 005](../../../docs/adr/005-Observabilidad,%20bitácora%20de%20solicitudes%20HTTP%20y%20auditoría.md) · [ADR 010](../../../docs/adr/010-Autenticación%20y%20autorización.md) · [ADR 013](../../../docs/adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md) |
| **Specs OpenSpec** | [`identity-auth`](../../../openspec/specs/identity-auth/spec.md) |

---

## 1. ¿Qué hace este servicio?

- **Autenticación con criptografía asimétrica (`ES256`):** firma los *access tokens* con clave privada ECDSA P-256 (`JWTKeyManager`) y expone únicamente las claves públicas en `GET /.well-known/jwks.json`. De este modo, **ningún otro microservicio conoce la clave privada** y todos pueden verificar JWTs localmente sin llamar a Identity en cada petición (defensa en profundidad).
- **Rotación de claves sin corte:** soporta `kid` activo (`JWT_KEY_ID`) más claves públicas previas (`JWT_PREVIOUS_PUBLIC_KEYS_PEM`) para rotar certificados sin invalidar sesiones en curso.
- **Rotación segura de *Refresh Tokens* con detección de reuso:** los *refresh tokens* se guardan solo como hash SHA-256 agrupados por `family_id`. Si un token ya rotado vuelve a presentarse (posible robo), el servicio **revoca toda la familia** de tokens de esa sesión.
- **Protección contra fuerza bruta:** contraseñas hasheadas con **Argon2id** (`argon2_hasher.py`) y bloqueo exponencial progresivo por cuenta (`failed_login_count`, `lock_level`, `locked_until`, configurable con `LOGIN_LOCK_*`).
- **Bootstrap idempotente de administrador:** al iniciar, crea automáticamente una cuenta `admin` inicial (`BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD`) si no existe, sin duplicarla en reinicios.
- **Administración de cuentas y auditoría append-only:** permite a un `admin` listar/buscar usuarios (`q`, `role`, `ids`, paginado), cambiar roles (`client`, `event_owner`, `admin`) y habilitar/deshabilitar cuentas, registrando cada cambio en `identity.audit_log` con estado anterior, nuevo estado y `trace_id`.

---

## 2. Arquitectura Interna y Contexto

Identity implementa **Arquitectura Hexagonal estricta** (validada por `import-linter`): el dominio (`entities.py`, `exceptions.py`) no depende de FastAPI ni de SQLAlchemy; la capa de aplicación (`auth_service.py`, `admin_service.py`, `bootstrap.py`) orquesta casos de uso a través de puertos (`ports.py`).

```mermaid
flowchart LR
    GW["API Gateway (:8000)"] -->|"HTTP proxy /auth/* y /admin/users*"| API
    SVCS["Gateway · Catalog · Ticketing<br/>Recommendation · Waiting Room"] -->|"GET /.well-known/jwks.json<br/>cacheado 10 min"| API

    subgraph Identity["Identity Service (:8001)"]
        API["Infrastructure / API<br/>routes/auth.py · routes/admin.py<br/>middlewares/request_logging.py"]
        APP["Application<br/>AuthService · AdminService<br/>Bootstrap"]
        DOM["Domain<br/>User · Role · RefreshToken<br/>Exceptions"]
        SEC["Security Adapters<br/>Argon2Hasher · JWTKeyManager (ES256)"]
        REPO["DB Adapters<br/>SQLModel Repositories"]

        API --> APP
        APP --> DOM
        APP --> SEC
        APP --> REPO
    end

    REPO --> PG[("PostgreSQL 16<br/>esquema: identity<br/>rol: identity_svc")]
    PROM["Prometheus"] -.->|"GET /metrics"| API

    classDef edge fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef app fill:#134e4a,stroke:#2dd4bf,color:#f0fdfa
    classDef dom fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef sec fill:#78350f,stroke:#fbbf24,color:#fffbeb
    classDef adp fill:#1e293b,stroke:#94a3b8,color:#f1f5f9
    classDef db fill:#0c4a6e,stroke:#38bdf8,color:#f0f9ff
    classDef obs fill:#064e3b,stroke:#34d399,color:#ecfdf5

    class GW,SVCS,API edge
    class APP app
    class DOM dom
    class SEC sec
    class REPO adp
    class PG db
    class PROM obs
    style Identity fill:transparent,stroke:#6366f1,stroke-width:2px
```

---

## 3. Flujos Principales de Funcionamiento

### 3.1. Login, emisión de par de tokens y verificación distribuida vía JWKS

```mermaid
sequenceDiagram
    actor U as Cliente / Web BFF
    participant GW as API Gateway
    participant ID as Identity (:8001)
    participant DB as PostgreSQL (identity)
    participant MS as Microservicio (ej. Ticketing)

    rect rgba(59, 130, 246, 0.12)
    U->>GW: POST /auth/login (email, password)
    GW->>ID: Reenvía solicitud + X-Request-ID / traceparent
    ID->>DB: Buscar usuario por email
    ID->>ID: Verificar bloqueo temporal + Argon2id
    ID->>ID: Firmar Access Token (JWT ES256, kid activo)
    ID->>DB: Persistir hash SHA-256 del Refresh Token (family_id)
    ID-->>GW: 200 OK {access_token, refresh_token, expires_in}
    GW-->>U: 200 OK
    end

    rect rgba(16, 185, 129, 0.12)
    Note over MS,ID: Los microservicios verifican localmente sin llamar a Identity por request
    MS->>ID: GET /.well-known/jwks.json (1 vez cada 10 min)
    ID-->>MS: 200 OK {keys: [{kty: EC, kid, crv: P-256, x, y}]}
    U->>GW: Request con Authorization: Bearer <access_token>
    GW->>GW: Verifica firma ES256 con JWKS + RBAC
    GW->>MS: Reenvía Authorization: Bearer <access_token>
    MS->>MS: Re-verifica firma ES256 con su propia caché JWKS
    end
```

### 3.2. Rotación de Refresh Token y detección de robo (reuse detection)

```mermaid
stateDiagram-v2
    [*] --> Activo: Login / Refresh exitoso (family_id = F)
    Activo --> Rotado: POST /auth/refresh válido (crea T2, marca T1.replaced_by = T2)
    Activo --> Revocado: POST /auth/logout o deshabilitación de cuenta
    Rotado --> FamiliaRevocada: Reuso de T1 ya reemplazado (alerta de posible robo)
    FamiliaRevocada --> [*]: Todos los tokens de family_id = F quedan revocados (401)
    Revocado --> [*]: Rechazado con 401

    classDef ok fill:#065f46,stroke:#34d399,color:#ecfdf5
    classDef warn fill:#78350f,stroke:#fbbf24,color:#fffbeb
    classDef err fill:#7f1d1d,stroke:#f87171,color:#fef2f2
    class Activo ok
    class Rotado warn
    class Revocado,FamiliaRevocada err
```

---

## 4. API HTTP y Control de Acceso

Contrato formal completo en [`docs/api/identity.openapi.yaml`](../../../docs/api/identity.openapi.yaml).

| Método y Ruta | Acceso | Descripción | Respuestas clave |
| :--- | :---: | :--- | :--- |
| `GET /health` | Pública | Sonda de salud del servicio | `200` |
| `GET /.well-known/jwks.json` | Pública | Claves públicas activas (`Cache-Control: public, max-age=600`) | `200` |
| `POST /auth/register` | Pública | Registra un nuevo usuario (`client` o `event_owner`; no permite autoregistrarse como `admin`) | `201`, `409 EMAIL_EXISTS`, `422` |
| `POST /auth/login` | Pública | Autentica credenciales con Argon2id y emite par `access_token` + `refresh_token` | `200`, `401`, `423 ACCOUNT_LOCKED` |
| `POST /auth/refresh` | Pública | Rota el *refresh token* emitiendo un nuevo par; revoca familia ante reuso | `200`, `401` |
| `POST /auth/logout` | Autenticado | Revoca la familia del *refresh token* provisto | `204`, `401` |
| `GET /auth/me` | Autenticado | Devuelve perfil del usuario autenticado (`id`, `email`, `role`, `is_active`) | `200`, `401` |
| `GET /admin/users` | `admin` | Lista y busca usuarios paginados (`q`, `role`, `ids` CSV hasta 50 UUIDs, `page`, `page_size`) | `200`, `401`, `403`, `422` |
| `PATCH /admin/users/{user_id}/role` | `admin` | Cambia el rol de un usuario y registra auditoría en `identity.audit_log` | `200`, `403`, `404` |
| `PATCH /admin/users/{user_id}/status` | `admin` | Habilita o deshabilita una cuenta (y registra auditoría) | `200`, `403`, `404` |
| `GET /metrics` | Interna | Métricas Prometheus del servicio | `200` |

---

## 5. Modelo de Datos (Esquema `identity`)

Las migraciones viven en `src/backend/identity/alembic/` (`0001_initial_identity_schema.py`) y se aplican automáticamente al arrancar el contenedor. En ejecución, el servicio se conecta con el rol de mínimo privilegio `identity_svc`, restringido al esquema `identity`.

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'primaryColor': '#312e81', 'primaryTextColor': '#ffffff', 'primaryBorderColor': '#818cf8', 'lineColor': '#818cf8', 'textColor': '#f8fafc', 'attributeBackgroundColorOdd': '#1e293b', 'attributeBackgroundColorEven': '#0f172a'}}}%%
erDiagram
    USERS ||--o{ REFRESH_TOKENS : "posee sesiones"
    USERS {
        uuid id PK
        varchar email
        varchar password_hash
        varchar role
        boolean is_active
        int failed_login_count
        int lock_level
        timestamptz locked_until
        timestamptz created_at
        timestamptz updated_at
    }
    REFRESH_TOKENS {
        uuid id PK
        uuid user_id FK
        varchar token_hash UK
        uuid family_id
        timestamptz expires_at
        timestamptz revoked_at
        uuid replaced_by
        timestamptz created_at
    }
    AUDIT_LOG {
        uuid id PK
        varchar actor_id
        varchar actor_role
        varchar action
        varchar resource_id
        jsonb previous_state
        jsonb new_state
        varchar trace_id
        timestamptz created_at
    }
```

> Identity **no publica ni consume eventos en RabbitMQ**: su integración con el resto de la plataforma es puramente HTTP (JWKS cacheable + proxy del API Gateway).

---

## 6. Integraciones y Relaciones con el Ecosistema

| Relación | Servicio | Protocolo | Propósito |
| :--- | :--- | :---: | :--- |
| **Consumido por** | `gateway` | HTTP | Proxy de `/auth/*`, `/admin/users*` y verificación JWKS de cada request protegida |
| **Consumido por** | `catalog`, `ticketing`, `recommendation`, `waiting-room` | HTTP (`GET /.well-known/jwks.json`) | Obtención periódica de claves públicas ES256 para validar JWT localmente (defensa en profundidad) |
| **Consumido indirectamente por** | `web` (ByteTicket BFF) | HTTP vía `gateway` | Login, registro, refresh automático en sesión Redis y resolución de correos en el panel `/admin` (`GET /admin/users?ids=...`) |
| **Depende de** | `postgres` | TCP / asyncpg | Esquema `identity` (usuarios, refresh tokens y auditoría) |

---

## 7. Configuración, Observabilidad y Comandos Docker

### Variables de entorno principales

| Variable | Por defecto (Compose) | Efecto |
| :--- | :--- | :--- |
| `PORT` | `8001` | Puerto interno HTTP del servicio |
| `DATABASE_URL` | `postgresql+asyncpg://identity_svc:...@postgres:5432/ticketera_db` | Conexión de runtime con rol restringido |
| `DATABASE_MIGRATION_URL` | `postgresql+asyncpg://admin:...@postgres:5432/ticketera_db` | Conexión usada solo para migraciones Alembic al arranque |
| `JWT_PRIVATE_KEY_PEM` / `JWT_KEY_ID` | vacío / `key-2026-01` | Clave privada ES256 y su identificador `kid` |
| `JWT_DEV_EPHEMERAL_KEY` | `true` | Solo desarrollo: genera par de claves efímero si `JWT_PRIVATE_KEY_PEM` está vacío |
| `JWT_PREVIOUS_PUBLIC_KEYS_PEM` | vacío | Mapa JSON `{kid: pem}` para rotación sin corte |
| `JWT_ISSUER` / `JWT_AUDIENCE` | `ticketera-identity` / `ticketera-api` | Claims obligatorios emitidos en cada access token |
| `BOOTSTRAP_ADMIN_EMAIL` / `_PASSWORD` | `admin@ticketera.local` / `AdminSecret123!` | Cuenta `admin` inicial creada de forma idempotente |
| `LOGIN_LOCK_MAX_ATTEMPTS` / `_BASE_SECONDS` / `_MAX_SECONDS` | `5` / `60` / `900` | Política de bloqueo exponencial ante intentos fallidos |

### Observabilidad
- **Logs JSON estructurados** (`middlewares/request_logging.py`) enviados a `stdout` y recolectados por Alloy → Loki, con `service="identity"`, `trace_id`, `request_id` y `duration_ms`, sin contraseñas ni tokens.
- **Métricas Prometheus** en `GET /metrics` (`:8001` interno).

### Comandos útiles (Docker-Only)

```bash
# Levantar Identity junto con PostgreSQL y Gateway
docker compose up -d --build postgres identity gateway

# Ejecutar la suite de tests de Identity
docker compose --profile test run --rm test-runner pytest src/backend/tests/identity -v

# Linter y contratos hexagonales
docker compose --profile test run --rm test-runner ruff check src/backend/identity
```

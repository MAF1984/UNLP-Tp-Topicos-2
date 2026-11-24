# API Gateway (`gateway_app`)

Punto único de entrada HTTP de la plataforma de Ticketera Virtual.

## Cómo registrar nuevas rutas y upstreams (ej. `02-catalog-events`)

El Gateway utiliza **denegación por defecto** y enrutamiento declarativo. Para exponer un nuevo microservicio **no hace falta editar el middleware**:

1. **Agregar las filas en `gateway_app/infrastructure/route_table.py`**:
   ```python
   RoutePolicy(method="GET", template="/events", public=True, upstream="catalog"),
   RoutePolicy(
       method="POST",
       template="/events",
       public=False,
       allowed_roles=frozenset({"admin", "event_owner"}),
       upstream="catalog",
   ),
   ```
2. **Registrar la URL del upstream en `HttpxUpstreamProxy`** (`gateway_app/infrastructure/adapters/identity_proxy.py`) y en `docker-compose.yml` / `.env.example` (por ejemplo `CATALOG_SERVICE_URL=http://catalog:8002`).
3. **Reutilizar el helper de tokens en tests**: importar `TestJWTFactory` desde `src/backend/tests/shared/jwt_factory.py` para mintear JWTs ES256 válidos o inválidos sin levantar Identity.

from gateway_app.domain.route_policy import RoutePolicy

ALL_AUTHENTICATED_ROLES = frozenset({"admin", "event_owner", "client"})
EVENT_MANAGERS = frozenset({"admin", "event_owner"})
ADMIN_ONLY = frozenset({"admin"})
CLIENT_ONLY = frozenset({"client"})
CLIENT_OR_ADMIN = frozenset({"client", "admin"})

# Tabla declarativa de rutas del API Gateway (denegación por defecto).
# Otros changes (ej. 02-catalog-events) solo agregan filas aquí y su URL en IdentityProxy/UpstreamProxy.
ROUTE_TABLE: tuple[RoutePolicy, ...] = (
    RoutePolicy(method="GET", template="/health", public=True, upstream="local"),
    RoutePolicy(method="GET", template="/.well-known/jwks.json", public=True, upstream="identity"),
    RoutePolicy(method="POST", template="/auth/register", public=True, upstream="identity"),
    RoutePolicy(method="POST", template="/auth/login", public=True, upstream="identity"),
    RoutePolicy(method="POST", template="/auth/refresh", public=True, upstream="identity"),
    RoutePolicy(
        method="GET",
        template="/auth/me",
        public=False,
        allowed_roles=ALL_AUTHENTICATED_ROLES,
        upstream="identity",
    ),
    RoutePolicy(
        method="POST",
        template="/auth/logout",
        public=False,
        allowed_roles=ALL_AUTHENTICATED_ROLES,
        upstream="identity",
    ),
    RoutePolicy(
        method="GET",
        template="/admin/users",
        public=False,
        allowed_roles=ADMIN_ONLY,
        upstream="identity",
    ),
    RoutePolicy(
        method="PATCH",
        template="/admin/users/{user_id}/role",
        public=False,
        allowed_roles=ADMIN_ONLY,
        upstream="identity",
    ),
    RoutePolicy(
        method="PATCH",
        template="/admin/users/{user_id}/status",
        public=False,
        allowed_roles=ADMIN_ONLY,
        upstream="identity",
    ),
    # Ticketing (change 03-ticketing-checkout): solo el rol client compra (ADR 010). Ticketing valida además el JWT
    # por su cuenta. /payments y /webhooks/gateway son internos de Payments y no se exponen.
    RoutePolicy(method="POST", template="/holds", allowed_roles=CLIENT_ONLY, upstream="ticketing"),
    RoutePolicy(method="DELETE", template="/holds/{hold_id}", allowed_roles=CLIENT_ONLY, upstream="ticketing"),
    RoutePolicy(method="POST", template="/orders", allowed_roles=CLIENT_ONLY, upstream="ticketing"),
    RoutePolicy(method="GET", template="/orders", allowed_roles=CLIENT_ONLY, upstream="ticketing"),
    RoutePolicy(method="GET", template="/orders/{order_id}", allowed_roles=CLIENT_ONLY, upstream="ticketing"),
    # Devoluciones con aprobación administrativa (11-refunds-saga, ADR 008 rev. 2)
    RoutePolicy(method="POST", template="/refunds", allowed_roles=CLIENT_ONLY, upstream="ticketing"),
    RoutePolicy(method="GET", template="/refunds", allowed_roles=CLIENT_OR_ADMIN, upstream="ticketing"),
    RoutePolicy(method="GET", template="/refunds/{refund_id}", allowed_roles=CLIENT_OR_ADMIN, upstream="ticketing"),
    RoutePolicy(method="POST", template="/refunds/{refund_id}/approve", allowed_roles=ADMIN_ONLY, upstream="ticketing"),
    RoutePolicy(method="POST", template="/refunds/{refund_id}/reject", allowed_roles=ADMIN_ONLY, upstream="ticketing"),
    # Disponibilidad informativa (06-catalog-ticketing-relay): pública y de Ticketing. El matcheo es por segmentos, así
    # que no choca con /events/{event_id} ni /events/{event_id}/sections, que siguen en Catalog.
    RoutePolicy(method="GET", template="/events/{event_id}/availability", public=True, upstream="ticketing"),
    RoutePolicy(
        method="GET",
        template="/admin/ping",
        public=False,
        allowed_roles=ADMIN_ONLY,
        upstream="local",
    ),
    # --- Catalog Service (02-catalog-events) ---
    RoutePolicy(method="GET", template="/events", public=True, upstream="catalog"),
    RoutePolicy(
        method="POST",
        template="/events",
        public=False,
        allowed_roles=EVENT_MANAGERS,
        upstream="catalog",
    ),
    # Búsqueda multicriterio (10-search-multicriterio): pública y de Catalog. Se declara ANTES de /events/{event_id}
    # para que "search" no se interprete como un identificador de evento.
    RoutePolicy(method="GET", template="/events/search", public=True, upstream="catalog"),
    # Declarado ANTES de /events/{event_id} para evitar que "mine" haga match como {event_id}
    RoutePolicy(
        method="GET",
        template="/events/mine",
        public=False,
        allowed_roles=EVENT_MANAGERS,
        upstream="catalog",
    ),
    RoutePolicy(method="GET", template="/events/{event_id}", public=True, upstream="catalog"),
    RoutePolicy(
        method="PATCH",
        template="/events/{event_id}",
        public=False,
        allowed_roles=EVENT_MANAGERS,
        upstream="catalog",
    ),
    RoutePolicy(
        method="POST",
        template="/events/{event_id}/publish",
        public=False,
        allowed_roles=EVENT_MANAGERS,
        upstream="catalog",
    ),
    RoutePolicy(
        method="POST",
        template="/events/{event_id}/cancel",
        public=False,
        allowed_roles=EVENT_MANAGERS,
        upstream="catalog",
    ),
    RoutePolicy(
        method="GET",
        template="/events/{event_id}/sections",
        public=True,
        upstream="catalog",
    ),
    RoutePolicy(
        method="POST",
        template="/events/{event_id}/sections",
        public=False,
        allowed_roles=EVENT_MANAGERS,
        upstream="catalog",
    ),
    RoutePolicy(
        method="PATCH",
        template="/events/{event_id}/sections/{section_id}",
        public=False,
        allowed_roles=EVENT_MANAGERS,
        upstream="catalog",
    ),
    RoutePolicy(
        method="DELETE",
        template="/events/{event_id}/sections/{section_id}",
        public=False,
        allowed_roles=EVENT_MANAGERS,
        upstream="catalog",
    ),
    RoutePolicy(
        method="GET",
        template="/events/{event_id}/sections/{section_id}/seats",
        public=True,
        upstream="catalog",
    ),
    # --- Waiting Room (12-virtual-waiting-room, ADR 003 rev. 3): cola virtual solo para clientes ---
    # `X-Admission-Token` no necesita una regla propia: el proxy reenvía todas las cabeceras salvo hop-by-hop y X-User-*.
    RoutePolicy(
        method="POST", template="/waiting-room/events/{event_id}/join", allowed_roles=CLIENT_ONLY, upstream="waiting-room"
    ),
    RoutePolicy(
        method="GET", template="/waiting-room/events/{event_id}/position", allowed_roles=CLIENT_ONLY, upstream="waiting-room"
    ),
    RoutePolicy(
        method="DELETE", template="/waiting-room/events/{event_id}/position", allowed_roles=CLIENT_ONLY, upstream="waiting-room"
    ),
    # --- Recommendation Service (08-recommendations-service, ADR 007 rev. 2) ---
    RoutePolicy(method="GET", template="/recommendations", public=True, upstream="recommendation"),
    RoutePolicy(
        method="GET",
        template="/recommendations/preferences",
        public=False,
        allowed_roles=ALL_AUTHENTICATED_ROLES,
        upstream="recommendation",
    ),
    RoutePolicy(
        method="PATCH",
        template="/recommendations/preferences",
        public=False,
        allowed_roles=ALL_AUTHENTICATED_ROLES,
        upstream="recommendation",
    ),
    RoutePolicy(
        method="DELETE",
        template="/recommendations/preferences/history",
        public=False,
        allowed_roles=ALL_AUTHENTICATED_ROLES,
        upstream="recommendation",
    ),
)

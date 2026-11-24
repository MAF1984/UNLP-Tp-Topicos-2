from gateway_app.domain.route_policy import RoutePolicy

ALL_AUTHENTICATED_ROLES = frozenset({"admin", "event_owner", "client"})
ADMIN_ONLY = frozenset({"admin"})
CLIENT_ONLY = frozenset({"client"})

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
    RoutePolicy(method="GET", template="/orders/{order_id}", allowed_roles=CLIENT_ONLY, upstream="ticketing"),
    RoutePolicy(
        method="GET",
        template="/admin/ping",
        public=False,
        allowed_roles=ADMIN_ONLY,
        upstream="local",
    ),
)

from gateway_app.domain.auth_models import AuthenticatedUser
from gateway_app.domain.route_policy import RoutePolicy


class RBACService:
    """Evalúa autorización por rol con denegación por defecto."""

    def is_authorized(self, user: AuthenticatedUser, policy: RoutePolicy) -> bool:
        if policy.public:
            return True
        if not policy.allowed_roles:
            return False
        return user.role in policy.allowed_roles

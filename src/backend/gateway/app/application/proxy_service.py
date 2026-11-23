from app.application.ports import AuthenticatorPort, UpstreamPort, UpstreamRequest, UpstreamResponse
from app.domain.errors import Forbidden
from app.domain.models import Role

# Únicos headers del cliente que se reenvían a Ticketing. Todo lo demás (Authorization, cookies, X-User-*) se descarta.
FORWARDED_CLIENT_HEADERS = ("content-type", "idempotency-key", "if-match")
# Únicos headers de la respuesta de Ticketing que se devuelven al cliente.
FORWARDED_RESPONSE_HEADERS = ("content-type", "retry-after", "idempotent-replay")


class ProxyService:
    """Ruteo de las rutas de compra hacia Ticketing (D2, ADR 010): autentica, aplica RBAC y reescribe la identidad.

    El Gateway es el único control de autenticación: Ticketing confía en `X-User-Id` / `X-User-Role`, así que acá se
    construyen SIEMPRE desde el token y nunca desde lo que mande el cliente.
    """

    def __init__(self, authenticator: AuthenticatorPort, upstream: UpstreamPort):
        self._authenticator = authenticator
        self._upstream = upstream

    async def handle(
        self, method: str, target: str, headers: list[tuple[str, str]], body: bytes, request_id: str
    ) -> UpstreamResponse:
        authorization = next((v for k, v in headers if k.lower() == "authorization"), None)
        identity = self._authenticator.authenticate(authorization)
        if identity.role != Role.CUSTOMER:  # solo los clientes compran
            raise Forbidden()

        forwarded: dict[str, str] = {}
        for name, value in headers:
            if name.lower() in FORWARDED_CLIENT_HEADERS:
                forwarded[name.title()] = value
        forwarded["X-User-Id"] = identity.user_id
        forwarded["X-User-Role"] = identity.role.value
        forwarded["X-Request-ID"] = request_id

        response = await self._upstream.forward(UpstreamRequest(method, target, forwarded, body))
        kept = {k: v for k, v in response.headers.items() if k.lower() in FORWARDED_RESPONSE_HEADERS}
        return UpstreamResponse(response.status, kept, response.body)

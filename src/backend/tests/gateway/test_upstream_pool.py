"""El Gateway reutiliza un cliente HTTP por upstream y lo cierra al apagarse (change 15-gateway-connection-pool)."""

import httpx
import pytest
from gateway_app.application.ports import ProxyResponse, UpstreamProxyPort
from gateway_app.infrastructure.adapters import identity_proxy
from gateway_app.infrastructure.adapters.identity_proxy import HttpxUpstreamProxy
from gateway_app.main import create_gateway_app
from httpx import ASGITransport, AsyncClient

UVICORN_KEEPALIVE_S = 5.0  # `timeout_keep_alive` por defecto de uvicorn en los upstreams


@pytest.fixture
def created_clients(monkeypatch):
    """Registra cada `httpx.AsyncClient` que crea el adaptador, con los argumentos que recibió."""
    clients: list[httpx.AsyncClient] = []

    class SpyClient(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.init_kwargs = kwargs
            clients.append(self)

    monkeypatch.setattr(identity_proxy.httpx, "AsyncClient", SpyClient)
    return clients


def _ok_transport() -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))


def _proxy(**transports) -> HttpxUpstreamProxy:
    return HttpxUpstreamProxy(transports={name: _ok_transport() for name in transports} or None)


async def _forward(proxy: HttpxUpstreamProxy, upstream: str) -> ProxyResponse:
    return await proxy.forward(upstream, "GET", "/events", "", {}, b"")


@pytest.mark.asyncio
async def test_dos_solicitudes_al_mismo_upstream_usan_un_solo_cliente(created_clients):
    proxy = _proxy(catalog=True)

    await _forward(proxy, "catalog")
    await _forward(proxy, "catalog")

    assert len(created_clients) == 1
    await proxy.aclose()


@pytest.mark.asyncio
async def test_sin_trafico_no_se_crea_ningun_cliente(created_clients):
    _proxy(catalog=True)

    assert created_clients == []


@pytest.mark.asyncio
async def test_cada_upstream_tiene_su_propio_cliente(created_clients):
    proxy = _proxy(catalog=True, ticketing=True)

    await _forward(proxy, "catalog")
    await _forward(proxy, "ticketing")
    await _forward(proxy, "catalog")

    assert len(created_clients) == 2
    assert created_clients[0] is not created_clients[1]
    await proxy.aclose()


@pytest.mark.asyncio
async def test_cada_cliente_conserva_el_plazo_de_su_upstream(created_clients, monkeypatch):
    monkeypatch.setenv("RECOMMENDATION_TIMEOUT_S", "3.5")
    proxy = _proxy(catalog=True, ticketing=True, recommendation=True)

    for upstream in ("catalog", "ticketing", "recommendation"):
        await _forward(proxy, upstream)

    timeouts = sorted(client.init_kwargs["timeout"] for client in created_clients)
    assert timeouts == [3.5, 5.0, 10.0]
    await proxy.aclose()


@pytest.mark.asyncio
async def test_el_pool_se_dimensiona_y_descarta_conexiones_antes_que_uvicorn(created_clients):
    proxy = _proxy(catalog=True)

    await _forward(proxy, "catalog")

    limits = created_clients[0].init_kwargs["limits"]
    assert limits.max_connections == 200 and limits.max_keepalive_connections == 100
    assert limits.keepalive_expiry < UVICORN_KEEPALIVE_S
    await proxy.aclose()


@pytest.mark.asyncio
async def test_los_limites_del_pool_se_configuran_por_entorno(created_clients, monkeypatch):
    monkeypatch.setenv("GATEWAY_POOL_MAX_CONNECTIONS", "50")
    monkeypatch.setenv("GATEWAY_POOL_MAX_KEEPALIVE", "10")
    monkeypatch.setenv("GATEWAY_POOL_KEEPALIVE_EXPIRY_S", "2.5")
    proxy = _proxy(catalog=True)

    await _forward(proxy, "catalog")

    limits = created_clients[0].init_kwargs["limits"]
    assert (limits.max_connections, limits.max_keepalive_connections, limits.keepalive_expiry) == (50, 10, 2.5)
    await proxy.aclose()


@pytest.mark.asyncio
async def test_aclose_cierra_todos_los_clientes_y_es_idempotente(created_clients):
    proxy = _proxy(catalog=True, ticketing=True)
    await _forward(proxy, "catalog")
    await _forward(proxy, "ticketing")

    await proxy.aclose()
    await proxy.aclose()

    assert len(created_clients) == 2 and all(client.is_closed for client in created_clients)


@pytest.mark.asyncio
async def test_aclose_sin_trafico_no_falla():
    await HttpxUpstreamProxy().aclose()


@pytest.mark.asyncio
async def test_tras_cerrar_el_proxy_vuelve_a_crear_el_cliente_si_recibe_trafico(created_clients):
    proxy = _proxy(catalog=True)
    await _forward(proxy, "catalog")
    await proxy.aclose()

    response = await _forward(proxy, "catalog")

    assert response.status_code == 200 and len(created_clients) == 2
    await proxy.aclose()


class _ClosableProxy(UpstreamProxyPort):
    def __init__(self) -> None:
        self.closed = 0

    async def forward(self, upstream, method, path, query, headers, body) -> ProxyResponse:
        return ProxyResponse(status_code=200, content=b"{}", headers={})

    async def aclose(self) -> None:
        self.closed += 1


@pytest.mark.asyncio
async def test_el_apagado_de_la_aplicacion_cierra_el_proxy_incluso_sin_trafico():
    proxy = _ClosableProxy()
    app = create_gateway_app(proxy=proxy)

    async with app.router.lifespan_context(app):
        assert proxy.closed == 0

    assert proxy.closed == 1


@pytest.mark.asyncio
async def test_un_proxy_que_no_implementa_aclose_no_rompe_el_apagado():
    class LegacyProxy(UpstreamProxyPort):
        async def forward(self, upstream, method, path, query, headers, body) -> ProxyResponse:
            return ProxyResponse(status_code=200, content=b"{}", headers={})

    app = create_gateway_app(proxy=LegacyProxy())

    async with app.router.lifespan_context(app):
        pass


def _app_with(handler) -> tuple:
    calls = {"n": 0}

    def counting(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return handler(request)

    proxy = HttpxUpstreamProxy(transports={"catalog": httpx.MockTransport(counting)})
    return create_gateway_app(proxy=proxy), calls, proxy


@pytest.mark.asyncio
async def test_un_upstream_caido_da_503_y_la_solicitud_siguiente_reintenta_la_conexion():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("conexión rechazada", request=request)

    app, calls, proxy = _app_with(refuse)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
        first, second = await client.get("/events"), await client.get("/events")

    for resp in (first, second):
        assert resp.status_code == 503 and resp.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert calls["n"] == 2
    await proxy.aclose()


@pytest.mark.asyncio
async def test_un_upstream_lento_da_504():
    def too_slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("sin respuesta a tiempo", request=request)

    app, _, proxy = _app_with(too_slow)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
        resp = await client.get("/events")

    assert resp.status_code == 504 and resp.json()["error"]["code"] == "UPSTREAM_TIMEOUT"
    await proxy.aclose()

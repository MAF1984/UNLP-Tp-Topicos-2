import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from gateway_app.application.ports import UpstreamProxyPort
from gateway_app.domain.route_policy import normalize_path
from gateway_app.infrastructure.adapters.identity_proxy import sanitize_outbound_headers


def build_proxy_router(proxy: UpstreamProxyPort) -> APIRouter:
    router = APIRouter(tags=["Proxy"])

    @router.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    async def forward_to_upstream(full_path: str, request: Request) -> Response:
        policy = getattr(request.state, "route_policy", None)
        if policy is None or policy.upstream == "local":
            return JSONResponse(
                status_code=404,
                content={
                    "error": {
                        "code": "ROUTE_NOT_FOUND",
                        "message": "Ruta no encontrada.",
                        "request_id": request.state.request_id,
                    }
                },
            )

        body = await request.body()
        outbound_headers = sanitize_outbound_headers(
            dict(request.headers),
            request_id=request.state.request_id,
            traceparent=request.state.traceparent,
        )

        try:
            upstream_resp = await proxy.forward(
                upstream=policy.upstream,
                method=request.method,
                path=normalize_path(request.url.path),
                query=request.url.query,
                headers=outbound_headers,
                body=body,
            )
        except httpx.TimeoutException:
            return JSONResponse(
                status_code=504,
                content={
                    "error": {
                        "code": "UPSTREAM_TIMEOUT",
                        "message": "El servicio interno excedió el tiempo de espera.",
                        "request_id": request.state.request_id,
                    }
                },
            )
        except httpx.HTTPError:
            return JSONResponse(
                status_code=503,
                content={
                    "error": {
                        "code": "UPSTREAM_UNAVAILABLE",
                        "message": "Servicio interno no disponible.",
                        "request_id": request.state.request_id,
                    }
                },
            )

        return Response(
            content=upstream_resp.content,
            status_code=upstream_resp.status_code,
            headers=upstream_resp.headers,
        )

    return router

"""Ruta GET /health de Recommendation Service."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(tags=["Health"])


@router.get("/health")
async def get_health(request: Request) -> JSONResponse:
    checker = getattr(request.app.state, "health_checker", None)
    if checker is None:
        return JSONResponse(status_code=200, content={"status": "ok", "service": "recommendation", "checks": {}})
    checks = await checker()
    all_ok = all(v == "ok" for v in checks.values()) if checks else True
    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={"status": "ok" if all_ok else "degraded", "service": "recommendation", "checks": checks},
    )

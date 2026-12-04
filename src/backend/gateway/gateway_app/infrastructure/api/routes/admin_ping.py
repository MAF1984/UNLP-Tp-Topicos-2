from fastapi import APIRouter, Request

router = APIRouter(tags=["Admin"])


@router.get("/admin/ping", summary="Verificación local de autorización administrativa")
async def admin_ping(request: Request):
    return {"status": "ok", "role": request.state.user_role}

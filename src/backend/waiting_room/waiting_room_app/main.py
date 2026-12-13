"""Punto de entrada FastAPI del Waiting Room (ADR 003 rev. 3)."""

import os

from fastapi import FastAPI

from waiting_room_app.application.ports import TokenSigner
from waiting_room_app.infrastructure.security.admission_tokens import AdmissionTokenSigner


def create_app(signer: TokenSigner | None = None) -> FastAPI:
    app = FastAPI(title="Waiting Room Service", version="1.0.0")
    app.state.signer = signer or AdmissionTokenSigner.from_env(os.environ)

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "service": "waiting-room"}

    @app.get("/.well-known/jwks.json", include_in_schema=True, tags=["Admission"])
    async def jwks() -> dict:
        return app.state.signer.jwks()

    return app


def __getattr__(name: str):
    """`app` se crea al pedirlo (uvicorn), no al importar el módulo: así los tests no necesitan clave."""
    if name == "app":
        return create_app()
    raise AttributeError(name)

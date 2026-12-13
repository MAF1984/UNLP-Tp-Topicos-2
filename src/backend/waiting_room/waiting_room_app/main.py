"""Punto de entrada FastAPI del Waiting Room (ADR 003 rev. 3)."""

from fastapi import FastAPI


def create_app() -> FastAPI:
    app = FastAPI(title="Waiting Room Service", version="1.0.0")

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "service": "waiting-room"}

    return app


app = create_app()

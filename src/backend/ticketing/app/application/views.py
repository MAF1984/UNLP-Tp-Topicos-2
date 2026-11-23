from app.domain.hold import Hold


def hold_view(hold: Hold) -> dict:
    """Representación JSON del hold que ve la API (y que se guarda como respuesta idempotente)."""
    return {
        "hold_id": str(hold.hold_id),
        "event_id": str(hold.event_id),
        "status": hold.status.value,
        "held_until": hold.held_until.isoformat(),
        "extension_count": hold.extension_count,
        "version": hold.version,
    }

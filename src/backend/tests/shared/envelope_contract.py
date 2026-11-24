"""Envelope de eventos de D9, compartido por los contratos de Ticketing y Payments."""

import re
import uuid
from datetime import datetime

ENVELOPE_FIELDS = {"message_id", "type", "version", "occurred_at", "trace_id", "aggregate_id", "payload"}
EVENT_TYPE = re.compile(r"^[a-z]+\.[a-z_]+\.[a-z_]+\.v(\d+)$")  # <contexto>.<entidad>.<hecho>.v<N>


def assert_valid_envelope(envelope: dict, context: str) -> None:
    assert set(envelope) == ENVELOPE_FIELDS, f"{context}: campos {sorted(envelope)}"
    uuid.UUID(envelope["message_id"])
    match = EVENT_TYPE.match(envelope["type"])
    assert match, f"{context}: nombre de evento inválido {envelope['type']!r}"
    assert envelope["version"] == int(match.group(1)), f"{context}: version no coincide con el sufijo del tipo"
    assert datetime.fromisoformat(envelope["occurred_at"]).tzinfo is not None, f"{context}: occurred_at sin zona horaria"
    assert envelope["trace_id"] and envelope["aggregate_id"], f"{context}: trace_id y aggregate_id son obligatorios"
    assert isinstance(envelope["payload"], dict)

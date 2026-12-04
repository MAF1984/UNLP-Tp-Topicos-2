"""Arma el mensaje `catalog.event.published.v1` de un evento publicado para sembrar el inventario de Ticketing.

Herramienta de DEMO (design 04-web, decisión 14): hoy Catalog no alimenta a Ticketing (el outbox no tiene relay ni
consumidor), así que el inventario comprable se carga a mano con `seed_catalog.py`. Este script lee el evento por el
API Gateway (rutas públicas, sin credenciales) y escribe en stdout el JSON que ese script espera, con los mismos
identificadores que Catalog. Se retira cuando exista el relay (backlog E2).

Uso (todo en Docker; el JSON va por stdout y los errores por stderr):
    docker compose run --rm -T web python -m scripts.catalog_to_seed <event_id> > seed.json
    docker compose run --rm -T -v "$PWD/seed.json:/tmp/seed.json:ro" ticketing \\
        python -m scripts.seed_catalog /tmp/seed.json
"""

import json
import os
import sys
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TextIO

import httpx

from web_app.errors import ApiError
from web_app.gateway_client import CallContext, HttpxGatewayClient
from web_app.ports import GatewayPort

USAGE = "Uso: python -m scripts.catalog_to_seed <event_id>"
# Límites por orden de ADR 011 (supuestos) y TTL del hold de ADR 002: los mismos del mensaje de ejemplo de Ticketing.
LIMITS = {"max_seats_per_order": 6, "max_zone_qty_per_order": 8}
HOLD_TTL_SECONDS = 600
TRANSPORT_CODES = frozenset({"UPSTREAM_UNAVAILABLE", "UPSTREAM_TIMEOUT"})
EXIT_OK, EXIT_ERROR, EXIT_USAGE = 0, 1, 2


class SeedError(Exception):
    """El evento no se puede sembrar; el mensaje explica el motivo."""


def make_gateway(environ: Mapping[str, str], transport: httpx.BaseTransport | None = None) -> GatewayPort:
    """Cliente del Gateway sin credenciales: la lectura del evento publicado es pública."""
    return HttpxGatewayClient(
        environ.get("GATEWAY_URL", "http://gateway:8000"),
        float(environ.get("GATEWAY_TIMEOUT_S", "10")),
        lambda: CallContext(f"seed-{uuid.uuid4().hex[:12]}"),
        transport=transport,
    )


def _seat_order(seat: dict) -> tuple[int, str, int]:
    return len(seat["row_label"]), seat["row_label"], seat["seat_number"]


def build_message(gateway: GatewayPort, event_id: str, now: datetime | None = None) -> dict:
    event = gateway.get_event(event_id)
    if event.get("status") != "PUBLISHED":
        raise SeedError(
            f"El evento {event_id} no está publicado (estado {event.get('status')}): "
            "solo se siembran eventos publicados."
        )
    sections = event.get("sections") or []
    if not sections:
        raise SeedError(f"El evento {event_id} no tiene secciones.")
    currencies = sorted({s.get("currency") or "ARS" for s in sections})
    if len(currencies) > 1:
        raise SeedError(
            f"Las secciones usan más de una moneda ({', '.join(currencies)}): "
            "Ticketing siembra una sola moneda por evento."
        )

    real_id = event.get("id", event_id)
    seeded = []
    for section in sections:
        item = {"section_id": section["id"], "type": section["section_type"], "price_minor": section["price_cents"]}
        if section["section_type"] == "NUMBERED":
            seats = sorted(gateway.list_seats(real_id, section["id"]), key=_seat_order)
            if not seats:
                raise SeedError(f"La sección «{section['name']}» (numerada) quedó sin asientos.")
            item["seats"] = [{"seat_id": s["id"], "row": s["row_label"], "number": s["seat_number"]} for s in seats]
        else:
            item["capacity"] = section["capacity"]
        seeded.append(item)

    moment = (now or datetime.now(UTC)).astimezone(UTC)
    return {
        "message_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"byteticket:catalog_to_seed:{real_id}")),
        "type": "catalog.event.published.v1",
        "version": 1,
        "occurred_at": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "trace_id": str(uuid.uuid4()),
        "payload": {
            "event_id": real_id,
            "owner_id": event["owner_id"],
            "currency": currencies[0],
            "limits": dict(LIMITS),
            "hold_ttl_seconds": HOLD_TTL_SECONDS,
            "sections": seeded,
        },
    }


def _api_error_text(event_id: str, exc: ApiError) -> str:
    if exc.status in (404, 422):
        return f"No se encontró el evento {event_id} entre los eventos publicados (¿existe y está publicado?)."
    if exc.code in TRANSPORT_CODES:
        return "No se pudo conectar con el Gateway: ¿está levantado el stack (docker compose up -d)?"
    return f"El Gateway respondió {exc.status} {exc.code}: {exc.message}"


def main(
    argv: list[str],
    *,
    gateway: GatewayPort | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    now: datetime | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    try:
        if len(argv) != 1:
            raise ValueError
        event_id = str(uuid.UUID(argv[0]))
    except ValueError:
        print(USAGE, file=err)
        return EXIT_USAGE
    gateway = gateway or make_gateway(os.environ if environ is None else environ)
    try:
        message = build_message(gateway, event_id, now=now)
    except ApiError as exc:
        print(_api_error_text(event_id, exc), file=err)
        return EXIT_ERROR
    except SeedError as exc:
        print(str(exc), file=err)
        return EXIT_ERROR
    out.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

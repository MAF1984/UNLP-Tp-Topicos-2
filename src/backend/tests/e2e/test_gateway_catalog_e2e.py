import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from catalog.fakes import (
    InMemoryAuditLog,
    InMemoryEventRepository,
    InMemoryOutbox,
    InMemoryReadServices,
    InMemorySectionRepository,
)
from catalog_app.application.event_service import EventService
from catalog_app.application.inventory_service import InventoryService
from catalog_app.infrastructure.api.dependencies import (
    get_event_service,
    get_inventory_service,
    get_read_services,
)
from catalog_app.infrastructure.security.jwks_verifier import CatalogJWKSVerifier
from catalog_app.main import create_app as create_catalog_app
from gateway_app.infrastructure.adapters.identity_proxy import HttpxUpstreamProxy
from gateway_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from gateway_app.main import create_gateway_app
from httpx import ASGITransport, AsyncClient
from identity.test_identity_api import _build_test_identity_app


@pytest.mark.asyncio
async def test_e2e_gateway_identity_and_catalog_full_lifecycle(caplog):
    """
    Flujo E2E completo en proceso (Gateway -> Identity & Catalog vía ASGITransport):
    auto-registro/login de dos event_owner -> creación evento mixto -> visibilidad DRAFT ->
    DELETE sección en DRAFT -> ownership 403 -> publish -> consulta pública y mapa de asientos ->
    inmutabilidad 409 -> ajuste capacidad GENERAL -> cancelación -> bitácora JSON del Gateway.
    """
    identity_app, *_ = _build_test_identity_app()
    identity_transport = ASGITransport(app=identity_app)

    async def _fetch_jwks() -> dict:
        async with httpx.AsyncClient(transport=identity_transport, base_url="http://identity") as c:
            r = await c.get("/.well-known/jwks.json")
            r.raise_for_status()
            return r.json()

    event_repo = InMemoryEventRepository()
    section_repo = InMemorySectionRepository()
    audit_log = InMemoryAuditLog()
    outbox = InMemoryOutbox()
    catalog_app = create_catalog_app(token_verifier=CatalogJWKSVerifier(jwks_fetcher=_fetch_jwks))
    event_svc = EventService(event_repo=event_repo, section_repo=section_repo, audit_log=audit_log, outbox=outbox)
    inv_svc = InventoryService(event_repo=event_repo, section_repo=section_repo, audit_log=audit_log, outbox=outbox)
    catalog_app.dependency_overrides[get_event_service] = lambda: event_svc
    catalog_app.dependency_overrides[get_inventory_service] = lambda: inv_svc
    catalog_app.dependency_overrides[get_read_services] = lambda: InMemoryReadServices(event_svc, inv_svc)
    catalog_transport = ASGITransport(app=catalog_app)

    gateway_app = create_gateway_app(
        token_verifier=JWKSVerifier(jwks_fetcher=_fetch_jwks),
        proxy=HttpxUpstreamProxy(
            upstreams={"identity": "http://identity", "catalog": "http://catalog"},
            transports={"identity": identity_transport, "catalog": catalog_transport},
        ),
    )

    caplog.set_level(logging.INFO, logger="gateway.access")

    async with AsyncClient(transport=ASGITransport(app=gateway_app), base_url="http://gateway") as client:
        # 1. Registro y login de dos event_owner
        for email in ("owner1@example.com", "owner2@example.com"):
            r_reg = await client.post(
                "/auth/register",
                json={"email": email, "password": "OwnerPassword123!", "role": "event_owner"},
            )
            assert r_reg.status_code == 201

        tok1 = (
            await client.post(
                "/auth/login",
                json={"email": "owner1@example.com", "password": "OwnerPassword123!"},
            )
        ).json()["access_token"]
        tok2 = (
            await client.post(
                "/auth/login",
                json={"email": "owner2@example.com", "password": "OwnerPassword123!"},
            )
        ).json()["access_token"]

        # 2. Crear evento en DRAFT
        starts = (datetime.now(UTC) + timedelta(days=12)).isoformat()
        ends = (datetime.now(UTC) + timedelta(days=12, hours=3)).isoformat()
        r_ev = await client.post(
            "/events",
            json={
                "title": "Noche Sinfónica E2E",
                "description": "Orquesta en vivo",
                "category": "music",
                "starts_at": starts,
                "ends_at": ends,
                "venue": {"name": "Teatro", "address": "Calle 51", "city": "La Plata"},
                "participants": [{"name": "Orquesta Estable", "role": "headliner"}],
            },
            headers={"Authorization": f"Bearer {tok1}", "X-Request-ID": "e2e-cat-1"},
        )
        assert r_ev.status_code == 201
        assert r_ev.headers["X-Request-ID"] == "e2e-cat-1"
        event_id = r_ev.json()["id"]

        # 3. Borrador visible para owner1, 404 para anónimo
        assert (await client.get(f"/events/{event_id}")).status_code == 404
        assert (
            await client.get(f"/events/{event_id}", headers={"Authorization": f"Bearer {tok1}"})
        ).status_code == 200

        # 4. Secciones mixtas + borrado de sección temporal en DRAFT
        r_tmp = await client.post(
            f"/events/{event_id}/sections",
            json={"name": "Temp", "section_type": "GENERAL", "price_cents": 1000, "capacity": 10},
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_tmp.status_code == 201
        assert (
            await client.delete(
                f"/events/{event_id}/sections/{r_tmp.json()['id']}",
                headers={"Authorization": f"Bearer {tok1}"},
            )
        ).status_code == 204

        r_num = await client.post(
            f"/events/{event_id}/sections",
            json={
                "name": "Platea",
                "section_type": "NUMBERED",
                "price_cents": 25000,
                "rows": [{"row_label": "A", "count": 4}, {"row_label": "B", "count": 4}],
            },
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_num.status_code == 201
        numbered_id = r_num.json()["id"]

        r_gen = await client.post(
            f"/events/{event_id}/sections",
            json={"name": "Campo", "section_type": "GENERAL", "price_cents": 12000, "capacity": 300},
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_gen.status_code == 201
        general_id = r_gen.json()["id"]

        # 5. Ownership 403 cuando owner2 intenta editar evento ajeno
        r_forbid = await client.patch(
            f"/events/{event_id}",
            json={"title": "Intruso"},
            headers={"Authorization": f"Bearer {tok2}"},
        )
        assert r_forbid.status_code == 403
        assert r_forbid.json()["error"]["code"] == "FORBIDDEN_OWNERSHIP"

        # 6. Publicar y consultar anónimamente catálogo y mapa de asientos
        assert (
            await client.post(
                f"/events/{event_id}/publish",
                headers={"Authorization": f"Bearer {tok1}"},
            )
        ).status_code == 200

        r_pub_list = await client.get("/events?city=la%20plata")
        assert r_pub_list.status_code == 200
        assert r_pub_list.json()["total"] == 1

        r_seats = await client.get(f"/events/{event_id}/sections/{numbered_id}/seats")
        assert r_seats.status_code == 200
        assert len(r_seats.json()) == 8

        # 7. Layout inmutable 409 tras publicación + ajuste válido de zona GENERAL
        r_immut = await client.delete(
            f"/events/{event_id}/sections/{numbered_id}",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_immut.status_code == 409
        assert r_immut.json()["error"]["code"] == "LAYOUT_IMMUTABLE"

        r_cap = await client.patch(
            f"/events/{event_id}/sections/{general_id}",
            json={"capacity": 450},
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_cap.status_code == 200
        assert r_cap.json()["capacity"] == 450

        # 8. Cancelar evento
        r_cancel = await client.post(
            f"/events/{event_id}/cancel",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_cancel.status_code == 200
        assert r_cancel.json()["status"] == "CANCELLED"

    # 9. Verificar bitácora JSON del Gateway
    parsed_logs = [json.loads(rec.message) for rec in caplog.records if rec.name == "gateway.access"]
    assert any(log["request_id"] == "e2e-cat-1" and log["status_code"] == 201 for log in parsed_logs)
    assert any(log["status_code"] == 403 and log["outcome"] == "AUTH_FAILED" for log in parsed_logs)

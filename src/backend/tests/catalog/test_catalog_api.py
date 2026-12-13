from datetime import UTC, datetime, timedelta
from uuid import uuid4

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
from catalog_app.main import create_app
from httpx import ASGITransport, AsyncClient
from shared.jwt_factory import TestJWTFactory


def build_test_catalog_app(
    jwt_factory: TestJWTFactory | None = None,
    *,
    failing_jwks: bool = False,
):
    factory = jwt_factory or TestJWTFactory()
    event_repo = InMemoryEventRepository()
    section_repo = InMemorySectionRepository()
    audit_log = InMemoryAuditLog()
    outbox = InMemoryOutbox()

    event_svc = EventService(
        event_repo=event_repo,
        section_repo=section_repo,
        audit_log=audit_log,
        outbox=outbox,
    )
    inv_svc = InventoryService(
        event_repo=event_repo,
        section_repo=section_repo,
        audit_log=audit_log,
        outbox=outbox,
    )

    async def _jwks_fetcher() -> dict:
        if failing_jwks:
            raise httpx.ConnectError("identity down")
        return factory.jwks()

    verifier = CatalogJWKSVerifier(jwks_fetcher=_jwks_fetcher)
    app = create_app(token_verifier=verifier)
    app.dependency_overrides[get_event_service] = lambda: event_svc
    app.dependency_overrides[get_inventory_service] = lambda: inv_svc
    app.dependency_overrides[get_read_services] = lambda: InMemoryReadServices(event_svc, inv_svc)
    return app, factory, event_repo, section_repo, audit_log, outbox


def _event_payload(title: str = "Recital Test", city: str = "La Plata") -> dict:
    starts = (datetime.now(UTC) + timedelta(days=7)).isoformat()
    ends = (datetime.now(UTC) + timedelta(days=7, hours=3)).isoformat()
    return {
        "title": title,
        "description": "Evento de prueba",
        "category": "music",
        "starts_at": starts,
        "ends_at": ends,
        "venue": {"name": "Estadio", "address": "Av 25", "city": city},
        "participants": [{"name": "Banda Uno", "role": "headliner"}],
    }


@pytest.mark.asyncio
async def test_catalog_health_and_defense_in_depth():
    app, factory, *_ = build_test_catalog_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://catalog") as client:
        r_health = await client.get("/health")
        assert r_health.status_code == 200
        assert r_health.json() == {"status": "ok", "service": "catalog"}

        # X-User-* falsificado sin JWT -> 401
        r_spoof = await client.post(
            "/events",
            json=_event_payload(),
            headers={"X-User-Id": str(uuid4()), "X-User-Role": "admin", "X-Request-ID": "req-1"},
        )
        assert r_spoof.status_code == 401
        assert r_spoof.json()["error"]["code"] == "UNAUTHENTICATED"
        assert r_spoof.json()["error"]["request_id"] == "req-1"

        # Client autenticado -> 403 FORBIDDEN_ROLE
        client_token = factory.mint(sub=str(uuid4()), role="client")
        r_client = await client.post(
            "/events",
            json=_event_payload(),
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert r_client.status_code == 403
        assert r_client.json()["error"]["code"] == "FORBIDDEN_ROLE"


@pytest.mark.asyncio
async def test_catalog_cold_jwks_returns_503():
    app, factory, *_ = build_test_catalog_app(failing_jwks=True)
    token = factory.mint(sub=str(uuid4()), role="event_owner")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://catalog") as client:
        resp = await client.post(
            "/events",
            json=_event_payload(),
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "AUTH_UNAVAILABLE"


@pytest.mark.asyncio
async def test_catalog_crud_optional_auth_pagination_sections_and_seats():
    app, factory, *_ = build_test_catalog_app()
    owner_id = str(uuid4())
    owner_2_id = str(uuid4())
    owner_token = factory.mint(sub=owner_id, role="event_owner")
    owner_2_token = factory.mint(sub=owner_2_id, role="event_owner")
    admin_token = factory.mint(sub=str(uuid4()), role="admin")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://catalog") as client:
        # 1. Crear evento
        r_create = await client.post(
            "/events",
            json=_event_payload("Festival Plata", "La Plata"),
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_create.status_code == 201
        event_id = r_create.json()["id"]

        # 2. UUID malformado -> 422 VALIDATION_ERROR
        r_bad_uuid = await client.get("/events/not-a-uuid")
        assert r_bad_uuid.status_code == 422
        assert r_bad_uuid.json()["error"]["code"] == "VALIDATION_ERROR"

        # 3. Borrador oculto para anónimo (incluso con Authorization inválido) pero visible para owner/admin
        r_anon = await client.get(
            f"/events/{event_id}",
            headers={"Authorization": "Bearer invalid.jwt.token"},
        )
        assert r_anon.status_code == 404
        assert r_anon.json()["error"]["code"] == "EVENT_NOT_FOUND"

        r_owner_get = await client.get(
            f"/events/{event_id}",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_owner_get.status_code == 200
        assert r_owner_get.json()["status"] == "DRAFT"

        # 4. Agregar secciones NUMBERED y GENERAL + borrar una en DRAFT
        r_temp = await client.post(
            f"/events/{event_id}/sections",
            json={"name": "Borrar", "section_type": "GENERAL", "price_cents": 1000, "capacity": 10},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_temp.status_code == 201
        r_del = await client.delete(
            f"/events/{event_id}/sections/{r_temp.json()['id']}",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_del.status_code == 204

        r_num = await client.post(
            f"/events/{event_id}/sections",
            json={
                "name": "Platea",
                "section_type": "NUMBERED",
                "price_cents": 20000,
                "rows": [{"row_label": "A", "count": 3}, {"row_label": "B", "count": 3}],
            },
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_num.status_code == 201
        numbered_id = r_num.json()["id"]

        r_gen = await client.post(
            f"/events/{event_id}/sections",
            json={"name": "Campo", "section_type": "GENERAL", "price_cents": 10000, "capacity": 100},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_gen.status_code == 201
        general_id = r_gen.json()["id"]

        # 5. Ownership 403 para owner_2
        r_forbid = await client.patch(
            f"/events/{event_id}",
            json={"title": "Robado"},
            headers={"Authorization": f"Bearer {owner_2_token}"},
        )
        assert r_forbid.status_code == 403
        assert r_forbid.json()["error"]["code"] == "FORBIDDEN_OWNERSHIP"

        # 6. Publicar y consultar listado público con filtro case-insensitive + seats
        r_pub = await client.post(
            f"/events/{event_id}/publish",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_pub.status_code == 200

        r_list = await client.get("/events?city=la%20plata&page=1&page_size=10")
        assert r_list.status_code == 200
        assert r_list.json()["total"] == 1
        assert r_list.json()["items"][0]["id"] == event_id

        r_seats = await client.get(f"/events/{event_id}/sections/{numbered_id}/seats")
        assert r_seats.status_code == 200
        assert len(r_seats.json()) == 6

        r_gen_seats = await client.get(f"/events/{event_id}/sections/{general_id}/seats")
        assert r_gen_seats.status_code == 422
        assert r_gen_seats.json()["error"]["code"] == "SECTION_NOT_NUMBERED"

        # 7. DELETE en PUBLISHED -> 409 LAYOUT_IMMUTABLE
        r_del_pub = await client.delete(
            f"/events/{event_id}/sections/{numbered_id}",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_del_pub.status_code == 409
        assert r_del_pub.json()["error"]["code"] == "LAYOUT_IMMUTABLE"

        # 8. GET /events/mine para owner_2 (0) vs admin (1)
        r_mine_o2 = await client.get(
            "/events/mine?status=PUBLISHED",
            headers={"Authorization": f"Bearer {owner_2_token}"},
        )
        assert r_mine_o2.status_code == 200
        assert r_mine_o2.json()["total"] == 0

        r_mine_admin = await client.get(
            "/events/mine?status=PUBLISHED",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert r_mine_admin.status_code == 200
        assert r_mine_admin.json()["total"] == 1

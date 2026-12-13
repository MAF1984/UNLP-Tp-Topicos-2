"""Lecturas públicas de Catalog desde la caché (spec catalog-read-cache): detalle, listados y grilla de asientos."""

import json
import random
from uuid import uuid4

import pytest
from catalog.fakes import InMemoryReadServices
from catalog.fakes_cache import InMemoryCache
from catalog.test_catalog_api import _event_payload, build_test_catalog_app
from catalog_app.application.cache_ports import Bump
from catalog_app.application.event_service import EventService
from catalog_app.application.read_through import ReadThrough
from catalog_app.infrastructure.api.dependencies import (
    get_cache_settings,
    get_event_service,
    get_inventory_service,
    get_read_services,
    get_read_through,
)
from catalog_app.infrastructure.cache.config import CacheSettings
from httpx import ASGITransport, AsyncClient


class Env:
    def __init__(self):
        self.cache = InMemoryCache()
        self.app, self.jwt, *_ = build_test_catalog_app()
        read_through = ReadThrough(self.cache, jitter=0.0, clock=self.cache.clock, rng=random.Random(1))
        self.read_through = read_through
        self.app.dependency_overrides[get_read_through] = lambda: read_through
        self.app.dependency_overrides[get_cache_settings] = lambda: CacheSettings(enabled=True)
        services = InMemoryReadServices(
            self.app.dependency_overrides[get_event_service](), self.app.dependency_overrides[get_inventory_service]()
        )
        self.app.dependency_overrides[get_read_services] = lambda: services
        self.owner = {"Authorization": f"Bearer {self.jwt.mint(sub=str(uuid4()), role='event_owner')}"}
        self.client_headers = {"Authorization": f"Bearer {self.jwt.mint(sub=str(uuid4()), role='client')}"}

    def http(self) -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=self.app), base_url="http://catalog")


@pytest.fixture
def env():
    return Env()


async def create_event(env, client, *, title="Rock Fest", publish=True, rows=None) -> dict:
    created = await client.post("/events", json=_event_payload(title=title), headers=env.owner)
    assert created.status_code == 201
    event_id = created.json()["id"]
    sections = {}
    for name, row_specs in (rows or {"Platea": [("A", 3), ("B", 3)]}).items():
        resp = await client.post(
            f"/events/{event_id}/sections",
            json={"name": name, "section_type": "NUMBERED", "price_cents": 20000,
                  "rows": [{"row_label": label, "count": count} for label, count in row_specs]},
            headers=env.owner,
        )
        assert resp.status_code == 201
        sections[name] = resp.json()["id"]
    if publish:
        assert (await client.post(f"/events/{event_id}/publish", headers=env.owner)).status_code == 200
    return {"id": event_id, "sections": sections}


# --------------------------------------------------------------------------- detalle (4.1)
@pytest.mark.asyncio
async def test_detalle_publicado_miss_y_luego_hit_con_el_mismo_cuerpo_para_anonimo_y_cliente(env):
    async with env.http() as client:
        event = await create_event(env, client)
        first = await client.get(f"/events/{event['id']}")
        second = await client.get(f"/events/{event['id']}", headers=env.client_headers)

    assert (first.status_code, second.status_code) == (200, 200)
    assert (first.headers["X-Cache"], second.headers["X-Cache"]) == ("MISS", "HIT")
    assert first.json() == second.json() and first.json()["status"] == "PUBLISHED" and len(first.json()["sections"]) == 1


@pytest.mark.asyncio
async def test_el_detalle_cacheado_tiene_el_ttl_base_de_60_segundos(env):
    async with env.http() as client:
        event = await create_event(env, client)
        await client.get(f"/events/{event['id']}")

    stored = [s for s in env.cache.sets if s["key"] == f"catalog:event:{event['id']}"]
    assert [(s["ttl_s"], s["grace_s"]) for s in stored] == [(60, 30)]


@pytest.mark.asyncio
async def test_borrador_del_owner_es_bypass_y_el_anonimo_recibe_404(env):
    async with env.http() as client:
        event = await create_event(env, client, publish=False)
        first = await client.get(f"/events/{event['id']}", headers=env.owner)
        second = await client.get(f"/events/{event['id']}", headers=env.owner)
        anonymous = await client.get(f"/events/{event['id']}")

    assert [r.status_code for r in (first, second)] == [200, 200]
    assert [r.headers["X-Cache"] for r in (first, second)] == ["BYPASS", "BYPASS"]
    assert first.json()["status"] == "DRAFT"
    assert anonymous.status_code == 404 and anonymous.json()["error"]["code"] == "EVENT_NOT_FOUND"
    assert not [k for k in env.cache.data if k.startswith("catalog:event:")]  # un borrador nunca se guarda


@pytest.mark.asyncio
async def test_un_borrador_no_se_filtra_a_otro_solicitante_que_comparte_la_carga(env):
    """Si el owner y un anónimo piden a la vez, el anónimo no recibe el borrador (la carga compartida es anónima)."""
    import asyncio

    async with env.http() as client:
        event = await create_event(env, client, publish=False)
        owner_resp, anon_resp = await asyncio.gather(
            client.get(f"/events/{event['id']}", headers=env.owner), client.get(f"/events/{event['id']}")
        )

    assert owner_resp.status_code == 200 and anon_resp.status_code == 404


@pytest.mark.asyncio
async def test_evento_inexistente_responde_404_y_no_se_guarda(env):
    async with env.http() as client:
        first = await client.get(f"/events/{uuid4()}")
        second = await client.get(f"/events/{uuid4()}")

    assert (first.status_code, second.status_code) == (404, 404) and env.cache.data == {}


@pytest.mark.asyncio
async def test_si_la_generacion_cambia_durante_la_carga_no_se_repone_un_valor_viejo(env, monkeypatch):
    """Carrera lectura/invalidación (design D5): el resultado de la lectura anterior al cambio no se guarda."""
    async with env.http() as client:
        event = await create_event(env, client)
        original = EventService.get_event
        racy = {"armed": True}

        async def get_event_with_invalidation(self, **kwargs):
            result = await original(self, **kwargs)
            if racy["armed"]:  # llega una invalidación mientras la lectura ya consultó la base
                await env.cache.invalidate(bump=[Bump(f"catalog:event:{event['id']}:gen")])
            return result

        monkeypatch.setattr(EventService, "get_event", get_event_with_invalidation)
        first = await client.get(f"/events/{event['id']}")
        racy["armed"] = False
        second = await client.get(f"/events/{event['id']}")
        third = await client.get(f"/events/{event['id']}")

    assert first.status_code == 200 and first.headers["X-Cache"] == "MISS"  # a quien lo pidió se le entrega igual
    assert [r.headers["X-Cache"] for r in (second, third)] == ["MISS", "HIT"]  # recién ahora queda guardado
    assert env.cache.sets[0]["stored"] is False


# --------------------------------------------------------------------------- listados (4.2)
@pytest.mark.asyncio
async def test_listado_miss_y_hit_con_una_entrada_por_combinacion_de_filtros(env):
    async with env.http() as client:
        await create_event(env, client)
        a1 = await client.get("/events?category=music&page=1&page_size=10")
        a2 = await client.get("/events?category=music&page=1&page_size=10")
        b = await client.get("/events?category=theater&page=1&page_size=10")
        c = await client.get("/events?category=music&page=2&page_size=10")
        a3 = await client.get("/events?category=music&page=1&page_size=10")

    assert [r.headers["X-Cache"] for r in (a1, a2, b, c, a3)] == ["MISS", "HIT", "MISS", "MISS", "HIT"]
    assert a1.json() == a2.json() == a3.json() and a1.json()["total"] == 1 and b.json()["total"] == 0


@pytest.mark.asyncio
async def test_el_ttl_base_del_listado_es_de_30_segundos(env):
    async with env.http() as client:
        await client.get("/events")

    assert [(s["ttl_s"], s["grace_s"]) for s in env.cache.sets if s["key"].startswith("catalog:list:")] == [(30, 30)]


@pytest.mark.asyncio
async def test_subir_la_version_del_namespace_deja_obsoletas_todas_las_paginas(env):
    async with env.http() as client:
        await create_event(env, client)
        await client.get("/events?page=1")
        await client.get("/events?page=2")
        assert (await client.get("/events?page=1")).headers["X-Cache"] == "HIT"

        await create_event(env, client, title="Otro evento")
        await env.cache.invalidate(bump=[Bump("catalog:list:ns")])
        after = await client.get("/events?page=1")
        after_2 = await client.get("/events?page=2")

    assert after.headers["X-Cache"] == "MISS" and after_2.headers["X-Cache"] == "MISS"
    assert after.json()["total"] == 2  # se arma con los datos actuales de PostgreSQL


# --------------------------------------------------------------------------- grilla de asientos (4.4)
@pytest.mark.asyncio
async def test_grilla_de_asientos_miss_y_hit_con_los_mismos_asientos_y_una_entrada_por_seccion(env):
    async with env.http() as client:
        event = await create_event(env, client, rows={"Platea": [("A", 3), ("B", 3)], "Balcon": [("C", 2)]})
        platea, balcon = event["sections"]["Platea"], event["sections"]["Balcon"]
        first = await client.get(f"/events/{event['id']}/sections/{platea}/seats")
        second = await client.get(f"/events/{event['id']}/sections/{platea}/seats", headers=env.client_headers)
        other = await client.get(f"/events/{event['id']}/sections/{balcon}/seats")
        again = await client.get(f"/events/{event['id']}/sections/{platea}/seats")

    assert [r.headers["X-Cache"] for r in (first, second, other, again)] == ["MISS", "HIT", "MISS", "HIT"]
    assert first.json() == second.json() == again.json() and len(first.json()) == 6 and len(other.json()) == 2


@pytest.mark.asyncio
async def test_la_grilla_tiene_ttl_base_de_10_minutos_y_la_clave_lleva_la_generacion_de_asientos(env):
    async with env.http() as client:
        event = await create_event(env, client)
        section = event["sections"]["Platea"]
        await client.get(f"/events/{event['id']}/sections/{section}/seats")

    stored = [s for s in env.cache.sets if s["key"].startswith("catalog:seats:")]
    assert [(s["ttl_s"], s["grace_s"]) for s in stored] == [(600, 30)]
    assert stored[0]["key"] == f"catalog:seats:{event['id']}:0:{section}"


@pytest.mark.asyncio
async def test_la_grilla_de_un_borrador_es_bypass_y_no_se_guarda(env):
    async with env.http() as client:
        event = await create_event(env, client, publish=False)
        section = event["sections"]["Platea"]
        first = await client.get(f"/events/{event['id']}/sections/{section}/seats", headers=env.owner)
        second = await client.get(f"/events/{event['id']}/sections/{section}/seats", headers=env.owner)
        anonymous = await client.get(f"/events/{event['id']}/sections/{section}/seats")

    assert [r.headers["X-Cache"] for r in (first, second)] == ["BYPASS", "BYPASS"] and len(first.json()) == 6
    assert anonymous.status_code == 404
    assert not [k for k in env.cache.data if k.startswith("catalog:seats:")]


@pytest.mark.asyncio
async def test_seccion_inexistente_responde_404_y_no_se_guarda(env):
    async with env.http() as client:
        event = await create_event(env, client)
        resp = await client.get(f"/events/{event['id']}/sections/{uuid4()}/seats")

    assert resp.status_code == 404 and not [k for k in env.cache.data if k.startswith("catalog:seats:")]


@pytest.mark.asyncio
async def test_solo_la_generacion_de_asientos_invalida_la_grilla_no_la_del_detalle(env):
    async with env.http() as client:
        event = await create_event(env, client)
        section = event["sections"]["Platea"]
        path = f"/events/{event['id']}/sections/{section}/seats"
        await client.get(path)

        await env.cache.invalidate(delete=[f"catalog:event:{event['id']}"], bump=[Bump(f"catalog:event:{event['id']}:gen")])
        assert (await client.get(path)).headers["X-Cache"] == "HIT"  # updated / capacity_changed no la tocan

        await env.cache.invalidate(bump=[Bump(f"catalog:event:{event['id']}:seats-gen")])
        assert (await client.get(path)).headers["X-Cache"] == "MISS"  # cancelled sí


# --------------------------------------------------------------------------- lo que no se cachea (4.5)
@pytest.mark.asyncio
async def test_events_mine_no_toca_la_cache_compartida(env):
    async with env.http() as client:
        await create_event(env, client)
        before = env.cache.get_calls
        sets_before = len(env.cache.sets)
        resp = await client.get("/events/mine", headers=env.owner)

    assert resp.status_code == 200 and "X-Cache" not in resp.headers
    assert env.cache.get_calls == before and len(env.cache.sets) == sets_before


@pytest.mark.asyncio
async def test_la_respuesta_cacheada_es_identica_a_la_de_postgresql(env):
    """El cuerpo del HIT coincide con el de una lectura sin caché (misma forma que EventDetailResponse)."""
    async with env.http() as client:
        event = await create_event(env, client)
        cached = await client.get(f"/events/{event['id']}")
        env.cache.unavailable = True  # fuerza la lectura directa
        direct = await client.get(f"/events/{event['id']}")

    assert direct.headers["X-Cache"] == "BYPASS" and cached.json() == direct.json()
    assert set(json.loads(cached.text)) >= {"id", "title", "status", "sections", "venue"}


@pytest.mark.asyncio
async def test_con_la_cache_caida_el_detalle_el_listado_y_la_grilla_responden_200(env):
    async with env.http() as client:
        event = await create_event(env, client)
        env.cache.unavailable = True
        section = event["sections"]["Platea"]
        responses = [
            await client.get(f"/events/{event['id']}"),
            await client.get("/events"),
            await client.get(f"/events/{event['id']}/sections/{section}/seats"),
        ]

    assert [r.status_code for r in responses] == [200, 200, 200]
    assert [r.headers["X-Cache"] for r in responses] == ["BYPASS", "BYPASS", "BYPASS"]

"""Tests de recomendaciones y preferencias en ByteTicket Web (change 08-recommendations-service)."""

from web_app.errors import ApiError


def _catalog_payload():
    return {
        "items": [
            {
                "id": "ev-1",
                "title": "Concierto Acústico",
                "category": "Infantil",
                "starts_at": "2026-12-20T20:00:00+00:00",
                "venue": {"city": "La Plata"},
            }
        ],
        "total": 1,
        "page_size": 20,
    }


def test_home_shows_semantic_box_and_recommendations_with_motivo(client, fake_gateway):
    fake_gateway.responses["list_events"] = _catalog_payload()
    fake_gateway.responses["get_recommendations"] = {
        "items": [
            {
                "event_id": "ev-1",
                "title": "Concierto Acústico",
                "category": "Infantil",
                "venue_city": "La Plata",
                "starts_at": "2026-12-20T20:00:00+00:00",
                "motivo": "Ideal para ir tranquilo con chicos en La Plata.",
                "afinidad": 0.94,
            }
        ],
        "personalized": False,
        "degraded": False,
        "strategy": "rag_llm",
    }

    resp = client.get("/?q=algo+tranqui+con+chicos")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "¿Qué tenés ganas de hacer?" in html
    assert "Recomendados para vos" in html
    assert "Ideal para ir tranquilo con chicos en La Plata." in html
    assert fake_gateway.calls_to("get_recommendations")[0]["q"] == "algo tranqui con chicos"


def test_home_degrades_gracefully_when_recommendation_service_is_down(client, fake_gateway):
    fake_gateway.responses["list_events"] = _catalog_payload()
    fake_gateway.responses["get_recommendations"] = ApiError(
        status=504, code="UPSTREAM_TIMEOUT", message="Recommendation timeout", request_id="req-reco-timeout"
    )

    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Concierto Acústico" in html
    assert "Recomendados para vos" not in html


def test_authenticated_client_can_toggle_personalization_and_clear_history(client, fake_gateway, sign_in):
    sign_in(client, role="client")
    fake_gateway.responses["list_events"] = _catalog_payload()
    fake_gateway.responses["update_recommendation_preferences"] = {
        "user_id": "u-1",
        "personalization_enabled": False,
        "updated_at": "2026-12-12T18:00:00+00:00",
    }
    fake_gateway.responses["delete_recommendation_history"] = {"user_id": "u-1", "deleted_purchases": 2}

    r_pref = client.post("/recommendations/preferences", data={"personalization_enabled": "false"})
    assert r_pref.status_code == 302
    assert fake_gateway.calls_to("update_recommendation_preferences") == [{"personalization_enabled": False}]

    r_del = client.post("/recommendations/preferences/history/delete")
    assert r_del.status_code == 302
    assert len(fake_gateway.calls_to("delete_recommendation_history")) == 1

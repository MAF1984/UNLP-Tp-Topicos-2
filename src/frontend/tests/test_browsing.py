"""Catálogo público: listado, detalle, secciones y mapa de asientos (spec web-event-browsing)."""

import re

import pytest

from web_app.errors import ApiError
from web_app.formatting import format_money, format_utc

EVENT_ID = "11111111-1111-4111-8111-111111111111"
SECTION_NUM = "33333333-3333-4333-8333-333333333333"
SECTION_GEN = "44444444-4444-4444-8444-444444444444"


def _event(n=1, **extra):
    base = {
        "id": f"00000000-0000-4000-8000-{n:012d}",
        "owner_id": "22222222-2222-4222-8222-222222222222",
        "title": f"Evento {n}",
        "description": "Descripción del evento",
        "category": "Música",
        "status": "PUBLISHED",
        "starts_at": "2026-12-01T20:00:00Z",
        "ends_at": "2026-12-01T23:00:00Z",
        "venue": {"name": "Teatro Coliseo", "address": "Calle 1 N° 100", "city": "La Plata"},
        "participants": [],
    }
    return {**base, **extra}


def _page(total, page=1, size=20, **extra):
    shown = max(0, min(size, total - (page - 1) * size))
    return {"items": [_event(i + 1, **extra) for i in range(shown)], "total": total, "page": page, "page_size": size}


def _listados(fake_gateway):
    """Llamadas del listado mostrado; las de las opciones de filtro piden páginas de 100."""
    return [c for c in fake_gateway.calls_to("list_events") if c["page_size"] == 20]


def _html(resp):
    return resp.get_data(as_text=True)


# --- Listado ---


def test_listado_con_paginacion(client, fake_gateway):
    """GIVEN 25 eventos y page_size 20 WHEN un visitante abre el listado THEN 20 eventos y enlace a la siguiente."""
    fake_gateway.responses["list_events"] = _page(25)
    resp = client.get("/")
    html = _html(resp)
    assert resp.status_code == 200
    assert html.count("<article") == 20
    assert "Evento 1<" in html and "Evento 20<" in html
    assert "La Plata" in html and "Música" in html
    assert "01/12/2026 20:00 UTC" in html
    assert 'href="/?page=2"' in html
    assert "Anterior" not in html
    assert _listados(fake_gateway) == [{"page": 1, "page_size": 20, "category": None, "city": None}]


def test_segunda_pagina_tiene_anterior_y_no_tiene_siguiente(client, fake_gateway):
    fake_gateway.responses["list_events"] = _page(25, page=2)
    html = _html(client.get("/?page=2"))
    assert html.count("<article") == 5
    assert 'href="/?page=1"' in html
    assert "Siguiente" not in html
    assert fake_gateway.calls_to("list_events")[0]["page"] == 2


@pytest.mark.parametrize("valor", ["abc", "0", "-2", "", "1.5", "99999999999999999999"])
def test_una_pagina_invalida_se_trata_como_la_primera(client, fake_gateway, valor):
    fake_gateway.responses["list_events"] = _page(3)
    assert client.get(f"/?page={valor}").status_code == 200
    assert fake_gateway.calls_to("list_events")[0]["page"] == 1


def test_filtro_por_ciudad_llega_al_gateway_y_se_conserva_en_los_enlaces(client, fake_gateway):
    """WHEN el visitante filtra por ciudad THEN la llamada lleva el parámetro city y los enlaces lo conservan."""
    fake_gateway.responses["list_events"] = _page(45)
    html = _html(client.get("/?city=La+Plata&category=M%C3%BAsica"))
    assert _listados(fake_gateway) == [{"page": 1, "page_size": 20, "category": "Música", "city": "La Plata"}]
    assert 'value="La Plata"' in html
    siguiente = re.search(r'href="(/\?[^"]*page=2[^"]*)"', html).group(1).replace("&amp;", "&")
    assert "city=La+Plata" in siguiente and "category=M%C3%BAsica" in siguiente


def test_los_filtros_vacios_no_se_envian(client, fake_gateway):
    fake_gateway.responses["list_events"] = _page(1)
    client.get("/?city=&category=%20")
    assert fake_gateway.calls_to("list_events")[0]["city"] is None
    assert fake_gateway.calls_to("list_events")[0]["category"] is None


def test_listado_vacio_muestra_un_mensaje(client, fake_gateway):
    """GIVEN un filtro sin coincidencias WHEN el Gateway devuelve items vacío THEN avisa que no hay eventos."""
    fake_gateway.responses["list_events"] = {"items": [], "total": 0, "page": 1, "page_size": 20}
    html = _html(client.get("/?city=Nunca"))
    assert "No hay eventos" in html
    assert "<article" not in html


def test_gateway_inalcanzable_en_el_listado_da_503_con_request_id(client, fake_gateway):
    """GIVEN un Gateway que rechaza la conexión WHEN se abre el listado THEN página 503 con el request_id."""
    fake_gateway.responses["list_events"] = ApiError(503, "UPSTREAM_UNAVAILABLE", "caído", "r")
    resp = client.get("/", headers={"X-Request-ID": "rid-listado"})
    assert resp.status_code == 503
    assert "rid-listado" in _html(resp)
    assert "no está disponible" in _html(resp)


def test_el_listado_es_publico_y_no_pide_sesion(client, fake_gateway):
    fake_gateway.responses["list_events"] = _page(1)
    assert client.get("/").status_code == 200


def test_listado_con_marca_en_titulo_y_encabezado(client, fake_gateway):
    """El título termina en ByteTicket y el encabezado lo muestra (diferido desde la tarea 1.2)."""
    fake_gateway.responses["list_events"] = _page(1)
    html = _html(client.get("/"))
    assert re.search(r"<title>[^<]*ByteTicket</title>", html)
    assert re.search(r"<header>.*ByteTicket.*</header>", html, re.DOTALL)


def test_el_html_de_un_titulo_se_escapa(client, fake_gateway):
    fake_gateway.responses["list_events"] = {
        "items": [_event(1, title="<script>alert(1)</script>")],
        "total": 1,
        "page": 1,
        "page_size": 20,
    }
    html = _html(client.get("/"))
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_cada_evento_enlaza_a_su_detalle(client, fake_gateway):
    fake_gateway.responses["list_events"] = _page(1)
    assert 'href="/events/00000000-0000-4000-8000-000000000001"' in _html(client.get("/"))


# --- Detalle ---


def _mixed_event(**extra):
    campos = {
        "id": EVENT_ID,
        "participants": [{"name": "Banda X", "role": "Músico"}],
        "sections": [
            {
                "id": SECTION_NUM, "event_id": EVENT_ID, "name": "Platea Baja", "section_type": "NUMBERED",
                "price_cents": 1500000, "currency": "ARS", "capacity": 10, "max_per_order": 6,
            },
            {
                "id": SECTION_GEN, "event_id": EVENT_ID, "name": "Campo", "section_type": "GENERAL",
                "price_cents": 500000, "currency": "ARS", "capacity": 500, "max_per_order": 8,
            },
        ],
    }
    return _event(1, **{**campos, **extra})


def _seats(rows=("B", "A"), per_row=5):
    # Desordenados a propósito: la web debe ordenarlos por fila y número.
    return [
        {"id": f"a0000000-0000-4000-8000-{i:012d}", "section_id": SECTION_NUM, "row_label": row,
         "seat_number": number, "coord_x": number, "coord_y": 1}
        for i, (row, number) in enumerate(((r, n) for r in rows for n in range(per_row, 0, -1)), start=1)
    ]


@pytest.fixture
def detalle(fake_gateway):
    fake_gateway.responses["get_event"] = _mixed_event()
    fake_gateway.responses["list_seats"] = _seats()
    return fake_gateway


def test_detalle_de_un_evento_mixto_muestra_los_precios_formateados(client, detalle):
    """GIVEN secciones de 1500000 y 500000 centavos en ARS WHEN se abre el detalle THEN 15.000,00 y 5.000,00."""
    html = _html(client.get(f"/events/{EVENT_ID}"))
    assert "15.000,00" in html and "5.000,00" in html
    assert html.count("ARS") >= 2
    assert "Platea Baja" in html and "Campo" in html


def test_detalle_muestra_descripcion_sede_participantes_y_fechas_utc(client, detalle):
    html = _html(client.get(f"/events/{EVENT_ID}"))
    assert "Descripción del evento" in html
    assert "Teatro Coliseo" in html and "Calle 1 N° 100" in html and "La Plata" in html
    assert "Banda X" in html and "Músico" in html
    assert "01/12/2026 20:00 UTC" in html and "01/12/2026 23:00 UTC" in html


def test_el_mapa_agrupa_por_fila_y_ordena_los_asientos(client, detalle):
    """GIVEN las filas A y B de 5 asientos (desordenadas) WHEN se abre el detalle THEN A1..A5 y luego B1..B5."""
    html = _html(client.get(f"/events/{EVENT_ID}"))
    etiquetas = re.findall(r'data-seat="([A-Z]\d+)"', html)
    assert etiquetas == [f"A{n}" for n in range(1, 6)] + [f"B{n}" for n in range(1, 6)]
    assert html.count('data-row="A"') == 1 and html.count('data-row="B"') == 1


def test_la_zona_general_se_muestra_con_capacidad_y_sin_asientos(client, detalle):
    html = _html(client.get(f"/events/{EVENT_ID}"))
    assert "Capacidad: 500" in html
    zona = html[html.index("Campo"):]
    assert "data-seat" not in zona


def test_solo_se_piden_los_asientos_de_las_secciones_numeradas(client, detalle):
    client.get(f"/events/{EVENT_ID}")
    assert detalle.calls_to("list_seats") == [{"event_id": EVENT_ID, "section_id": SECTION_NUM}]


def test_el_detalle_avisa_que_la_disponibilidad_se_confirma_al_retener(client, detalle):
    """WHEN la web muestra el mapa o las zonas THEN avisa que la disponibilidad se confirma al retener."""
    assert "disponibilidad se confirma al retener" in _html(client.get(f"/events/{EVENT_ID}")).lower()


def test_el_detalle_no_muestra_ocupacion(client, detalle):
    html = _html(client.get(f"/events/{EVENT_ID}")).lower()
    for palabra in ("ocupado", "agotado", "disponible:", "sold"):
        assert palabra not in html


def test_detalle_con_marca_en_titulo_y_encabezado(client, detalle):
    html = _html(client.get(f"/events/{EVENT_ID}"))
    assert re.search(r"<title>[^<]*ByteTicket</title>", html)
    assert re.search(r"<header>.*ByteTicket.*</header>", html, re.DOTALL)


@pytest.mark.parametrize("estado", [404, 422])
def test_detalle_inexistente_o_con_id_invalido_muestra_no_encontrado_con_request_id(client, fake_gateway, estado):
    fake_gateway.responses["get_event"] = ApiError(estado, "EVENT_NOT_FOUND", "no existe", "r")
    resp = client.get(f"/events/{EVENT_ID}", headers={"X-Request-ID": "rid-detalle"})
    assert resp.status_code == 404
    assert "Evento no encontrado" in _html(resp)
    assert "rid-detalle" in _html(resp)


def test_un_borrador_propio_se_marca_como_borrador(client, fake_gateway):
    fake_gateway.responses["get_event"] = _mixed_event(status="DRAFT")
    fake_gateway.responses["list_seats"] = _seats()
    assert "Borrador" in _html(client.get(f"/events/{EVENT_ID}"))


def test_un_evento_cancelado_se_marca_como_cancelado(client, fake_gateway):
    fake_gateway.responses["get_event"] = _mixed_event(status="CANCELLED")
    fake_gateway.responses["list_seats"] = _seats()
    assert "Cancelado" in _html(client.get(f"/events/{EVENT_ID}"))


def test_el_html_de_la_descripcion_y_de_los_participantes_se_escapa(client, fake_gateway):
    fake_gateway.responses["get_event"] = _mixed_event(
        description="<img src=x onerror=alert(1)>", participants=[{"name": "<b>X</b>", "role": "<i>r</i>"}]
    )
    fake_gateway.responses["list_seats"] = _seats()
    html = _html(client.get(f"/events/{EVENT_ID}"))
    assert "<img src=x" not in html and "<b>X</b>" not in html and "<i>r</i>" not in html


def test_un_error_al_pedir_los_asientos_no_se_oculta(client, fake_gateway):
    fake_gateway.responses["get_event"] = _mixed_event()
    fake_gateway.responses["list_seats"] = ApiError(503, "UPSTREAM_UNAVAILABLE", "caído", "r")
    assert client.get(f"/events/{EVENT_ID}").status_code == 503


# --- Recursos de CDN ---


def test_pico_y_htmx_se_cargan_con_version_exacta_e_integridad(client, fake_gateway):
    """Versión exacta (sin latest ni rangos) y atributo integrity con crossorigin en cada recurso de CDN."""
    fake_gateway.responses["list_events"] = _page(0)
    html = _html(client.get("/"))
    recursos = re.findall(r'<(?:link|script)[^>]+(?:href|src)="(https://[^"]+)"[^>]*>', html)
    assert len(recursos) == 2
    for tag in re.findall(r'<(?:link|script)[^>]+(?:href|src)="https://[^"]+"[^>]*>', html):
        assert re.search(r"@\d+\.\d+\.\d+/", tag), tag
        assert re.search(r'integrity="sha384-[A-Za-z0-9+/]{64}"', tag), tag
        assert 'crossorigin="anonymous"' in tag, tag
    assert any("pico" in r for r in recursos) and any("htmx" in r for r in recursos)
    assert "latest" not in html


# --- Formato ---


@pytest.mark.parametrize(
    ("centavos", "esperado"),
    [(0, "0,00"), (1, "0,01"), (99, "0,99"), (100, "1,00"), (1500000, "15.000,00"), (123456789, "1.234.567,89")],
)
def test_format_money_usa_decimal_y_formato_es_ar(centavos, esperado):
    assert format_money(centavos, "ARS") == f"{esperado} ARS"


def test_format_money_tolera_valores_raros():
    assert format_money(None, "ARS") == "-"
    assert format_money("no-numero", "ARS") == "-"
    assert format_money(150, None) == "1,50"


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [
        ("2026-12-01T20:00:00Z", "01/12/2026 20:00 UTC"),
        ("2026-12-01T20:00:00+00:00", "01/12/2026 20:00 UTC"),
        ("2026-12-01T17:00:00-03:00", "01/12/2026 20:00 UTC"),
        ("2026-12-01T20:00:00", "01/12/2026 20:00 UTC"),
    ],
)
def test_format_utc_normaliza_a_utc(valor, esperado):
    assert format_utc(valor) == esperado


@pytest.mark.parametrize("valor", [None, "", "ayer", 12345])
def test_format_utc_no_falla_con_valores_invalidos(valor):
    assert format_utc(valor) == (str(valor) if valor else "-")


# --- Búsqueda multicriterio FTS y disponibilidad real (16-web-experience-v2) ---


def test_busqueda_multicriterio_usa_get_events_search_y_conserva_filtros(client, fake_gateway):
    fake_gateway.responses["search_events"] = {
        "items": [_event(1, title="Noche de Jazz", requires_queue=True)],
        "total": 25,
        "page": 1,
        "page_size": 20,
    }
    resp = client.get("/?search_q=jazz&city=La+Plata&sort=date")
    assert resp.status_code == 200
    html = _html(resp)
    assert "Noche de Jazz" in html
    assert "Sala de espera" in html
    assert "search_q=jazz" in html
    assert fake_gateway.calls_to("search_events") == [
        {
            "q": "jazz",
            "category": None,
            "city": "La Plata",
            "date_from": None,
            "date_to": None,
            "sort": "date",
            "page": 1,
            "page_size": 20,
        }
    ]
    assert _listados(fake_gateway) == []


def test_detalle_muestra_asientos_ocupados_deshabilitados_y_cupo_real_de_zonas(client, detalle, sign_in):
    sign_in(client, role="client")
    seats = _seats()
    seat_a2 = next(s["id"] for s in seats if s["row_label"] == "A" and s["seat_number"] == 2)
    detalle.responses["get_availability"] = {
        "event_id": EVENT_ID,
        "status": "ON_SALE",
        "sections": [
            {
                "section_id": SECTION_NUM,
                "type": "NUMBERED",
                "capacity": 10,
                "available": 9,
                "unavailable_seat_ids": [seat_a2],
            },
            {
                "section_id": SECTION_GEN,
                "type": "GENERAL",
                "capacity": 500,
                "available": 4,
            },
        ],
    }
    resp = client.get(f"/events/{EVENT_ID}")
    assert resp.status_code == 200
    html = _html(resp)
    assert f'value="{seat_a2}" disabled' in html or f'value="{seat_a2}"' in html and "disabled" in html
    assert 'data-unavailable="true"' in html
    assert "4 / 500" in html
    assert 'max="4"' in html


def test_detalle_degrada_silenciosamente_si_disponibilidad_falla(client, detalle):
    detalle.responses["get_availability"] = ApiError(503, "UPSTREAM_UNAVAILABLE", "down", "rid-av")
    resp = client.get(f"/events/{EVENT_ID}")
    assert resp.status_code == 200
    assert "disponibilidad se confirma al retener" in _html(resp).lower()


def test_hoja_de_estilos_propia_se_sirve_y_esta_enlazada_en_la_home(client, fake_gateway):
    fake_gateway.responses["list_events"] = {"items": [], "total": 0, "page": 1, "page_size": 20}
    home = client.get("/")
    html = _html(home)
    assert "/static/styles.css" in html
    assert '<option value="">Todas</option>' in html
    assert '<aside class="reco-sidebar' in html
    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["Content-Type"]
    assert "public" in css.headers["Cache-Control"]


# --- Opciones de los filtros (change 17) ---


def _catalogo(**filtros_ignorados):
    """120 eventos; `Salta`/`Circo` solo existen en la segunda página de 100."""
    eventos = [_event(i) for i in range(1, 121)]
    eventos[-1] = _event(120, category="Circo", venue={"name": "Sala", "address": "Calle 2", "city": "Salta"})

    def listar(page=1, page_size=20, category=None, city=None):
        inicio = (page - 1) * page_size
        return {"items": eventos[inicio : inicio + page_size], "total": 120, "page": page, "page_size": page_size}

    return listar


@pytest.mark.parametrize("url", ["/", "/?city=La+Plata", "/?page=2"])
def test_los_desplegables_incluyen_valores_de_todos_los_eventos(client, fake_gateway, url):
    fake_gateway.responses["list_events"] = _catalogo()
    resp = client.get(url)
    assert resp.status_code == 200
    assert 'value="Salta"' in _html(resp) and 'value="Circo"' in _html(resp)


def test_las_opciones_recorren_como_maximo_diez_paginas(client, fake_gateway):
    fake_gateway.responses["list_events"] = _page(5000, size=100)
    assert client.get("/").status_code == 200
    assert len([c for c in fake_gateway.calls_to("list_events") if c["page_size"] == 100]) == 10


def test_si_falla_la_consulta_de_opciones_la_home_responde_igual(client, fake_gateway):
    def listar(page=1, page_size=20, category=None, city=None):
        if page_size == 100:
            raise ApiError(503, "UNAVAILABLE", "catálogo caído", "req-1")
        return _page(25)

    fake_gateway.responses["list_events"] = listar
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'value="CABA"' in _html(resp) and 'value="La Plata"' in _html(resp)

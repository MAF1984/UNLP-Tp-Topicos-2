"""Carga idempotente de 40 eventos ficticios variados vía API Gateway para demos y pruebas.

Solo usa la biblioteca estándar de Python. Se ejecuta automáticamente al levantar el stack con
`scripts/setup.sh` (macOS/Linux) o `scripts\\setup.bat` (Windows), salvo que se pase `--no-seed`.
"""

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta

GATEWAY = os.getenv("GATEWAY_URL", "http://localhost:8000").rstrip("/")
OWNER_EMAIL = os.getenv("DEMO_OWNER_EMAIL", "demo-owner@byteticket.local")
OWNER_PASSWORD = os.getenv("DEMO_OWNER_PASSWORD", "DemoOwner123!")

DEMO_EVENTS = [
    {
        "title": "Concierto Acústico Familiar en el Bosque",
        "description": (
            "Show tranquilo al aire libre ideal para ir con chicos el sábado a la tarde, "
            "canciones acústicas y juegos."
        ),
        "category": "Infantil",
        "days_ahead": 5,
        "venue": {"name": "Anfiteatro del Bosque", "address": "Paseo del Bosque s/n", "city": "La Plata"},
        "participants": [{"name": "Los Pajaritos Acústicos", "role": "ARTIST"}],
        "price_cents": 120000,
    },
    {
        "title": "Noche de Jazz Íntimo en San Telmo",
        "description": "Cuarteto de jazz clásico y bossa nova con sonido acústico en sala pequeña.",
        "category": "Jazz",
        "days_ahead": 7,
        "venue": {"name": "Club de Jazz Porteño", "address": "Defensa 850", "city": "CABA"},
        "participants": [{"name": "Cuarteto Sur", "role": "ARTIST"}, {"name": "Sofía Méndez", "role": "GUEST"}],
        "price_cents": 220000,
    },
    {
        "title": "Festival Rock Nocturno Estadio Único",
        "description": "Recital de rock nacional y guitarras potentes en estadio con tres bandas invitadas.",
        "category": "Rock",
        "days_ahead": 10,
        "venue": {"name": "Estadio Único", "address": "Av. 25 y 532", "city": "La Plata"},
        "participants": [{"name": "La Ruta 2", "role": "HEADLINER"}, {"name": "Estación Sur", "role": "SUPPORT"}],
        "price_cents": 350000,
    },
    {
        "title": "Stand-Up de Viernes: Humor Cotidiano",
        "description": "Noche de comedia y monólogos para reírse con amigos después de la oficina.",
        "category": "Comedia",
        "days_ahead": 6,
        "venue": {"name": "Teatro La Comedia", "address": "Av. Corrientes 1420", "city": "CABA"},
        "participants": [{"name": "Martín Ríos", "role": "COMEDIAN"}, {"name": "Carla Vera", "role": "COMEDIAN"}],
        "price_cents": 180000,
    },
    {
        "title": "Obra de Teatro Clásico: La Casa de Bernarda",
        "description": "Puesta teatral contemporánea con elenco estable en sala histórica.",
        "category": "Teatro",
        "days_ahead": 12,
        "venue": {"name": "Teatro Argentino", "address": "Calle 51 entre 9 y 10", "city": "La Plata"},
        "participants": [{"name": "Elenco Provincial", "role": "CAST"}],
        "price_cents": 200000,
    },
    {
        "title": "Títeres y Magia para Toda la Familia",
        "description": "Espectáculo infantil interactivo de magia, títeres y música suave para niños y padres.",
        "category": "Infantil",
        "days_ahead": 8,
        "venue": {"name": "Centro Cultural Islas Malvinas", "address": "Calle 19 y 51", "city": "La Plata"},
        "participants": [{"name": "Compañía Chispa", "role": "PERFORMER"}],
        "price_cents": 95000,
    },
    {
        "title": "Sinfónica al Atardecer: Beethoven y Piazzolla",
        "description": "Orquesta sinfónica interpretando piezas clásicas y tango de cámara.",
        "category": "Musica",
        "days_ahead": 15,
        "venue": {"name": "Auditorio Nacional", "address": "Sarmiento 151", "city": "CABA"},
        "participants": [{"name": "Orquesta Metropolitana", "role": "ORCHESTRA"}],
        "price_cents": 280000,
    },
    {
        "title": "Final Torneo Regional de Básquet",
        "description": "Partido decisivo del campeonato regional con hinchada local y visitante.",
        "category": "Deportes",
        "days_ahead": 9,
        "venue": {"name": "Polideportivo Municipal", "address": "Av. Sabattini 2200", "city": "Córdoba"},
        "participants": [{"name": "Atenas Córdoba", "role": "TEAM"}, {"name": "Instituto Central", "role": "TEAM"}],
        "price_cents": 150000,
    },
    {
        "title": "Sunset Electrónica frente al Río",
        "description": "DJ sets de house melódico y música electrónica al aire libre desde la tarde.",
        "category": "Electronica",
        "days_ahead": 14,
        "venue": {"name": "Costanera Norte Park", "address": "Av. Costanera 3400", "city": "Rosario"},
        "participants": [{"name": "DJ Luna", "role": "DJ"}, {"name": "Norte Sound", "role": "DJ"}],
        "price_cents": 300000,
    },
    {
        "title": "Peña Folclórica y Guitarras Criollas",
        "description": "Encuentro tranquilo de música folclórica, zambas y chacareras con artistas invitados.",
        "category": "Folclore",
        "days_ahead": 11,
        "venue": {"name": "Patio Cultural", "address": "Bv. San Juan 600", "city": "Córdoba"},
        "participants": [{"name": "Dúo Sierra", "role": "ARTIST"}],
        "price_cents": 140000,
    },
    {
        "title": "Milonga y Orquesta de Tango en Vivo",
        "description": "Noche de tango tradicional con orquesta típica y pista abierta para bailar en pareja.",
        "category": "Tango",
        "days_ahead": 13,
        "venue": {"name": "Salón Canning", "address": "Av. Scalabrini Ortiz 1331", "city": "CABA"},
        "participants": [{"name": "Orquesta El Firulete", "role": "ORCHESTRA"}],
        "price_cents": 210000,
    },
    {
        "title": "Cine Bajo las Estrellas: Clásicos de Animación",
        "description": "Proyección familiar al aire libre de películas animadas con mantas y pochoclos para chicos.",
        "category": "Infantil",
        "days_ahead": 16,
        "venue": {"name": "Parque Saavedra", "address": "Calle 12 y 66", "city": "La Plata"},
        "participants": [{"name": "Ciclo Cine Parque", "role": "HOST"}],
        "price_cents": 75000,
    },
    {
        "title": "Festival Indie Acústico de Otoño",
        "description": (
            "Bandas independientes y cantautores en formato acústico desenchufado "
            "para pasar una tarde tranquila."
        ),
        "category": "Musica",
        "days_ahead": 17,
        "venue": {"name": "Ciudad Cultural Konex", "address": "Sarmiento 3131", "city": "CABA"},
        "participants": [{"name": "Luz de Patio", "role": "ARTIST"}, {"name": "Brisa Urbana", "role": "ARTIST"}],
        "price_cents": 195000,
    },
    {
        "title": "Noche de Heavy Metal y Thrash",
        "description": "Recital extremo con doble bombo, riffs pesados y bandas de metal underground.",
        "category": "Rock",
        "days_ahead": 18,
        "venue": {"name": "Teatro Flores", "address": "Av. Rivadavia 7806", "city": "CABA"},
        "participants": [
            {"name": "Acero del Sur", "role": "HEADLINER"},
            {"name": "Tormenta Eléctrica", "role": "SUPPORT"},
        ],
        "price_cents": 290000,
    },
    {
        "title": "Comedia Musical: Sueños en Broadway",
        "description": "Gran producción con canto, baile en vivo y orquesta para disfrutar en familia o pareja.",
        "category": "Teatro",
        "days_ahead": 19,
        "venue": {"name": "Teatro Ópera", "address": "Av. Corrientes 860", "city": "CABA"},
        "participants": [{"name": "Compañía Lírica del Plata", "role": "CAST"}],
        "price_cents": 340000,
    },
    {
        "title": "Feria Gastronómica y Cata de Vinos",
        "description": "Recorrido de bodegas, quesos artesanales y música chill en vivo al atardecer.",
        "category": "Gastronomia",
        "days_ahead": 20,
        "venue": {"name": "Bodega Urbana", "address": "Av. Emilio Civit 420", "city": "Mendoza"},
        "participants": [{"name": "Chef Laura Gómez", "role": "CHEF"}, {"name": "Trío Lounge", "role": "ARTIST"}],
        "price_cents": 260000,
    },
    {
        "title": "Torneo Abierto de Tenis Exhibición",
        "description": "Partido exhibición de tenis profesional en cancha central con clínica previa para juveniles.",
        "category": "Deportes",
        "days_ahead": 21,
        "venue": {"name": "Lawn Tennis Club", "address": "Olleros 1510", "city": "CABA"},
        "participants": [{"name": "Lucas Fernández", "role": "PLAYER"}, {"name": "Mateo Álvarez", "role": "PLAYER"}],
        "price_cents": 240000,
    },
    {
        "title": "Noche Urbana: Trap y Freestyle Arena",
        "description": "Batallas de freestyle, hip hop y shows de música urbana con escenario 360.",
        "category": "Urbano",
        "days_ahead": 22,
        "venue": {"name": "Movistar Arena", "address": "Humboldt 450", "city": "CABA"},
        "participants": [{"name": "Krono MC", "role": "HEADLINER"}, {"name": "Valkiria Flow", "role": "GUEST"}],
        "price_cents": 380000,
    },
    {
        "title": "Taller Creativo de Robótica y Ciencia para Niños",
        "description": "Jornada educativa y divertida con experimentos, legos y pequeños robots para ir con chicos.",
        "category": "Infantil",
        "days_ahead": 23,
        "venue": {"name": "República de los Niños", "address": "Camino Gral. Belgrano y 500", "city": "La Plata"},
        "participants": [{"name": "Club Ciencia Kids", "role": "HOST"}],
        "price_cents": 85000,
    },
    {
        "title": "Improvisación Teatral con el Público",
        "description": (
            "Show dinámico de humor e improvisación donde los espectadores "
            "eligen las escenas en el momento."
        ),
        "category": "Comedia",
        "days_ahead": 24,
        "venue": {"name": "Sala Lavardén", "address": "Mendoza 1085", "city": "Rosario"},
        "participants": [{"name": "Grupo Sin Guion", "role": "COMEDIAN"}],
        "price_cents": 160000,
    },
    {
        "title": "Gira Mundial Pop Stadium: Luces del Sur",
        "description": (
            "Mega recital internacional con puesta audiovisual 360, bailarines y "
            "alta demanda de entradas en estadio."
        ),
        "category": "Musica",
        "days_ahead": 25,
        "venue": {"name": "Estadio Monumental", "address": "Av. Pres. Figueroa Alcorta 7597", "city": "CABA"},
        "participants": [{"name": "Valeria Solís", "role": "HEADLINER"}, {"name": "Nébula Pop", "role": "SUPPORT"}],
        "price_cents": 520000,
        "requires_queue": True,
    },
    {
        "title": "Clásico del Fútbol Argentino: Copa de Verano",
        "description": "Encuentro masivo entre los dos grandes rivales con tribunas colmadas y operativo especial.",
        "category": "Deportes",
        "days_ahead": 26,
        "venue": {
            "name": "Estadio José María Minella",
            "address": "Av. de las Olimpiadas 760",
            "city": "Mar del Plata",
        },
        "participants": [
            {"name": "Club Atlético Norte", "role": "TEAM"},
            {"name": "Club Deportivo Sur", "role": "TEAM"},
        ],
        "price_cents": 450000,
        "requires_queue": True,
    },
    {
        "title": "Festival Electrónica Patagonia: Nieve y Beats",
        "description": "Tres escenarios al pie de la montaña con DJs internacionales de techno y progressive house.",
        "category": "Electronica",
        "days_ahead": 27,
        "venue": {"name": "Base Cerro Catedral", "address": "Villa Catedral s/n", "city": "Bariloche"},
        "participants": [{"name": "Klangwerk", "role": "HEADLINER"}, {"name": "Andes Deep", "role": "DJ"}],
        "price_cents": 410000,
        "requires_queue": True,
    },
    {
        "title": "Ballet Clásico: El Lago de los Cisnes",
        "description": "Gala de danza clásica con compañía estable y música de orquesta en vivo en sala principal.",
        "category": "Danza",
        "days_ahead": 28,
        "venue": {"name": "Teatro Colón", "address": "Cerrito 628", "city": "CABA"},
        "participants": [
            {"name": "Ballet Estable", "role": "DANCE"},
            {"name": "Orquesta Filarmónica", "role": "ORCHESTRA"},
        ],
        "price_cents": 390000,
    },
    {
        "title": "Conferencia Tech & IA Aplicada 2026",
        "description": (
            "Charlas sobre arquitectura de microservicios, RAG, observabilidad y "
            "desarrollo asistido por inteligencia artificial."
        ),
        "category": "Conferencia",
        "days_ahead": 29,
        "venue": {"name": "Centro de Convenciones", "address": "Av. Figueroa Alcorta 2099", "city": "CABA"},
        "participants": [{"name": "Dra. Elena Paz", "role": "SPEAKER"}, {"name": "Ing. Tomás Vega", "role": "SPEAKER"}],
        "price_cents": 175000,
    },
    {
        "title": "Ciclo de Blues y Soul en Vivo",
        "description": "Guitarras eléctricas, armónica y voz potente en una noche íntima de blues clásico.",
        "category": "Jazz",
        "days_ahead": 30,
        "venue": {"name": "La Trastienda", "address": "Balcarce 460", "city": "CABA"},
        "participants": [{"name": "Delta Blues Band", "role": "ARTIST"}],
        "price_cents": 205000,
    },
    {
        "title": "Circo Acrobático del Aire",
        "description": "Acróbatas, malabaristas y música en vivo en un espectáculo colorido para toda la familia.",
        "category": "Infantil",
        "days_ahead": 31,
        "venue": {"name": "Parque Independencia", "address": "Bv. Oroño 2300", "city": "Rosario"},
        "participants": [{"name": "Troupe Horizonte", "role": "PERFORMER"}],
        "price_cents": 135000,
    },
    {
        "title": "Noche de Folklore del Norte: Zamba y Baguala",
        "description": "Guitarras, bombo legüero y voces salteñas en una peña tradicional con comidas regionales.",
        "category": "Folclore",
        "days_ahead": 32,
        "venue": {"name": "Teatro Provincial", "address": "Zuviría 70", "city": "Salta"},
        "participants": [{"name": "Los Cantores del Valle", "role": "ARTIST"}],
        "price_cents": 155000,
    },
    {
        "title": "Maratón de Cine de Ciencia Ficción 35mm",
        "description": "Tres películas clásicas proyectadas en fílmico con charla introductoria y debate abierto.",
        "category": "Cine",
        "days_ahead": 33,
        "venue": {"name": "Cine Select", "address": "Calle 50 entre 6 y 7", "city": "La Plata"},
        "participants": [{"name": "Archivo Fílmico Sur", "role": "HOST"}],
        "price_cents": 90000,
    },
    {
        "title": "Muestra Inmersiva de Arte Digital y Luz",
        "description": "Recorrido interactivo con proyecciones monumentales, sonido espacial y salas sensoriales.",
        "category": "Arte",
        "days_ahead": 34,
        "venue": {"name": "Usina del Arte", "address": "Agustín R. Caffarena 1", "city": "CABA"},
        "participants": [{"name": "Colectivo Pixel Vivo", "role": "ARTIST"}],
        "price_cents": 185000,
    },
    {
        "title": "Festival de Cerveza Artesanal y Foodtrucks",
        "description": "Degustación de cervecerías locales, gastronomía callejera y bandas indie al aire libre.",
        "category": "Gastronomia",
        "days_ahead": 35,
        "venue": {"name": "Parque Central", "address": "Mitre y Sarmiento", "city": "Neuquén"},
        "participants": [
            {"name": "Cerveceros del Alto Valle", "role": "HOST"},
            {"name": "Viento Sur", "role": "ARTIST"},
        ],
        "price_cents": 145000,
    },
    {
        "title": "Tango Electrónico y Bandoneón Fusion",
        "description": "Fusión contemporánea de bandoneón, violín y bases electrónicas en pista de baile.",
        "category": "Tango",
        "days_ahead": 36,
        "venue": {"name": "Espacio Quality", "address": "Av. Cruz Roja Argentina 200", "city": "Córdoba"},
        "participants": [{"name": "Electro Arrabal", "role": "ARTIST"}],
        "price_cents": 230000,
    },
    {
        "title": "Recital Sinfónico de Videojuegos y Anime",
        "description": "Orquesta de 60 músicos interpretando bandas sonoras icónicas con pantalla gigante.",
        "category": "Musica",
        "days_ahead": 37,
        "venue": {"name": "Teatro Gran Rex", "address": "Av. Corrientes 857", "city": "CABA"},
        "participants": [{"name": "Orquesta Pixel", "role": "ORCHESTRA"}],
        "price_cents": 310000,
    },
    {
        "title": "Danza Contemporánea: Cuerpos en Movimiento",
        "description": "Coreografía experimental con percusión en vivo e iluminación minimalista.",
        "category": "Danza",
        "days_ahead": 38,
        "venue": {"name": "Teatro Municipal 1° de Mayo", "address": "San Martín 2020", "city": "Santa Fe"},
        "participants": [{"name": "Compañía Litoral", "role": "DANCE"}],
        "price_cents": 165000,
    },
    {
        "title": "Torneo Internacional de Vóley Indoor",
        "description": "Cuadrangular amistoso con selecciones sudamericanas en estadio cubierto.",
        "category": "Deportes",
        "days_ahead": 39,
        "venue": {"name": "Estadio Aconcagua Arena", "address": "Parque Gral. San Martín", "city": "Mendoza"},
        "participants": [{"name": "Selección Andina", "role": "TEAM"}, {"name": "Selección del Plata", "role": "TEAM"}],
        "price_cents": 170000,
    },
    {
        "title": "Noche de Rock Alternativo y Post-Punk",
        "description": "Tres bandas emergentes de rock alternativo y sintetizadores en sala con excelente acústica.",
        "category": "Rock",
        "days_ahead": 40,
        "venue": {"name": "Teatro Ópera La Plata", "address": "Calle 58 nro 770", "city": "La Plata"},
        "participants": [
            {"name": "Sombras de Neón", "role": "HEADLINER"},
            {"name": "Frecuencia Baja", "role": "SUPPORT"},
        ],
        "price_cents": 225000,
    },
    {
        "title": "Monólogos de Sábado: Risa Garantizada",
        "description": "Tres comediantes en escena con rutinas nuevas sobre viajes, trabajo remoto y vida cotidiana.",
        "category": "Comedia",
        "days_ahead": 41,
        "venue": {"name": "Teatro Mercedes Sosa", "address": "San Martín 479", "city": "Tucumán"},
        "participants": [{"name": "Diego Morales", "role": "COMEDIAN"}, {"name": "Lucía Herrera", "role": "COMEDIAN"}],
        "price_cents": 150000,
    },
    {
        "title": "Teatro Infantil: Viaje al Planeta de los Cuentos",
        "description": "Aventura musical participativa con canciones originales y escenografía interactiva para niños.",
        "category": "Infantil",
        "days_ahead": 42,
        "venue": {"name": "Teatro Auditorium", "address": "Bv. Marítimo 2280", "city": "Mar del Plata"},
        "participants": [{"name": "Elenco Imaginaria", "role": "CAST"}],
        "price_cents": 110000,
    },
    {
        "title": "Jam Session de Hip Hop y Beatbox",
        "description": "Micrófono abierto, DJs en vinilo y exhibición de beatbox y breakdance en vivo.",
        "category": "Urbano",
        "days_ahead": 43,
        "venue": {"name": "Galpón de la Música", "address": "Estévez Boero 980", "city": "Rosario"},
        "participants": [{"name": "Rima Libre Crew", "role": "ARTIST"}, {"name": "DJ Scratch", "role": "DJ"}],
        "price_cents": 165000,
    },
    {
        "title": "Noche de Observación Astronómica y Música Ambient",
        "description": (
            "Charla guiada con telescopios bajo el cielo despejado acompañada de "
            "sintetizadores ambient en vivo."
        ),
        "category": "Conferencia",
        "days_ahead": 44,
        "venue": {"name": "Observatorio Astronómico", "address": "Paseo del Bosque s/n", "city": "La Plata"},
        "participants": [{"name": "Equipo Planetario", "role": "HOST"}, {"name": "Cosmos Ambient", "role": "ARTIST"}],
        "price_cents": 125000,
    },
]


def _call(method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        GATEWAY + path,
        method=method,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as err:
        raw = err.read() or b"{}"
        try:
            return err.code, json.loads(raw)
        except json.JSONDecodeError:
            return err.code, {"detail": raw.decode("utf-8", errors="replace")}


def _ensure_owner_token() -> str:
    status, _ = _call(
        "POST",
        "/auth/register",
        {"email": OWNER_EMAIL, "password": OWNER_PASSWORD, "role": "event_owner"},
    )
    if status not in (201, 409):
        print(f"ERROR al registrar owner de demo ({status})", file=sys.stderr)
        sys.exit(1)

    status, body = _call("POST", "/auth/login", {"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
    if status != 200 or not body.get("access_token"):
        print(f"ERROR al iniciar sesión con owner de demo ({status}): {body}", file=sys.stderr)
        sys.exit(1)
    return str(body["access_token"])


def _existing_titles() -> set[str]:
    titles: set[str] = set()
    for page in range(1, 11):
        status, body = _call("GET", f"/events?page={page}&page_size=50")
        if status != 200:
            break
        items = body.get("items", [])
        titles.update(str(ev.get("title") or "") for ev in items)
        if len(items) < 50:
            break
    return titles


def main() -> None:
    token = _ensure_owner_token()
    existing = _existing_titles()
    created = 0
    skipped = 0

    for spec in DEMO_EVENTS:
        if spec["title"] in existing:
            skipped += 1
            continue

        starts = datetime.now(UTC) + timedelta(days=int(spec["days_ahead"]))
        status, ev = _call(
            "POST",
            "/events",
            {
                "title": spec["title"],
                "description": spec["description"],
                "category": spec["category"],
                "starts_at": starts.isoformat(),
                "ends_at": (starts + timedelta(hours=3)).isoformat(),
                "venue": spec["venue"],
                "participants": spec["participants"],
                "requires_queue": bool(spec.get("requires_queue", False)),
            },
            token=token,
        )
        if status != 201:
            print(f"ERROR creando '{spec['title']}': {status} {ev}", file=sys.stderr)
            sys.exit(1)

        event_id = ev["id"]
        _call(
            "POST",
            f"/events/{event_id}/sections",
            {
                "name": "Platea",
                "section_type": "NUMBERED",
                "price_cents": spec["price_cents"],
                "rows": [{"row_label": "A", "count": 6}, {"row_label": "B", "count": 6}],
            },
            token=token,
        )
        _call(
            "POST",
            f"/events/{event_id}/sections",
            {
                "name": "General",
                "section_type": "GENERAL",
                "price_cents": int(spec["price_cents"] * 0.7),
                "capacity": 80,
            },
            token=token,
        )
        pub_status, pub_body = _call("POST", f"/events/{event_id}/publish", token=token)
        if pub_status != 200:
            print(f"ERROR publicando '{spec['title']}': {pub_status} {pub_body}", file=sys.stderr)
            sys.exit(1)
        created += 1
        print(f"  + Publicado: {spec['title']} ({spec['category']} · {spec['venue']['city']})")

    print(f"Listo: {created} eventos publicados, {skipped} ya existían.")
    print(f"Owner de demo: {OWNER_EMAIL} / {OWNER_PASSWORD}")
    print("Abrí http://localhost:8080 y probá consultas en '¿Qué tenés ganas de hacer?'.")


if __name__ == "__main__":
    main()

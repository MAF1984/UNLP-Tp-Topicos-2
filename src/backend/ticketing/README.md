# Servicio Ticketing

Inventario numerado y por zonas, holds, órdenes y tickets (change `03-ticketing-checkout`). Arquitectura hexagonal
(`app/domain`, `app/application`, `app/infrastructure`). Solo es alcanzable desde la red de servicios, por el Gateway.

## Contrato de identidad (D2)

El Gateway valida el JWT y propaga, reescritos desde el token, estos headers. Ticketing no valida JWT.

| Header | Valor | Si falta o es inválido |
|---|---|---|
| `X-User-Id` | UUID del usuario (el `sub` del JWT) | `401 UNAUTHENTICATED` |
| `X-User-Role` | `CUSTOMER`, `EVENT_OWNER` o `ADMIN` | `401 UNAUTHENTICATED` |
| `X-Request-ID` | Correlation-ID (se genera si falta y se devuelve) | — |

Las rutas de compra solo admiten `CUSTOMER` (`403 FORBIDDEN` con otro rol). Un hold u orden ajeno responde `404`
(`HOLD_NOT_FOUND`, `ORDER_NOT_FOUND`). En tests y desarrollo se usa `FakeIdentityAdapter` (sin headers ni JWT).
El contrato con Identity está pendiente de confirmar con quien la desarrolla; cambiarlo implica reemplazar el adaptador
`HeaderIdentityAdapter`, sin tocar dominio ni casos de uso.

## Contrato de `catalog.event.published.v1` (D3)

Ticketing mantiene una proyección local del catálogo (`inventory_section`, `seat`, `zone_inventory`). El consumidor real
lo entrega Catalog; mientras tanto el adaptador `catalog_seed_fake` carga este mismo mensaje:

```json
{
  "message_id": "uuid", "type": "catalog.event.published.v1", "version": 1,
  "occurred_at": "2026-11-22T12:00:00Z", "trace_id": "uuid",
  "payload": {
    "event_id": "uuid", "owner_id": "uuid", "currency": "ARS",
    "limits": {"max_seats_per_order": 6, "max_zone_qty_per_order": 8},
    "hold_ttl_seconds": 600,
    "sections": [
      {"section_id": "uuid", "type": "NUMBERED", "price_minor": 150000,
       "seats": [{"seat_id": "uuid", "row": "A", "number": 1}]},
      {"section_id": "uuid", "type": "GENERAL", "price_minor": 80000, "capacity": 500}
    ]
  }
}
```

- El `section_id` de una sección `GENERAL` es el `zone_id` de `zone_inventory` (y el `section_id` que el cliente envía en
  `zones[]`).
- `price_minor` está en unidades menores (centavos). Al crear un hold se guarda una **copia** del precio unitario y la
  moneda; el total de la orden sale de esa copia, no del catálogo vigente (D4).
- El mensaje de ejemplo está en `scripts/catalog_event_sample.json`. La siembra es idempotente.

## Comandos (todo en Docker)

```bash
docker compose up -d postgres rabbitmq
docker compose run --rm ticketing alembic upgrade head          # migraciones (esquema ticketing)
docker compose run --rm ticketing python -m scripts.seed_catalog  # siembra el evento de ejemplo
docker compose run --rm ticketing pytest tests/<archivo>         # tests (base ticketera_test)
docker compose run --rm ticketing ruff check .
```

Variables: `DATABASE_URL` (rol `ticketing_svc`, limitado al esquema `ticketing`) y `DB_POOL_SIZE` (por defecto 20).

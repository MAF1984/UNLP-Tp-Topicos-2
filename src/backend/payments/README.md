# Servicio Payments

Pagos contra una pasarela abstracta (`PaymentGatewayPort`), con un adaptador **mock configurable**, saga con Outbox/inbox y
reembolsos (change `03-ticketing-checkout`, D11). Solo es alcanzable desde la red de servicios, por Ticketing.

## API

| Ruta | Éxito | Errores |
|---|---|---|
| `POST /payments` (header `Idempotency-Key`: UUID; cuerpo `{order_id, amount_minor, currency}`) | `201` (`SUCCEEDED`, `FAILED` o `PENDING`), `202` (`UNKNOWN`), `200` (repetición con la misma clave y payload) | `422 IDEMPOTENCY_KEY_REQUIRED`, `422 IDEMPOTENCY_KEY_REUSED`, `422 VALIDATION_ERROR` |
| `GET /payments/{payment_id}` | `200` | `404 PAYMENT_NOT_FOUND` |
| `POST /webhooks/gateway` (headers `X-Signature`, `X-Timestamp`) | `200` (`processed`, `duplicate` o `ignored`) | `401 INVALID_SIGNATURE` |

El cuerpo de `POST /payments` **no admite campos de tarjeta**: cualquier campo extra (por ejemplo `card_number` o `cvv`) se
rechaza con `422 VALIDATION_ERROR` y jamás se persiste ni se loguea. Ni PAN ni CVV existen en ninguna tabla ni log.

## Variables del mock de la pasarela

| Variable | Valores | Por defecto | Efecto |
|---|---|---|---|
| `MOCK_GATEWAY_BEHAVIOR` | `success`, `reject`, `timeout`, `late_confirmation` | `success` | Comportamiento del cobro (ver abajo) |
| `MOCK_TIMEOUT_RESOLVES_TO` | `succeeded`, `failed` | `succeeded` | En `timeout`: qué resultado tuvo realmente el cobro que no respondió |
| `GATEWAY_TIMEOUT_S` | segundos | `5` | Plazo que Payments espera a la pasarela antes de dejar el pago `UNKNOWN` |
| `MOCK_LATE_DELAY_S` | segundos | `2` | En `late_confirmation`: demora hasta la confirmación |
| `GATEWAY_WEBHOOK_SECRET` | texto | `dev-webhook-secret` | Secreto compartido para firmar y verificar webhooks (el mock firma con el mismo) |
| `PAYMENTS_BACKGROUND_ENABLED` | `true`/`false` | `true` en Compose | Relay del Outbox, resolución de `UNKNOWN` (cada `UNKNOWN_RESOLVER_INTERVAL_S`, 10 s), consumidor de reembolsos y reintento de reembolsos `PENDING` (cada `REFUND_RESOLVER_INTERVAL_S`, 10 s) |
| `REFUND_RESUME_AFTER_S` | segundos | `30` | Tiempo de gracia antes de retomar un reembolso `PENDING` y base del backoff (30, 60, 120, 240 s…) |
| `REFUND_RETRY_CAP_S` | segundos | `300` | Techo del backoff de reintento de un reembolso `PENDING`; pasados 10 intentos se loguea un `ERROR` con el `refund_id` (sin marcarlo `FAILED`) |

El mock lleva un **libro por clave de idempotencia**: dos cobros con la misma clave registran **un solo** cobro.

## Cómo simular cada comportamiento

Los puertos no se publican al host: los ejemplos corren `curl` dentro del contenedor. Cambiar de comportamiento recrea el
servicio con la variable correspondiente.

```bash
docker compose run --rm payments alembic upgrade head      # una sola vez (esquema payments)

# 1) success (por defecto): 201 SUCCEEDED y evento payments.payment.succeeded.v1
# 2) reject:  MOCK_GATEWAY_BEHAVIOR=reject docker compose up -d payments      -> 201 FAILED + payments.payment.failed.v1
# 3) late_confirmation: MOCK_GATEWAY_BEHAVIOR=late_confirmation MOCK_LATE_DELAY_S=2 docker compose up -d payments
#    -> 201 PENDING; a los 2 s el mock entrega un webhook firmado y el pago pasa a SUCCEEDED (un solo evento)
# 4) timeout (ejemplo ejecutable):
MOCK_GATEWAY_BEHAVIOR=timeout GATEWAY_TIMEOUT_S=1 MOCK_TIMEOUT_RESOLVES_TO=succeeded UNKNOWN_RESOLVER_INTERVAL_S=3 \
  docker compose up -d payments

docker compose exec -T payments sh -c '
  KEY=$(python -c "import uuid; print(uuid.uuid4())"); ORDER=$(python -c "import uuid; print(uuid.uuid4())")
  curl -s -w "\nHTTP %{http_code}\n" -X POST http://localhost:8000/payments \
    -H "Content-Type: application/json" -H "Idempotency-Key: $KEY" \
    -d "{\"order_id\": \"$ORDER\", \"amount_minor\": 4600, \"currency\": \"ARS\"}"        # 202, status UNKNOWN
  sleep 6                                                                                  # el job consulta la pasarela
  curl -s -X POST http://localhost:8000/payments -H "Content-Type: application/json" -H "Idempotency-Key: $KEY" \
    -d "{\"order_id\": \"$ORDER\", \"amount_minor\": 4600, \"currency\": \"ARS\"}"        # 200, status SUCCEEDED, un solo cobro
'
docker compose up -d payments    # vuelve a la configuración por defecto
```

## Webhook de la pasarela

`POST /webhooks/gateway` con el cuerpo JSON `{"event_id": "...", "type": "payment.succeeded" | "payment.failed", "payment_ref": "<Idempotency-Key del pago>"}`.

- `X-Timestamp`: instante ISO 8601 con zona horaria; debe estar a ±5 min del reloj del servicio.
- `X-Signature`: `HMAC-SHA256` hexadecimal de `"<X-Timestamp>.<cuerpo exacto>"` con `GATEWAY_WEBHOOK_SECRET`.
- Firma inválida o fuera de ventana: `401` sin efecto. El `event_id` repetido no cambia nada (`duplicate`).

## Contrato de eventos (D9, envelope: `message_id`, `type`, `version`, `occurred_at`, `trace_id`, `aggregate_id`, `payload`)

| Evento | Dirección | `payload` |
|---|---|---|
| `payments.payment.succeeded.v1` | publica | `payment_id`, `order_id`, `amount_minor`, `currency`, `gateway_ref` |
| `payments.payment.failed.v1` | publica | `payment_id`, `order_id`, `amount_minor`, `currency`, `reason` |
| `payments.refund.requested.v1` | **consume** (cola `payments.refund-requests`) | `payment_id`, `refund_id` |
| `payments.refund.completed.v1` | publica | `payment_id`, `refund_id` |
| `payments.refund.failed.v1` | publica | `payment_id`, `refund_id`, `reason` (`PAYMENT_NOT_FOUND`, `PAYMENT_NOT_SUCCEEDED`, `REFUND_ALREADY_REQUESTED` o `GATEWAY_REJECTED`) |

Un pago `UNKNOWN` no publica nada hasta que se resuelve. El reembolso es único por `refund_id`, aunque el mensaje se repita o
llegue con otro `message_id`.

**Reembolso en tres pasos:** (1) inbox + `refund` `PENDING` en una transacción corta; (2) llamada a la pasarela fuera de
transacción, idempotente por `refund_id`; (3) resultado (`COMPLETED` o `FAILED`) + evento por Outbox en otra transacción corta.
Si el servicio cae entre medio, o la pasarela falla, el `refund` queda `PENDING` y se retoma solo con el mismo `refund_id`, con
backoff exponencial hasta un techo de 5 minutos. Hay a lo sumo un refund activo (no `FAILED`) por pago: una segunda solicitud para el
mismo pago queda `FAILED` con el motivo `REFUND_ALREADY_REQUESTED`.

## Comandos (todo en Docker)

```bash
docker compose run --rm payments pytest tests/<archivo>     # tests (base ticketera_test)
docker compose run --rm payments ruff check .
```

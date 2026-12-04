import asyncio
import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from payments_app.application.payment_resolution import apply_gateway_result
from payments_app.application.ports import ChargeResult, Clock, PaymentGatewayPort, UnitOfWork
from payments_app.domain.errors import IdempotencyKeyReused, PaymentNotFound
from payments_app.domain.money import Money
from payments_app.domain.payment import Payment, PaymentStatus


@dataclass(frozen=True)
class PaymentOutcome:
    payment: Payment
    status_code: int  # 201 (resultado definitivo o PENDING), 202 (UNKNOWN) o 200 (repetición)


def request_hash(order_id: uuid.UUID, amount_minor: int, currency: str) -> str:
    canonical = json.dumps(
        {"order_id": str(order_id), "amount_minor": amount_minor, "currency": currency},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class PaymentService:
    """Crea pagos de forma idempotente (D11). La llamada a la pasarela va fuera de toda transacción."""

    def __init__(
        self, uow_factory: Callable[[], UnitOfWork], gateway: PaymentGatewayPort, clock: Clock, timeout_s: float = 5.0
    ):
        self._uow_factory = uow_factory
        self._gateway = gateway
        self._clock = clock
        self._timeout_s = timeout_s

    async def create_payment(
        self, *, order_id: uuid.UUID, amount_minor: int, currency: str, idempotency_key: str
    ) -> PaymentOutcome:
        digest = request_hash(order_id, amount_minor, currency)
        payment = Payment.create(order_id, Money(amount_minor, currency), idempotency_key, digest)

        # 1) El pago PENDING se persiste primero (ON CONFLICT DO NOTHING) y la transacción se confirma.
        async with self._uow_factory() as uow:
            if not await uow.payments.add_if_absent(payment):
                existing = await uow.payments.get_by_key(idempotency_key)
                if existing.request_hash != digest:
                    raise IdempotencyKeyReused()
                return PaymentOutcome(existing, 200)

        # 2) La pasarela se invoca fuera de la transacción, con plazo. Si no responde, el resultado es desconocido:
        #    nunca se asume el fallo ni se reenvía el cobro (se resuelve por lookup con la misma clave).
        result: ChargeResult | None
        try:
            result = await asyncio.wait_for(
                self._gateway.charge(idempotency_key=idempotency_key, amount_minor=amount_minor, currency=currency),
                timeout=self._timeout_s,
            )
        except Exception:  # noqa: BLE001 - timeout, error de red o de la pasarela: el resultado es desconocido
            result = None

        # 3) El resultado y su evento se guardan juntos, en una segunda transacción corta.
        async with self._uow_factory() as uow:
            stored = await uow.payments.get_by_key(idempotency_key)
            if result is None:
                expected_version = stored.version
                stored.transition_to(PaymentStatus.UNKNOWN)
                await uow.payments.save(stored, expected_version)
            else:
                await apply_gateway_result(uow, stored, result)
        return PaymentOutcome(stored, 202 if stored.status == PaymentStatus.UNKNOWN else 201)

    async def get_payment(self, payment_id: uuid.UUID) -> Payment:
        async with self._uow_factory() as uow:
            payment = await uow.payments.get(payment_id)
        if payment is None:
            raise PaymentNotFound()
        return payment

import asyncio
import logging
from collections.abc import Callable

from payments_app.application.payment_resolution import apply_gateway_result
from payments_app.application.ports import Clock, PaymentGatewayPort, UnitOfWork
from payments_app.domain.payment import PaymentStatus

logger = logging.getLogger("payments.unknown")


class UnknownPaymentResolver:
    """Resuelve los pagos UNKNOWN consultando a la pasarela por la clave de idempotencia (D10, D11).

    Nunca reenvía un cobro: solo `lookup`. Si la pasarela todavía no sabe el resultado, el pago sigue UNKNOWN.
    """

    def __init__(self, uow_factory: Callable[[], UnitOfWork], gateway: PaymentGatewayPort, clock: Clock):
        self._uow_factory = uow_factory
        self._gateway = gateway
        self._clock = clock

    async def run_once(self, limit: int = 50) -> int:
        async with self._uow_factory() as uow:
            unknown = await uow.payments.list_unknown(limit)
        resolved = 0
        for candidate in unknown:
            result = await self._gateway.lookup(candidate.idempotency_key)  # fuera de toda transacción
            if result is None:
                continue
            async with self._uow_factory() as uow:
                payment = await uow.payments.get_by_key(candidate.idempotency_key)
                if payment.status == PaymentStatus.UNKNOWN and await apply_gateway_result(uow, payment, result):
                    resolved += 1
        return resolved

    async def run_forever(self, stop: asyncio.Event, interval: float = 10.0) -> None:
        while not stop.is_set():
            try:
                await self.run_once()
            except Exception:  # noqa: BLE001 - el bucle no debe morir por una falla transitoria
                logger.exception("Falló una corrida de resolución de pagos UNKNOWN")
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass

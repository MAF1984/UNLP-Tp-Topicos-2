"""Política del reintento acotado del inicio de pago (D7): funciones puras, sin infraestructura."""

import random

MAX_ATTEMPTS = 4  # el intento inicial más 3 reintentos (`payment_attempts` cuenta el inicial)
MAX_RETRIES = MAX_ATTEMPTS - 1
LEASE_SECONDS = 15  # supera el timeout de la llamada (6 s): evita que otra instancia reclame la orden mientras se llama
BASE_DELAY_SECONDS = 2.0
JITTER = 0.25


def retry_delay_s(attempts_made: int, rng: random.Random | None = None) -> float | None:
    """Espera hasta el próximo intento tras `attempts_made` intentos fallidos: 2, 4 y 8 s con jitter de ±25 %.
    None si ya no quedan reintentos."""
    if attempts_made >= MAX_ATTEMPTS:
        return None
    nominal = BASE_DELAY_SECONDS * 2 ** (attempts_made - 1)
    return nominal * (1 + (rng or random).uniform(-JITTER, JITTER))

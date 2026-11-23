import asyncio

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from identity_app.application.ports import PasswordHasherPort


class Argon2PasswordHasher(PasswordHasherPort):
    """Argon2id ejecutado en threadpool para no bloquear el event loop."""

    def __init__(self) -> None:
        self._ph = PasswordHasher()

    async def hash(self, password: str) -> str:
        return await asyncio.to_thread(self._ph.hash, password)

    def _verify_sync(self, password: str, password_hash: str) -> bool:
        try:
            return self._ph.verify(password_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    async def verify(self, password: str, password_hash: str) -> bool:
        return await asyncio.to_thread(self._verify_sync, password, password_hash)

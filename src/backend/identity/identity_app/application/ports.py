from abc import ABC, abstractmethod
from datetime import datetime
from uuid import UUID

from identity_app.domain.entities import AuditEntry, RefreshTokenRecord, Role, User


class UserRepositoryPort(ABC):
    @abstractmethod
    async def get_by_id(self, user_id: UUID) -> User | None:
        pass

    @abstractmethod
    async def get_by_email(self, normalized_email: str) -> User | None:
        pass

    @abstractmethod
    async def create(self, user: User) -> User:
        pass

    @abstractmethod
    async def update(self, user: User) -> User:
        pass

    @abstractmethod
    async def count_active_admins(self) -> int:
        pass

    @abstractmethod
    async def list_users(
        self,
        *,
        q: str | None = None,
        role: Role | None = None,
        user_ids: list[UUID] | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[User], int]:
        pass


class RefreshTokenRepositoryPort(ABC):
    @abstractmethod
    async def create(self, record: RefreshTokenRecord) -> None:
        pass

    @abstractmethod
    async def consume_atomically(
        self, token_hash: str, now: datetime, replacement_id: UUID
    ) -> RefreshTokenRecord | None:
        pass

    @abstractmethod
    async def get_by_hash(self, token_hash: str) -> RefreshTokenRecord | None:
        pass

    @abstractmethod
    async def revoke_family(self, family_id: UUID, now: datetime) -> None:
        pass

    @abstractmethod
    async def revoke_all_for_user(self, user_id: UUID, now: datetime) -> None:
        pass


class PasswordHasherPort(ABC):
    @abstractmethod
    async def hash(self, password: str) -> str:
        pass

    @abstractmethod
    async def verify(self, password: str, password_hash: str) -> bool:
        pass


class TokenIssuerPort(ABC):
    @abstractmethod
    def issue_access_token(self, user_id: UUID, role: Role) -> tuple[str, int]:
        pass


class AuditLogPort(ABC):
    @abstractmethod
    async def record(self, entry: AuditEntry) -> None:
        pass

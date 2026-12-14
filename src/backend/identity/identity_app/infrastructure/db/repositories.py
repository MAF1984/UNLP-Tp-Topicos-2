from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from identity_app.application.ports import (
    AuditLogPort,
    RefreshTokenRepositoryPort,
    UserRepositoryPort,
)
from identity_app.domain.entities import AuditEntry, RefreshTokenRecord, Role, User
from identity_app.domain.exceptions import EmailAlreadyExistsError
from identity_app.infrastructure.db.models import (
    AuditLogModel,
    RefreshTokenModel,
    UserModel,
)


def _to_user(row: UserModel) -> User:
    return User(
        id=row.id,
        email=row.email,
        password_hash=row.password_hash,
        role=Role(row.role),
        is_active=row.is_active,
        failed_login_count=row.failed_login_count,
        lock_level=row.lock_level,
        locked_until=row.locked_until,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_refresh_record(row: RefreshTokenModel) -> RefreshTokenRecord:
    return RefreshTokenRecord(
        id=row.id,
        user_id=row.user_id,
        token_hash=row.token_hash,
        family_id=row.family_id,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        replaced_by=row.replaced_by,
        created_at=row.created_at,
    )


class PostgresUserRepository(UserRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, user_id: UUID) -> User | None:
        row = await self._session.get(UserModel, user_id)
        return _to_user(row) if row else None

    async def get_by_email(self, normalized_email: str) -> User | None:
        stmt = select(UserModel).where(func.lower(UserModel.email) == normalized_email)
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        return _to_user(row) if row else None

    async def create(self, user: User) -> User:
        model = UserModel(
            id=user.id,
            email=user.email,
            password_hash=user.password_hash,
            role=user.role.value,
            is_active=user.is_active,
            failed_login_count=user.failed_login_count,
            lock_level=user.lock_level,
            locked_until=user.locked_until,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )
        self._session.add(model)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise EmailAlreadyExistsError("Ya existe un usuario con ese email.") from exc
        return _to_user(model)

    async def update(self, user: User) -> User:
        model = await self._session.get(UserModel, user.id)
        if model is None:
            return user
        model.role = user.role.value
        model.is_active = user.is_active
        model.failed_login_count = user.failed_login_count
        model.lock_level = user.lock_level
        model.locked_until = user.locked_until
        model.updated_at = user.updated_at
        await self._session.flush()
        return _to_user(model)

    async def count_active_admins(self) -> int:
        stmt = select(func.count(UserModel.id)).where(
            UserModel.role == Role.ADMIN.value,
            UserModel.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def list_users(
        self,
        *,
        q: str | None = None,
        role: Role | None = None,
        user_ids: list[UUID] | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[User], int]:
        conditions = []
        if q:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            conditions.append(UserModel.email.ilike(f"%{escaped}%", escape="\\"))
        if role is not None:
            conditions.append(UserModel.role == role.value)
        if user_ids is not None:
            if not user_ids:
                return ([], 0)
            conditions.append(UserModel.id.in_(user_ids))

        count_stmt = select(func.count(UserModel.id))
        items_stmt = select(UserModel)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            items_stmt = items_stmt.where(*conditions)

        total = int((await self._session.execute(count_stmt)).scalar_one())
        items_stmt = (
            items_stmt.order_by(UserModel.created_at.desc(), UserModel.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self._session.execute(items_stmt)).scalars().all()
        return ([_to_user(row) for row in rows], total)


class PostgresRefreshTokenRepository(RefreshTokenRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, record: RefreshTokenRecord) -> None:
        model = RefreshTokenModel(
            id=record.id,
            user_id=record.user_id,
            token_hash=record.token_hash,
            family_id=record.family_id,
            expires_at=record.expires_at,
            revoked_at=record.revoked_at,
            replaced_by=record.replaced_by,
            created_at=record.created_at,
        )
        self._session.add(model)
        await self._session.flush()

    async def consume_atomically(
        self, token_hash: str, now: datetime, replacement_id: UUID
    ) -> RefreshTokenRecord | None:
        stmt = (
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.token_hash == token_hash,
                RefreshTokenModel.revoked_at.is_(None),
                RefreshTokenModel.expires_at > now,
            )
            .values(revoked_at=now, replaced_by=replacement_id)
            .returning(RefreshTokenModel)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        return _to_refresh_record(row) if row else None

    async def get_by_hash(self, token_hash: str) -> RefreshTokenRecord | None:
        stmt = select(RefreshTokenModel).where(RefreshTokenModel.token_hash == token_hash)
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        return _to_refresh_record(row) if row else None

    async def revoke_family(self, family_id: UUID, now: datetime) -> None:
        stmt = (
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.family_id == family_id,
                RefreshTokenModel.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await self._session.execute(stmt)

    async def revoke_all_for_user(self, user_id: UUID, now: datetime) -> None:
        stmt = (
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.user_id == user_id,
                RefreshTokenModel.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await self._session.execute(stmt)


class PostgresAuditLogRepository(AuditLogPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, entry: AuditEntry) -> None:
        model = AuditLogModel(
            id=entry.id,
            actor_id=entry.actor_id,
            actor_role=entry.actor_role,
            action=entry.action,
            resource_id=entry.resource_id,
            previous_state=entry.previous_state,
            new_state=entry.new_state,
            trace_id=entry.trace_id,
            created_at=entry.created_at,
        )
        self._session.add(model)
        await self._session.flush()

from datetime import UTC, datetime
from uuid import UUID

from identity_app.application.ports import (
    AuditLogPort,
    RefreshTokenRepositoryPort,
    UserRepositoryPort,
)
from identity_app.domain.entities import AuditEntry, Role, User
from identity_app.domain.exceptions import (
    LastAdminProtectedError,
    UserNotFoundError,
    ValidationError,
)


class AdminService:
    def __init__(
        self,
        user_repo: UserRepositoryPort,
        refresh_repo: RefreshTokenRepositoryPort,
        audit_log: AuditLogPort,
    ) -> None:
        self._user_repo = user_repo
        self._refresh_repo = refresh_repo
        self._audit_log = audit_log

    async def update_role(
        self,
        actor_id: str,
        actor_role: Role,
        target_user_id: UUID,
        new_role: str,
        trace_id: str | None = None,
    ) -> User:
        try:
            parsed_role = Role(new_role)
        except ValueError as exc:
            raise ValidationError("Rol inválido.") from exc

        user = await self._user_repo.get_by_id(target_user_id)
        if user is None:
            raise UserNotFoundError("Usuario no encontrado.")

        if user.role == Role.ADMIN and parsed_role != Role.ADMIN and user.is_active:
            active_admins = await self._user_repo.count_active_admins()
            if active_admins <= 1:
                raise LastAdminProtectedError("No se puede degradar al último administrador activo.")

        previous = {"role": user.role.value}
        user.role = parsed_role
        user.updated_at = datetime.now(UTC)
        updated = await self._user_repo.update(user)

        await self._audit_log.record(
            AuditEntry(
                actor_id=actor_id,
                actor_role=actor_role.value,
                action="user.role.updated",
                resource_id=str(user.id),
                previous_state=previous,
                new_state={"role": updated.role.value},
                trace_id=trace_id,
            )
        )
        return updated

    async def update_status(
        self,
        actor_id: str,
        actor_role: Role,
        target_user_id: UUID,
        is_active: bool,
        trace_id: str | None = None,
    ) -> User:
        user = await self._user_repo.get_by_id(target_user_id)
        if user is None:
            raise UserNotFoundError("Usuario no encontrado.")

        if user.role == Role.ADMIN and user.is_active and not is_active:
            active_admins = await self._user_repo.count_active_admins()
            if active_admins <= 1:
                raise LastAdminProtectedError("No se puede deshabilitar al último administrador activo.")

        now = datetime.now(UTC)
        previous = {"is_active": user.is_active}
        user.is_active = is_active
        user.updated_at = now
        updated = await self._user_repo.update(user)

        if not is_active:
            await self._refresh_repo.revoke_all_for_user(user.id, now)

        await self._audit_log.record(
            AuditEntry(
                actor_id=actor_id,
                actor_role=actor_role.value,
                action="user.status.updated",
                resource_id=str(user.id),
                previous_state=previous,
                new_state={"is_active": updated.is_active},
                trace_id=trace_id,
            )
        )
        return updated

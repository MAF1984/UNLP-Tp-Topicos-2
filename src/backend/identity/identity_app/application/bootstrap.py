import logging
from datetime import UTC, datetime
from uuid import uuid4

from identity_app.application.auth_service import normalize_email, validate_password
from identity_app.application.ports import PasswordHasherPort, UserRepositoryPort
from identity_app.domain.entities import Role, User

logger = logging.getLogger("identity.bootstrap")


async def bootstrap_initial_admin(
    user_repo: UserRepositoryPort,
    hasher: PasswordHasherPort,
    email: str | None,
    password: str | None,
) -> bool:
    """Crea el primer administrador de forma idempotente si no existe ningún admin activo."""
    if await user_repo.count_active_admins() > 0:
        return False

    if not email or not password:
        logger.warning(
            "No existe ningún administrador activo y no se configuraron BOOTSTRAP_ADMIN_EMAIL / BOOTSTRAP_ADMIN_PASSWORD."
        )
        return False

    normalized = normalize_email(email)
    validate_password(password, normalized)

    existing = await user_repo.get_by_email(normalized)
    if existing is not None:
        return False

    pwd_hash = await hasher.hash(password)
    now = datetime.now(UTC)
    admin = User(
        id=uuid4(),
        email=normalized,
        password_hash=pwd_hash,
        role=Role.ADMIN,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    await user_repo.create(admin)
    logger.info("Administrador inicial creado mediante bootstrap.")
    return True

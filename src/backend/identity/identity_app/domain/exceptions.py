class IdentityError(Exception):
    code: str = "INTERNAL_ERROR"
    status_code: int = 500

    def __init__(self, message: str | None = None):
        self.message = message or self.code
        super().__init__(self.message)


class ValidationError(IdentityError):
    code = "VALIDATION_ERROR"
    status_code = 422


class EmailAlreadyExistsError(IdentityError):
    code = "EMAIL_ALREADY_EXISTS"
    status_code = 409


class ForbiddenRoleError(IdentityError):
    code = "FORBIDDEN_ROLE"
    status_code = 403


class InvalidCredentialsError(IdentityError):
    code = "INVALID_CREDENTIALS"
    status_code = 401


class AccountLockedError(IdentityError):
    code = "ACCOUNT_LOCKED"
    status_code = 429

    def __init__(self, retry_after: int, message: str = "Account temporarily locked"):
        self.retry_after = max(1, int(retry_after))
        super().__init__(message)


class InvalidRefreshTokenError(IdentityError):
    code = "INVALID_REFRESH_TOKEN"
    status_code = 401


class RefreshTokenReusedError(IdentityError):
    code = "REFRESH_TOKEN_REUSED"
    status_code = 401


class UserNotFoundError(IdentityError):
    code = "USER_NOT_FOUND"
    status_code = 404


class LastAdminProtectedError(IdentityError):
    code = "LAST_ADMIN_PROTECTED"
    status_code = 409

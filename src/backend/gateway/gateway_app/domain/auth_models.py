from dataclasses import dataclass


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: str
    role: str


class InvalidTokenError(Exception):
    pass


class AuthUnavailableError(Exception):
    pass

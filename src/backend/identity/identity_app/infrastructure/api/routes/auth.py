from fastapi import APIRouter, Depends, Response, status

from identity_app.application.auth_service import AuthService
from identity_app.infrastructure.api.dependencies import (
    AuthenticatedClaims,
    get_auth_service,
    get_current_claims,
    get_key_manager,
)
from identity_app.infrastructure.api.schemas import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    TokenPairResponse,
    UserResponse,
)
from identity_app.infrastructure.security.jwt_keys import JWTKeyManager

router = APIRouter(tags=["Identity"])


@router.get("/health", summary="Sonda de salud de Identity Service")
async def health_check():
    return {"status": "healthy", "service": "identity"}


@router.get("/.well-known/jwks.json", summary="Claves públicas JWKS activas")
async def jwks(response: Response, km: JWTKeyManager = Depends(get_key_manager)):
    response.headers["Cache-Control"] = "public, max-age=600"
    return km.export_jwks()


@router.post(
    "/auth/register",
    status_code=status.HTTP_201_CREATED,
    response_model=UserResponse,
    summary="Registro de nuevo usuario",
)
async def register(
    payload: RegisterRequest,
    service: AuthService = Depends(get_auth_service),
):
    user = await service.register(payload.email, payload.password, payload.role)
    return UserResponse.from_entity(user)


@router.post(
    "/auth/login",
    response_model=TokenPairResponse,
    summary="Inicio de sesión",
)
async def login(
    payload: LoginRequest,
    service: AuthService = Depends(get_auth_service),
):
    pair = await service.login(payload.email, payload.password)
    return TokenPairResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        token_type=pair.token_type,
        expires_in=pair.expires_in,
    )


@router.post(
    "/auth/refresh",
    response_model=TokenPairResponse,
    summary="Rotación de refresh token",
)
async def refresh(
    payload: RefreshRequest,
    service: AuthService = Depends(get_auth_service),
):
    pair = await service.refresh(payload.refresh_token)
    return TokenPairResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        token_type=pair.token_type,
        expires_in=pair.expires_in,
    )


@router.post(
    "/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoca la familia del refresh token",
)
async def logout(
    payload: LogoutRequest,
    _claims: AuthenticatedClaims = Depends(get_current_claims),
    service: AuthService = Depends(get_auth_service),
):
    await service.logout(payload.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/auth/me",
    response_model=UserResponse,
    summary="Perfil del usuario autenticado",
)
async def me(
    claims: AuthenticatedClaims = Depends(get_current_claims),
    service: AuthService = Depends(get_auth_service),
):
    user = await service.get_profile(claims.user_id)
    return UserResponse.from_entity(user)

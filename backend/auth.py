"""Password hashing and the reusable access-token dependency."""

from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from pydantic import SecretStr

from backend.database import DatabaseSession
from backend.models import User
from backend.schemas import AccessTokenResponse


JWT_ALGORITHM = "HS256"
JWT_ISSUER = "twiggy-commerce"
JWT_AUDIENCE = "twiggy-commerce-api"
JWT_MCP_AUDIENCE = "twiggy-commerce-mcp"
bearer = HTTPBearer(auto_error=False, bearerFormat="JWT")


class Authentication:
    def __init__(self, signing_key: SecretStr, access_token_minutes: int):
        self._signing_key = signing_key.get_secret_value()
        self._ttl = timedelta(minutes=access_token_minutes)
        self._hasher = PasswordHasher()
        self._dummy_hash = self._hasher.hash(token_urlsafe(32))

    def hash_password(self, password: SecretStr) -> str:
        return self._hasher.hash(password.get_secret_value())

    def verify_password(self, password: SecretStr, password_hash: str | None) -> bool:
        # Exercise Argon2 even when there is no stored credential.
        try:
            self._hasher.verify(password_hash or self._dummy_hash, password.get_secret_value())
        except (VerificationError, InvalidHashError):
            return False
        return password_hash is not None

    def issue_token(self, user_id: UUID, *, audience: str = JWT_AUDIENCE) -> AccessTokenResponse:
        now = datetime.now(timezone.utc)
        token = jwt.encode(
            {"sub": str(user_id), "iat": now, "exp": now + self._ttl,
             "iss": JWT_ISSUER, "aud": audience},
            self._signing_key, algorithm=JWT_ALGORITHM,
        )
        return AccessTokenResponse(access_token=token, expires_in=int(self._ttl.total_seconds()))

    def token_subject(self, token: str, *, audience: str = JWT_AUDIENCE) -> UUID:
        if len(token) > 4096:
            raise ValueError("Invalid token.")
        claims = jwt.decode(
            token, self._signing_key, algorithms=[JWT_ALGORITHM], issuer=JWT_ISSUER,
            audience=audience, options={"require": ["sub", "iat", "exp", "iss", "aud"], "strict_aud": True},
        )
        return UUID(claims["sub"])


def get_authentication(request: Request) -> Authentication:
    authentication = request.app.state.authentication
    if authentication is None:
        raise HTTPException(status_code=503, detail="Authentication is unavailable.")
    return authentication


def unauthorized(message: str) -> HTTPException:
    return HTTPException(
        status_code=401, detail=message,
        headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
    )


AuthService = Annotated[Authentication, Depends(get_authentication)]
BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def authenticate_bearer(
    credentials: HTTPAuthorizationCredentials | None,
    authentication: Authentication,
    session: DatabaseSession,
    *,
    audience: str = JWT_AUDIENCE,
) -> User:
    if credentials is None:
        raise unauthorized("A valid bearer token is required.")
    try:
        user_id = authentication.token_subject(credentials.credentials, audience=audience)
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
        raise unauthorized("A valid bearer token is required.") from None
    user = session.get(User, user_id)
    if user is None or not user.is_active:
        raise unauthorized("A valid bearer token is required.")
    return user


def get_current_user(
    credentials: BearerCredentials, authentication: AuthService, session: DatabaseSession, response: Response,
) -> User:
    user = authenticate_bearer(credentials, authentication, session)
    response.headers["Cache-Control"] = "no-store"
    return user


def get_optional_user(
    credentials: BearerCredentials, session: DatabaseSession, request: Request,
) -> User | None:
    request.state.vary_on_authorization = True
    if "authorization" not in request.headers:
        return None
    if credentials is None:
        raise unauthorized("A valid bearer token is required.")
    return authenticate_bearer(credentials, get_authentication(request), session)


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
